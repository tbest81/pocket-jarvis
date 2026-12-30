"""A second pair of ears: ElevenLabs Scribe writes down what he said. voice.py uses it when it has turned out to be the better one for his
voice (laptop/record_sentences.py lets him read a few sentences and compares), and falls back to Gemini when it fails.

  POST /stt_try {"audio_b64", "mime"} -> {"gemini": {"text", "secs"}, "scribe": {"text", "secs"} or {"error"}}
  POST /stt_use {"engine": "gemini" or "scribe"} -> {"engine"}"""
import base64
import json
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


def chosen():
    return storage.read_text(CHOICE).strip() or "gemini"


def _names():
    """What is in no dictionary: his commands and the coins he may name now."""
    from .. import spoken
    from . import copytrade
    return [*HIS_WORDS, *dict.fromkeys(copytrade._short(c) for c in spoken._known()[:12])]


def _form(fields, sound, name, mime):
    """multipart/form-data; a list is sent as the same field several times."""
    edge = uuid.uuid4().hex
    out = b""
    for k, v in fields:
        out += ('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (edge, k, v)).encode("utf-8")
    head = '--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\nContent-Type: %s\r\n\r\n' % (edge, name, mime)
    return out + head.encode("utf-8") + sound + ("\r\n--%s--\r\n" % edge).encode("utf-8"), "multipart/form-data; boundary=" + edge


def listen(audio, mime="audio/wav", seconds=WAIT):
    """The words in the recording ("" = nothing was said). Raises when ElevenLabs does not answer or refuses."""
    with open(KEY, encoding="utf-8") as f:
        key = f.read().strip()
    fields = [("model_id", MODEL), ("language_code", "eng"), ("secondary_language_codes", "tur"), ("tag_audio_events", "false"),
              ("timestamps_granularity", "word"), ("temperature", "0"), *(("keyterms", n[:50]) for n in _names())]
    body, kind = _form(fields, audio, "a.wav" if "wav" in mime else "a.ogg", mime)
    req = urllib.request.Request(URL, data=body, headers={"xi-api-key": key, "Content-Type": kind, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=seconds) as r:
            return str(json.loads(r.read()).get("text") or "").strip()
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
