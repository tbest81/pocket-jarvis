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
LOW_SHARE = 0.10
CACHE_DIR = config.data_path("tts_cache")
NONSPEECH = re.compile(r"^\W*(?:[<\[(][^>\])]*[>\])]|noise|silence|inaudible|unintelligible|music|no speech)?\W*$", re.I)
TRANSCRIBE_PROMPT = (
    "Transcribe this voice message exactly as spoken, in its original language. The speaker usually talks to his "
    "assistant in ENGLISH (with a Turkish accent); he uses Turkish only for names, song or video titles, or when a "
    "whole sentence is clearly Turkish, so prefer an English reading when the audio is ambiguous. The assistant is "
    "named Jarvis, so a name at the start that sounds like Jarvis (e.g. Servis, Carvis) is 'Jarvis'. Output only "
    "the transcript. If it is silent or unintelligible, output nothing.")
# The microphone on the laptop is always on and its small "hey jarvis" detector is often wrong. On 29 Dec it took talk in the
# room for a call twice, and TRANSCRIBE_PROMPT, which expects the name, wrote "Jarvis." for a bump. So here nothing is expected.
WAKE_PROMPT = (
    "This is from a microphone that is always on in a student's room. A small detector thinks somebody just called the "
    "assistant with 'Hey Jarvis', but it is often wrong: it may be people talking to each other, a song, a video, a cough or a "
    "bump. Decide only by what you really hear. If somebody clearly calls the assistant by its name ('Hey Jarvis' or 'Jarvis', "
    "maybe with a Turkish accent), output 'JARVIS: ' and then exactly what is said to it after the name, in the original language "
    "(English or Turkish; nothing if only the name was said). Leave out what was said before the name. If the name is not clearly "
    "there, output only 'NOT CALLED'. When in doubt, output 'NOT CALLED'. Never guess the name from the words that follow.")
CALLED = re.compile(r"^\W*(?:hey\W+)?jarvis\b[\s:,.!?-]*(?P<said>.*)$", re.I | re.S)


# ---------------------------------------------------------------- transcription
def _route_transcribe(req):
    audio = base64.b64decode(req.get("audio_b64", ""))
    part = llm.types.Part.from_bytes(data=audio, mime_type=(req.get("mime") or "audio/ogg").split(";")[0])
    wake = bool(req.get("wake"))
    resp = llm.call([part, (WAKE_PROMPT if wake else TRANSCRIBE_PROMPT) + spoken.hint()],
                    models=config.FAST_MODELS + config.STRONG_MODELS, deadline_s=25)
    text = llm.text_of(resp)
    if wake:
        m = CALLED.match(text)
        said = m.group("said").strip() if m else ""
        return {"called": bool(m), "text": "" if not m else "Jarvis." if NONSPEECH.match(said) else "Jarvis, " + said}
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
        if fmt == "wav":           # the laptop plays plain 24 kHz WAV directly
            args = ["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", out + ".wav"]
            out += ".wav"
        else:                      # WhatsApp voice-note format
            args = ["-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "32k", out + ".ogg"]
            out += ".ogg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3] + args, check=True, timeout=90)
        with open(out, "rb") as f:
            return f.read(), v


def _route_tts(req):
    text = speakable(req.get("text", ""))
    fmt = "wav" if req.get("fmt") == "wav" else "ogg"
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
