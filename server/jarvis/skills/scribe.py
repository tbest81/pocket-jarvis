"""A second pair of ears: ElevenLabs Scribe writes down what he said. voice.py uses it when it has turned out to be the better one for his
voice (laptop/record_sentences.py lets him read a few sentences and compares), and falls back to Gemini when it fails.

  POST /stt_try {"audio_b64", "mime"} -> {"gemini": {"text", "secs"}, "scribe": {"text", "secs"} or {"error"}}
  POST /stt_use {"engine": "gemini" or "scribe"} -> {"engine"}"""
import base64
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request
import uuid

from .. import config, storage
from ..log import log

URL = "https://api.elevenlabs.io/v1/speech-to-text"
KEY = config.secret_path("elevenlabs.key")
MODEL = "scribe_v3"
CHOICE = "stt_engine.txt"
WAIT = 6                         # seconds; then Gemini is asked
HIS_WORDS = ("Jarvis", "trade durum", "trade gir", "trade kapat", "trade dur", "trade kontrol", "BingX", "Telegram")
# Artists he plays (30 Dec: "Mertcan Bahar" was written down as "Mercan Bahar"); names that are ordinary words need no hint, and one that
# sounds like his call must not be here: with "Heijan" in it "hey jarvis" became "Heijan versiyonu", and he was not heard
ARTISTS = ("Ati242", "Uzi", "Era7capone", "Khontkar", "13 Killoki", "Lvbel C5", "Blok3", "Çakal", "ElMusto", "Swirf", "Ben Fero", "Keisan",
           "Zen-G", "Gazapizm", "Sagopa Kajmer", "Şanışer", "Ezhel", "Hidra", "Şehinşah", "Reynmen", "Mode XL", "Server Uraz",
           "Young Bego", "Allame", "Mertcan Bahar", "Da Poet")
NAMES = "names.txt"                # those he added himself: "isim ekle ..."
MOST = 90                          # from 100 on every request costs at least 20 seconds of listening


def chosen():
    return storage.read_text(CHOICE).strip() or "gemini"


def _added():
    return [n for n in storage.read_text(NAMES).splitlines() if n.strip()]


def _names(music=True):
    """What is in no dictionary: his commands, the coins he may name now, the traders, artists, and what he taught it. music=False: on
    the phone he plays nothing, and every name he will not say is one more that his words can be taken for."""
    from .. import spoken
    from . import copytrade
    coins = [copytrade._short(c) for c in spoken._known()[:12]]
    return list(dict.fromkeys([*HIS_WORDS, *coins, *config.TRADERS, *_added()[-30:], *(ARTISTS if music else ())]))[:MOST]


def _cmd_add(text, m):
    """A name it writes down wrongly, typed once the right way."""
    name = re.sub(r"[<>{}\[\]\\]", "", " ".join(m.group(1).split())).strip(" .,:;\"'")
    if not name or len(name) > 50 or len(name.split()) > 5:
        return "İsim en fazla 5 kelime olabilir, sir."
    names = [n for n in _added() if n.lower() != name.lower()] + [name]
    storage.write_text(NAMES, "\n".join(names[-200:]))
    return "Tamam, sir. Artık “%s” dediğinizde öyle yazacağım." % name


def _cmd_list(text, m):
    if not _added():
        return "Henüz isim öğretmediniz, sir. Örnek: *isim ekle Mertcan Bahar*"
    return "Öğrettiğiniz isimler: %s." % ", ".join(_added())


COMMANDS = [(re.compile(r"^\W*(?:isim ekle|add (?:the )?name)\b[:\s]+(\S.*)$", re.I | re.S), _cmd_add),
            (re.compile(r"^\W*isimler(?:im)?\W*$", re.I), _cmd_list)]


def _form(fields, sound, name, mime):
    """multipart/form-data; a list is sent as the same field several times."""
    edge = uuid.uuid4().hex
    out = b""
    for k, v in fields:
        out += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (edge, k, v)).encode("utf-8")
    head = '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (edge, name, mime)
    return out + head.encode("utf-8") + sound + ("\r\n--%s--\r\n" % edge).encode("utf-8"), "multipart/form-data; boundary=" + edge


def _sure(d):
    """How sure it is of its words, 0 to 1, or None when it does not say."""
    logs = [w["logprob"] for w in d.get("words") or [] if w.get("type", "word") == "word" and isinstance(w.get("logprob"), (int, float))]
    return math.exp(sum(logs) / len(logs)) if logs else None


def listen(audio, mime="audio/wav", seconds=WAIT):
    """The words in the recording ("" = nothing was said). Raises when ElevenLabs does not answer or refuses."""
    return heard(audio, mime, seconds)[0]


def heard(audio, mime="audio/wav", seconds=WAIT, music=True):
    """(the words, how sure it is of them or None)."""
    with open(KEY, encoding="utf-8") as f:
        key = f.read().strip()
    fields = [("model_id", MODEL), ("language_code", "eng"), ("secondary_language_codes", "tur"), ("tag_audio_events", "false"),
              ("timestamps_granularity", "word"), ("temperature", "0"), *(("keyterms", n[:50]) for n in _names(music))]
    body, kind = _form(fields, audio, "a.wav" if "wav" in mime else "a.ogg", mime)
    req = urllib.request.Request(URL, data=body, headers={"xi-api-key": key, "Content-Type": kind, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=seconds) as r:
            d = json.loads(r.read())
        return str(d.get("text") or "").strip(), _sure(d)
    except urllib.error.HTTPError as e:
        raise RuntimeError("ElevenLabs %d: %s" % (e.code, e.read().decode("utf-8", "replace")[:200])) from None


def _route_try(req):
    """Both on the same recording at the same time."""
    from . import voice
    audio, mime, out = base64.b64decode(req.get("audio_b64", "")), (req.get("mime") or "audio/wav").split(";")[0], {}

    def run(name, hear):
        t0 = time.monotonic()
        try:
            out[name] = {"text": hear(), "secs": round(time.monotonic() - t0, 2)}
        except Exception as e:
            log("scribe", name, "failed:", repr(e)[:200])
            out[name] = {"error": str(e)[:200]}
    jobs = [threading.Thread(target=run, args=("gemini", lambda: voice.by_gemini(audio, mime, False))),
            threading.Thread(target=run, args=("scribe", lambda: listen(audio, mime, 20)))]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join(40)
    return out


def _route_use(req):
    if req.get("engine") not in ("gemini", "scribe"):
        return {"error": "gemini or scribe"}
    storage.write_text(CHOICE, req["engine"])
    log("scribe", "from now on he is written down by", req["engine"])
    return {"engine": chosen()}


ROUTES = {"POST /stt_try": _route_try, "POST /stt_use": _route_use}
