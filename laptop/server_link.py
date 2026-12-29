"""Talking to the Jarvis server: the SSH tunnel, questions, speech-to-text and text-to-speech."""
import base64
import io
import queue
import re
import socket
import subprocess
import threading
import time
import wave

import numpy as np
import requests

from common import API, BOT_URL, SERVER, SR, log
from speech_text import NONSPEECH


tunnel = None


def port_open():
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", 8765))
        return True
    except OSError:
        return False
    finally:
        s.close()


_tunnel_lock = threading.Lock()     # the watchdog and a question may both find the tunnel down at once


def ensure_tunnel():
    with _tunnel_lock:
        _ensure_tunnel()


def _ensure_tunnel():
    global tunnel
    if port_open():
        return
    if tunnel is not None and tunnel.poll() is None:
        return
    if not SERVER:
        log("JARVIS_SERVER is missing in jarvis-data\\laptop.env, cannot reach the server")
        return
    log("tunnel down, reconnecting")
    tunnel = subprocess.Popen(
        ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15",
         "-o", "ServerAliveCountMax=3", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "-L", "8765:127.0.0.1:8765", SERVER],
        creationflags=0x08000000)


def tunnel_watchdog():
    while True:
        try:
            ensure_tunnel()
        except Exception as e:
            log("tunnel watchdog error", e)
        time.sleep(4)


def server_call(path, payload, timeout=60):
    ensure_tunnel()
    for _ in range(16):
        if port_open():
            break
        time.sleep(0.5)
    r = requests.post(BOT_URL + path, json=payload, timeout=timeout)
    d = r.json()
    if d.get("error"):
        raise RuntimeError(d["error"])
    return d


def _wav_b64(audio):
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def transcribe(audio, wake=False):
    """What was said. wake: the audio starts with the seconds that sounded like "hey jarvis"; if he was not called in it,
    the answer is empty. A server that does not know the question yet answers as before."""
    t0 = time.time()
    payload = {"audio_b64": _wav_b64(audio), "mime": "audio/wav", "wake": wake}
    # Gemini usually answers in ~1.3 s but sometimes stalls for 5-8 s. If the first request is slow,
    # send the same audio again and take whichever answer arrives first.
    results = queue.Queue()

    def attempt():
        try:
            got = server_call("/transcribe", payload, timeout=30)
            if wake and got.get("called") is False:
                log("not called: the room only sounded like \"hey jarvis\", heard:", got.get("heard", "?"))
            results.put(("ok", got.get("text", "")))
        except Exception as e:
            results.put(("err", e))

    threading.Thread(target=attempt, daemon=True).start()
    sent, errors = 1, 0
    deadline = 2.6 + len(audio) / SR * 0.15
    while True:
        try:
            kind, val = results.get(timeout=deadline if sent == 1 else 30)
        except queue.Empty:
            if sent == 1:
                log("stt slow, sending a second request")
                threading.Thread(target=attempt, daemon=True).start()
                sent = 2
                continue
            log("cloud stt error", "timeout")
            return ""
        if kind == "ok":
            text = val
            break
        errors += 1
        if errors >= sent:
            log("cloud stt error", val)
            return ""
    log("stt cloud %.1fs: %s" % (time.time() - t0, text[:80]))
    if NONSPEECH.match(text.strip()):
        return ""
    words = text.lower().split()
    if len(words) > 12 and len(set(words)) <= max(4, len(words) // 6):
        log("ignored repeated text:", text[:60])
        return ""
    return text.strip()


def _fetch_wav(chunk):
    d = server_call("/tts", {"text": chunk, "fmt": "wav"}, timeout=60)
    with wave.open(io.BytesIO(base64.b64decode(d["wav_b64"])), "rb") as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
    return rate, data, d.get("voice", "?")


def think(text, spoken=False):
    """The server's answer. spoken: it was heard, not typed, so the server asks before it touches money."""
    m = re.match(r"^remember( that)?[ ,:]*(.+)$", text, re.I)
    if m:
        text = "remember: " + m.group(2)
    ensure_tunnel()
    for _ in range(16):
        if port_open():
            break
        time.sleep(0.5)
    try:
        r = requests.post(API, json={"text": text, "via": "pc-voice" if spoken else "pc"}, timeout=120)
        reply = r.json()["reply"]
    except Exception as e:
        log("api error", e)
        return "I cannot reach my server."
    return reply.replace("*", "").replace("#", "").strip()
