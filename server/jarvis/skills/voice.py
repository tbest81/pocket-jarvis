"""Speech: transcription (Gemini listens) and text-to-speech (ElevenLabs, free Edge voice as backup).

HTTP routes used by the WhatsApp bridge and the laptop app:
  POST /transcribe {"audio_b64", "mime"}            -> {"text"}
  POST /tts        {"text", "voice"?, "fmt"?, "strict"?} -> {"ogg_b64"} or {"wav_b64"} (fmt "wav", for the laptop)
  POST /set_voice  {"voice"}                         -> {"voice"}
Voices: "edge:<name>" (free) or "eleven:<voice id>[@model]". Credit savers: repeated sentences come from a
cache, at most 400 characters are spoken, and below 10 % of the monthly credits the free voice takes over.
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.request

from .. import config, llm, spoken, storage
from ..log import log
from . import scribe

VOICE_FILE = "wa_voice.txt"
ELEVEN_KEY = config.secret_path("elevenlabs.key")
ELEVEN_MODEL = "eleven_flash_v2_5"
ELEVEN_MONTHLY = 30000                       # Starter plan credits
COUNT_FILE = "eleven_usage.json"
EDGE = os.path.join(config.HOME, "venv/bin/edge-tts")
DEFAULT_VOICE = "edge:en-GB-RyanNeural"
ALIASES = {"ryan": "edge:en-GB-RyanNeural", "thomas": "edge:en-GB-ThomasNeural",
           "finley": "eleven:fnYMz3F5gMEDGMWcH1ex@eleven_flash_v2_5",
           "daniel": "eleven:onwK4e9ZLuTAKqWW03F9", "george": "eleven:JBFqnCBsd6RMkjVDRZzb"}
SPEAK_MAX = 400
RATES = {"wav": "24000", "call": "16000"}      # the laptop's speakers, a phone call (call/brain.go)
LOW_SHARE = 0.10
CACHE_DIR = config.data_path("tts_cache")
NONSPEECH = re.compile(r"^\W*(?:[<\[(][^>\])]*[>\])]|noise|silence|inaudible|unintelligible|music|no speech)?\W*$", re.I)
# It does not name the assistant: told the name, it wrote "Jarvis, open Wikipedia." for silence and "Jarvis, I know I have to study" for
# "Take a note, I have to study" (30 Dec, record_sentences.py). And silence has a word of its own, <none>, that it can write down.
TRANSCRIBE_PROMPT = (
    "Transcribe this voice message exactly as spoken, in its original language. The speaker mostly talks ENGLISH (with a "
    "Turkish accent); he uses Turkish only for names, song or video titles, or when a whole sentence is clearly Turkish, so "
    "prefer an English reading when the audio is ambiguous. Many recordings have no speech in them. If it is silent, only a "
    "noise, breathing or music, or too unclear to make out, output exactly <none>; never guess what he might have said. "
    "Otherwise output only the transcript, every word of it and none that is not said.")
# The microphone on the laptop is always on and its small "hey jarvis" detector is often wrong. On 29 Dec it took talk in the
# room for a call twice, and TRANSCRIBE_PROMPT, which expects the name, wrote "Jarvis." for a bump. So here nothing is expected.
# It only writes down; whether he was called is decided here by the name in the first words. (The first version let the model
# decide, "when in doubt: not called", and it refused two clear calls in a row.)
WAKE_PROMPT = (
    "Write down everything that is said in this recording from its very first second, word for word, in the original language "
    "(English or Turkish, spoken with a Turkish accent). It is from a microphone that is always on in a room. Often it begins "
    "with a call to an assistant, 'Hey Jarvis', and a request follows; it can also be other talk, a song or only a noise. Do not "
    "leave out the call, and do not add it where nothing like it is said. Output only the words; if nothing is said, output "
    "nothing.")
# The name first, after "hey", or at the start of a sentence; "I told you about Jarvis" is no call. Written as it is heard with
# his accent (Carvis, Jervis, Çarvis); real words like "servis" only count after "hey".
CALLED = re.compile(
    r"^(?:\W*|.{0,80}?[.!?,]\s*|.{0,80}?\b(?P<hey>(?:h?ey|hay|hi|ok|okay)\W+))"
    r"(?:jarv\w*|[jcgçh]h?[aeı]r?v[ie][sşz]h?|(?(hey)(?:servis|service|travis|jairus|charles)|jairus))\b[\s:,.!?-]*(?P<said>.*)$",
    re.I | re.S)
# The same name at the very start, as Gemini writes it when it does not expect it: "Carvis, what's up", "Hey Servis, ..."
ACCENT = re.compile(r"^(\W*(?:(?:h?ey|hi|ok|okay)\W+)?)(?:[jcgçh]h?[aeı]r?v[ie][sşz]h?|servis(?=\s*,)|service(?=\s*,))\b", re.I)


# ---------------------------------------------------------------- transcription
def _written(part, asked, seconds):
    return llm.text_of(llm.call([part, asked], models=config.FAST_MODELS + config.STRONG_MODELS, deadline_s=seconds,
                                hedge_after=config.CHAT_HEDGE))


def by_gemini(audio, mime, wake):
    part = llm.types.Part.from_bytes(data=audio, mime_type=mime)
    asked = WAKE_PROMPT if wake else TRANSCRIBE_PROMPT
    text = ACCENT.sub(r"\1Jarvis", _written(part, asked, 25))
    if spoken.mentions_trades(text):          # his commands are in no dictionary: once more, now with their names
        try:
            again = _written(part, asked + spoken.hint(), 8)
            if not NONSPEECH.match(again) and (CALLED.match(again) or not CALLED.match(text)) and not spoken.adds_a_coin(text, again):
                text = again
        except Exception as e:
            log("voice", "second listening failed:", repr(e)[:120])
    return text


def _route_transcribe(req):
    audio, mime = base64.b64decode(req.get("audio_b64", "")), (req.get("mime") or "audio/ogg").split(";")[0]
    wake, text = bool(req.get("wake")), None
    if scribe.chosen() == "scribe":
        try:
            text = scribe.listen(audio, mime)
        except Exception as e:
            log("voice", "Scribe did not answer, Gemini listens:", repr(e)[:200])
    if text is None:
        text = by_gemini(audio, mime, wake)
    if wake:
        m = CALLED.match(text)
        said = m.group("said").strip() if m else ""
        if not m:
            return {"called": False, "text": "", "heard": text[:80]}
        return {"called": True, "text": "Jarvis." if NONSPEECH.match(said) else "Jarvis, " + said}
    return {"text": "" if NONSPEECH.match(text) else text}


# ---------------------------------------------------------------- text to speech
def voice():
    v = storage.read_text(VOICE_FILE).strip()
    return v or DEFAULT_VOICE


def speakable(t):
    t = re.sub(r"https?://\S+", "", t or "")
    t = re.sub(r"[*_#`>~|]", "", t)
    t = re.sub("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > SPEAK_MAX:                   # speak the start; the full text is written anyway
        cut = t[:SPEAK_MAX]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        t = cut[:end + 1] if end > SPEAK_MAX // 3 else cut.rsplit(" ", 1)[0] + "..."
    return t


def eleven_used():
    d = storage.load(COUNT_FILE, {})
    return int(d.get("credits", 0)) if d.get("month") == time.strftime("%Y-%m") else 0


def _count(text, model):
    rate = 0.5 if any(x in (model or ELEVEN_MODEL) for x in ("flash", "turbo")) else 1.0
    with storage.lock(COUNT_FILE):
        d = storage.load(COUNT_FILE, {})
        if d.get("month") != time.strftime("%Y-%m"):
            d = {"month": time.strftime("%Y-%m"), "credits": 0.0}
        d["credits"] = d.get("credits", 0.0) + rate * len(text)
        storage.save(COUNT_FILE, d)


def _credits_low():
    return eleven_used() >= (1 - LOW_SHARE) * ELEVEN_MONTHLY


def _eleven(text, voice_id, model, out_mp3):
    key = open(ELEVEN_KEY, encoding="utf-8").read().strip()
    req = urllib.request.Request(
        "https://api.elevenlabs.io/v1/text-to-speech/%s?output_format=mp3_44100_128" % voice_id,
        data=json.dumps({"text": text, "model_id": model}).encode("utf-8"),
        headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"})
    with urllib.request.urlopen(req, timeout=60) as r, open(out_mp3, "wb") as f:
        f.write(r.read())
    _count(text, model)


def _make(text, v, fmt, strict):
    """Audio bytes for text in voice v; returns (bytes, voice actually used)."""
    engine, _, vid = v.partition(":")
    with tempfile.TemporaryDirectory() as d:
        mp3, out = os.path.join(d, "a.mp3"), os.path.join(d, "out")
        if engine == "eleven":
            vid, _, model = vid.partition("@")
            try:
                _eleven(text, vid, model or ELEVEN_MODEL, mp3)
            except Exception as e:
                log("voice", "ElevenLabs failed, using the free voice:", str(e)[:150])
                if strict:
                    raise
                engine, vid, v = "edge", DEFAULT_VOICE.split(":", 1)[1], DEFAULT_VOICE
        if engine != "eleven":
            txt = os.path.join(d, "a.txt")
            with open(txt, "w", encoding="utf-8") as f:
                f.write(text)
            subprocess.run([EDGE, "--voice", vid, "--file", txt, "--write-media", mp3], check=True, timeout=90,
                           capture_output=True)
        if fmt in RATES:           # the laptop and the phone play plain WAV directly
            args = ["-ac", "1", "-ar", RATES[fmt], "-c:a", "pcm_s16le", out + ".wav"]
            out += ".wav"
        else:                      # WhatsApp voice-note format
            args = ["-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "32k", out + ".ogg"]
            out += ".ogg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3] + args, check=True, timeout=90)
        with open(out, "rb") as f:
            return f.read(), v


def _route_tts(req):
    text = speakable(req.get("text", ""))
    fmt = req.get("fmt") if req.get("fmt") in RATES else "ogg"
    key = fmt + "_b64"
    if not text:
        return {key: ""}
    v = req.get("voice") or voice()
    v = ALIASES.get(v.lower(), v)
    if v.startswith("eleven:") and not req.get("strict") and _credits_low():
        v = DEFAULT_VOICE
    cpath = os.path.join(CACHE_DIR, hashlib.sha1(("%s|%s|%s" % (v, fmt, text)).encode("utf-8")).hexdigest() + "." + fmt)
    if os.path.exists(cpath):                     # said before: no new credits
        os.utime(cpath, None)
        with open(cpath, "rb") as f:
            return {key: base64.b64encode(f.read()).decode("ascii"), "voice": v, "cached": True}
    audio, used = _make(text, v, fmt, req.get("strict"))
    if used == v:                                 # never cache a fallback under the ElevenLabs name
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cpath, "wb") as f:
            f.write(audio)
        files = sorted(os.listdir(CACHE_DIR), key=lambda n: os.path.getmtime(os.path.join(CACHE_DIR, n)))
        for n in files[:-800]:
            os.remove(os.path.join(CACHE_DIR, n))
    return {key: base64.b64encode(audio).decode("ascii"), "voice": used}


def _route_set_voice(req):
    v = (req.get("voice") or "").strip()
    v = ALIASES.get(v.lower(), v)
    if not re.fullmatch(r"(edge|eleven):[A-Za-z0-9_-]+(@[a-z0-9_]+)?", v):
        return {"error": "use one of: " + ", ".join(ALIASES) + " (or edge:<name> / eleven:<id>)"}
    storage.write_text(VOICE_FILE, v)
    return {"voice": v}


def _cmd_voice(text, m):
    """/voice, /voice finley: on WhatsApp the bridge answers it with a sample, on the laptop it comes here."""
    if not m.group("name"):
        return "Voices: finley, daniel, george (ElevenLabs); ryan, thomas (free). Switch with e.g. /voice finley"
    d = _route_set_voice({"voice": m.group("name")})
    return "Could not set that voice: " + d["error"] if d.get("error") else "Voice set to %s, sir." % d["voice"]


COMMANDS = [(re.compile(r"^\s*/voice(?:\s+(?P<name>\S+))?\s*$", re.I), _cmd_voice)]
ROUTES = {"POST /transcribe": _route_transcribe, "POST /tts": _route_tts, "POST /set_voice": _route_set_voice}
