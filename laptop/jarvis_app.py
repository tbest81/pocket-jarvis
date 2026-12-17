import time as _t0mod; _T0 = _t0mod.time()  # launch timestamp, for startup timing in voice.log
import os
import re
import sys
import time
import socket
import threading
import queue
import subprocess
from collections import deque

HOME = os.path.expanduser("~")
LOG = os.path.join(HOME, "jarvis-data", "voice.log")
os.makedirs(os.path.dirname(LOG), exist_ok=True)
sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)

import numpy as np
import requests
import sounddevice as sd
import io
import wave
import base64
from PySide6.QtCore import Qt, QObject, QTimer, Signal, QPropertyAnimation, QEasingCurve, QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QLabel

import jarvis_hud
try:
    import local_commands as lc
except Exception as e:
    lc = None
    print("local_commands failed:", e, flush=True)

SR = 16000
BLOCK = 800
SIL_BLOCKS = int(1.0 * SR / BLOCK)  # was 0.6s: too quick, cut sentences off mid-pause (e.g. recalling a song title)
MAX_BLOCKS = int(30 * SR / BLOCK)
PRE_BLOCKS = int(0.6 * SR / BLOCK)
SPEAK_MAX = 400
FOLLOW_UP = 5  # seconds after a reply in which a follow-up needs no 'hey jarvis'
VOICE_SUBTITLES = False
# Artists he plays: kept for item 8 (better speech recognition), to hint the transcriber at these names.
ARTISTS = (
    "Ati242 Uzi Era7capone Khontkar 13 Killoki Motive Lvbel C5 Blok3 Organize "
    "Cakal ElMusto Swirf Ben Fero Heijan Muti Keisan Zen-G Gazapizm Contra Vio "
    "Ceza Sagopa Kajmer Sanisher Ezhel Hidra Sehinsah Tepki Reynmen Mode XL "
    "Server Uraz Young Bego No Microphone Patron Allame Mertcan Bahar Da Poet"
)
HALLUC = {"thank you", "thanks for watching", "thank you for watching", "thanks for listening", "please subscribe", "subscribe", "see you next time", "see you in the next video", "thanks", "you", "bye", "okay", "so", "yeah", "hmm", "uh", "oh", "um"}
NOISE = {"floor": 0.004}
SPEAK_LOCAL = False


YES_NO_RE = re.compile(r"(?:yes|yeah|yep|sure|do it|go ahead|confirm|no|nope|cancel|evet|tamam|olur|yap|hayır|hayir|iptal)"
                       r"(?:,? (?:please|sir|jarvis))?", re.I)
SHORT_CMD_RE = re.compile(r"(?:pause|stop|resume|continue|next|skip|previous|louder|quieter|"
                          r"volume (?:up|down|\d{1,3}(?: ?(?:%|percent))?)|close (?:the )?doc\w*|wake up(?: jarvis)?|"
                          r"durdur|duraklat|dur|devam(?: et)?|sonraki(?: şarkı)?|geç|önceki|sesi? (?:aç|kıs|\d{1,3}))",
                          re.I)
CLOSE_DOC_RE = re.compile(r"^\W*(?:please\s+)?(?:close|clear|forget|end|drop)\W+(?:the\s+|that\s+|this\s+)?"
                          r"(?:doc|docs|dock|doc\.|document|dodge|pdf|file|duck)\b", re.I)


def _local_failed(t):
    return t.startswith(("Something went wrong", "I could not", "I found nothing", "My YouTube", "I cannot"))
WAKE_RE = re.compile(r"\b(jarvis|jarvas|jervis|garvis|jarvus|harvis|jairus|jarvish|jarves|jarvez|jarvice|jarvic|gervis|jervas)\b", re.I)

# Whisper often garbles longer/less-common crypto terms into real dictionary
# words it knows ("Ethereum" -> "Eterio"/"Aeternium"). A blind fuzzy-match
# against a coin-name list was tried and rejected here: it also mis-fires on
# ordinary words ("reminder" -> "render" at 0.86 similarity, "weather" ->
# "tether" at 0.77, "please" -> "pepe" at 0.60), which would silently break
# unrelated commands like setting reminders. So this uses two safer layers
# instead: (1) exact ticker-word matching, only applied when the sentence
# already contains a clear crypto-context word, and (2) an explicit, easily
# extended list of mishearings actually observed in voice.log. It won't catch
# every possible coin sight-unseen, but it never corrupts unrelated commands,
# and extending it when a new coin trips it up is a one-line addition.
# Only tickers that aren't also ordinary Turkish/English words, so they never
# get pulled out of a song title, a Turkish sentence, or any other command
# ("sol"=left, "ada"=island, "ton", "dot", "uni", "sui", "sei", "atom", "link"
# are all real words in everyday use and were deliberately left out).
_COIN_TICKERS = {
    "btc": "bitcoin", "eth": "ethereum", "xrp": "ripple", "doge": "dogecoin",
    "ltc": "litecoin", "avax": "avalanche", "matic": "polygon", "trx": "tron",
    "shib": "shiba inu", "xmr": "monero", "xlm": "stellar",
    "bnb": "binance coin", "usdt": "tether", "usdc": "usd coin",
}
_CRYPTO_TRIGGERS = {"price", "worth", "coin", "crypto", "trading", "chart", "ath",
                     "portfolio", "position", "pump", "dump", "buy", "sell", "token",
                     "market", "ticker", "value", "bingx", "futures"}
_MISHEAR = {
    r"\b(eterio|etherio|aeternium|aeterium|etherium|etherum|ethirium|atherium|a theorem|a theorum|ether ium)\b": "ethereum",
    r"\bbit coin\b": "bitcoin",
    r"\b(prayer|praise|prize)\b": "price",
    r"\ba+\.?a+\.?t+\.?h+\.?\b": "ATH",
    r"\ball time high\b": "ATH",
}


def _fix_misheard(text):
    lower = text.lower()
    has_crypto_context = any(re.search(r"\b" + re.escape(t) + r"\b", lower) for t in _CRYPTO_TRIGGERS)
    if has_crypto_context:
        words = text.split()
        for idx, w in enumerate(words):
            m = re.match(r"^([A-Za-z]+)([’']s)?[,.!?]*$", w)
            if m and m.group(1).lower() in _COIN_TICKERS:
                words[idx] = _COIN_TICKERS[m.group(1).lower()] + (m.group(2) or "")
        text = " ".join(words)
    for pat, repl in _MISHEAR.items():
        text = re.sub(pat, repl, text, flags=re.I)
    return text
API = "http://127.0.0.1:8765/ask"


def _setting(name, default=""):
    """A setting from the environment or ~/jarvis-data/laptop.env (personal values never live in the code)."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(os.path.join(HOME, "jarvis-data", "laptop.env"), encoding="utf-8-sig") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k.strip() == name and v.strip():
                    return v.strip()
    except FileNotFoundError:
        pass
    return default


SERVER = _setting("JARVIS_SERVER")          # e.g. root@203.0.113.10 (the server Jarvis runs on)

STATE = {"ui": "thinking", "level": 0.0, "listening": True, "follow": False, "follow_min": 3, "busy": False, "follow_until": 0.0}
tunnel = None
stt = None
stt_fast = None
tts = None
stream = None
BRIDGE = None


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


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


def ensure_tunnel():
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


def open_stream():
    global stream
    try:
        if stream is not None:
            stream.stop()
            stream.close()
    except Exception:
        pass
    stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK)
    stream.start()


def flush():
    if stream is None:
        return
    n = stream.read_available
    if n:
        stream.read(n)


def _speakable(t):
    t = re.sub(r"[*_`#]+", "", t)
    t = re.sub(r"\s*,\s*sir\s*,", ",", t, flags=re.I)
    t = t.strip()  # sir-once
    if t and not re.search(r"\bsir\b", t, flags=re.I):
        m = re.search(r"[.!?]*\s*$", t)
        end = m.group(0).strip() or "."
        body = t[: len(t) - len(m.group(0))].rstrip(" ,;:")
        t = body + ", sir" + end
    return t


def listen(threshold, max_wait, long_ok=False):
    pre = deque(maxlen=PRE_BLOCKS)
    frames = []
    started = False
    silent = 0
    waited = 0.0
    while True:
        if not STATE["listening"]:
            return None
        block = stream.read(BLOCK)[0][:, 0].copy()
        rms = float(np.sqrt(np.mean(block ** 2)))
        thr = max(0.010, NOISE["floor"] * 3.0)
        loud = rms > thr
        if not started and not loud:
            NOISE["floor"] = 0.97 * NOISE["floor"] + 0.03 * rms
        if not STATE["busy"]:
            if started or STATE["follow"] or long_ok:
                STATE["ui"] = "listening"
                STATE["level"] = min(1.0, rms * 9.0)
            else:
                STATE["ui"] = "idle"
                STATE["level"] = 0.0
        if not started:
            if loud:
                started = True
                frames = list(pre) + [block]
            else:
                pre.append(block)
                waited += BLOCK / SR
                if waited >= max_wait:
                    return None
        else:
            frames.append(block)
            silent = 0 if loud else silent + 1
            # long sentences get a bit more pause tolerance (thinking mid-sentence), no 7 s cut any more
            sil_need = SIL_BLOCKS if len(frames) * BLOCK / SR < 4.0 else int(1.4 * SR / BLOCK)
            cap = MAX_BLOCKS if (long_ok or not STATE["follow"]) else int(15 * SR / BLOCK)
            if silent >= sil_need or len(frames) >= cap:
                return np.concatenate(frames)


# ---------------------------------------------------------------- cloud voice
# Hearing and speaking now happen on the server: Gemini transcribes (much better
# with Turkish names than local Whisper), ElevenLabs speaks with the same voice as
# WhatsApp (set there with /voice). Locally only the tiny "hey jarvis" detector runs.
WAKE_THRESHOLD = 0.3   # his 'hey jarvis' scores 0.2-0.5; other sounds stay at 0.00-0.03
# The laptop mic records very quietly (speech peaks ~0.03-0.1), and the wake model expects
# normal levels, so the audio is boosted before it. Tunable in jarvis-data/wake_gain.txt.
WAKE_GAIN = 8.0
oww = None
BOT_URL = "http://127.0.0.1:8765"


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


# what the transcriber writes when there was no real speech ("<noise>", "[inaudible]", "(silence)")
NONSPEECH = re.compile(r"^\W*(?:[<\[(][^>\])]*[>\])]|noise|silence|inaudible|unintelligible|music|no speech)?\W*$", re.I)


def transcribe(audio):
    t0 = time.time()
    payload = {"audio_b64": _wav_b64(audio), "mime": "audio/wav"}
    # Gemini usually answers in ~1.3 s but sometimes stalls for 5-8 s. If the first request is slow,
    # send the same audio again and take whichever answer arrives first.
    results = queue.Queue()

    def attempt():
        try:
            results.put(("ok", server_call("/transcribe", payload, timeout=30).get("text", "")))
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


def _tts_chunks(text):
    """Split into sentences, merging very short ones, so the first one can play sooner."""
    parts = [x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
    chunks = []
    for part in parts:
        if chunks and len(chunks[-1]) < 40:
            chunks[-1] += " " + part
        else:
            chunks.append(part)
    return chunks or [text]


def _fetch_wav(chunk):
    d = server_call("/tts", {"text": chunk, "fmt": "wav"}, timeout=60)
    with wave.open(io.BytesIO(base64.b64decode(d["wav_b64"])), "rb") as w:
        rate = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768.0
    return rate, data, d.get("voice", "?")


def say(text):
    """Speak with the cloud voice. Sentence 1 starts playing while the rest is still being made."""
    text = _speakable(text)
    if not text:
        return
    if len(text) > SPEAK_MAX:      # long answers: speak the start, the full text is in Recent (saves credits)
        cut = text[:SPEAK_MAX]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[:end + 1] if end > SPEAK_MAX // 3 else cut.rsplit(" ", 1)[0] + "..."
    t0 = time.time()
    q = queue.Queue()

    def producer():
        for chunk in _tts_chunks(text):
            try:
                q.put(_fetch_wav(chunk))
            except Exception as e:
                log("cloud tts error", e)
                q.put(e)
        q.put(None)

    threading.Thread(target=producer, daemon=True).start()
    out, played_any = None, False
    try:
        while True:
            item = q.get()
            if item is None:
                break
            if isinstance(item, Exception):
                continue
            rate, data, voice = item
            if out is None:
                log("tts first audio %.1fs (%s)" % (time.time() - t0, voice))
                STATE["ui"] = "speaking"
                out = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                out.start()
            played_any = True
            step = rate // 20
            for i in range(0, len(data), step):
                blk = data[i:i + step]
                STATE["level"] = min(1.0, float(np.sqrt(np.mean(blk ** 2))) * 5.0) if len(blk) else 0.0
                out.write(blk.reshape(-1, 1))
    finally:
        STATE["level"] = 0.0
        if out is not None:
            try:
                out.stop()
                out.close()
            except Exception:
                pass
    if not played_any:
        bubble(text)                      # at least show it if the voice is unavailable
    time.sleep(0.2)
    flush()


def _wake_gain():
    try:
        with open(os.path.join(HOME, "jarvis-data", "wake_gain.txt"), encoding="utf-8") as f:
            return float(f.read().strip())
    except Exception:
        return WAKE_GAIN


def wait_for_wake():
    """Block until 'hey jarvis' is heard (True) or listening is switched off (False)."""
    oww.reset()
    gain = _wake_gain()
    buf = np.zeros(0, dtype=np.int16)
    best, best_t, peak = 0.0, time.time(), 0.0
    while True:
        if not STATE["listening"]:
            return False
        block = stream.read(BLOCK)[0][:, 0]
        if not STATE["busy"]:
            STATE["ui"] = "idle"
            STATE["level"] = 0.0
        peak = max(peak, float(np.max(np.abs(block))))
        buf = np.concatenate([buf, (np.clip(block * gain, -1.0, 1.0) * 32767).astype(np.int16)])
        while len(buf) >= 1280:
            frame, buf = buf[:1280], buf[1280:]
            score = max(oww.predict(frame).values())
            best = max(best, score)
            if score >= WAKE_THRESHOLD:
                log("wake word (%.2f, gain %.0f)" % (score, gain))
                return True
        if time.time() - best_t >= 3.0:          # diagnostics: something was said but not enough
            if best >= 0.05 or peak >= 0.05:
                log("wake check: best score %.2f, mic peak %.3f (gain %.0f)" % (best, peak, gain))
            best, best_t, peak = 0.0, time.time(), 0.0

def think(text):
    m = re.match(r"^remember( that)?[ ,:]*(.+)$", text, re.I)
    if m:
        text = "remember: " + m.group(2)
    ensure_tunnel()
    for _ in range(16):
        if port_open():
            break
        time.sleep(0.5)
    try:
        r = requests.post(API, json={"text": text}, timeout=120)
        reply = r.json()["reply"]
    except Exception as e:
        log("api error", e)
        return "I cannot reach my server."
    return reply.replace("*", "").replace("#", "").strip()


def recent(text):
    if BRIDGE is not None:
        BRIDGE.recent.emit(text)


def bubble(text, secs=None):
    if BRIDGE is not None:
        BRIDGE.bubble.emit(text, secs if secs else min(6.0, max(2.5, len(text) / 30.0)))


def run_text(text):
    STATE["busy"] = True
    STATE["ui"] = "thinking"
    STATE["level"] = 0.0
    try:
        # typed "jarvis wake up" -> "wake up": drop a leading wake word so local commands still match
        cmd = re.sub(r"^\s*" + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", text, flags=re.I).strip() or text
        local = lc.handle(cmd) if lc else None
        reply = local if local is not None else think(text)
    except Exception as e:
        log("typed command error", e)
        reply = "Something went wrong, sir."
    log("typed:", text, "->", reply)
    recent("Jarvis: " + reply)
    bubble(reply)
    STATE["busy"] = False
    STATE["ui"] = "idle"


def voice_loop():
    try:
        ensure_tunnel()
        from openwakeword.model import Model
        try:
            import openwakeword.utils as owu
            owu.download_models(["hey_jarvis"])
        except Exception as e:
            log("wake model download skipped:", e)
        globals()["oww"] = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        open_stream()
        levels = [float(np.sqrt(np.mean(stream.read(BLOCK)[0] ** 2))) for _ in range(20)]
        threshold = max(0.005, float(np.mean(levels)) * 2.5)
        NOISE["floor"] = max(0.002, float(np.mean(levels)))
    except Exception as e:
        log("startup error", e)
        STATE["ui"] = "paused"
        return
    STATE["ui"] = "idle"
    log("ready (cloud voice, wake word: hey jarvis)")
    errors = 0
    while True:
        try:
            if not STATE["listening"]:
                STATE["ui"] = "paused"
                STATE["level"] = 0.0
                flush()
                time.sleep(0.5)
                continue
            if STATE["follow"] and time.time() < STATE.get("follow_until", 0):
                # follow-up: answer without the wake word for a few seconds after a reply
                audio = listen(threshold, max(0.5, STATE["follow_until"] - time.time()))
                min_words = max(1, STATE.get("follow_min", 2))
                STATE["follow"] = False
                if audio is None:
                    continue
            else:
                STATE["follow"] = False
                if not wait_for_wake():
                    continue
                STATE["ui"] = "listening"
                STATE["ack"] = time.time()
                audio = listen(threshold, 5.0, long_ok=True)
                min_words = 1
                if audio is None:
                    log("wake word, but no command followed")
                    continue
            errors = 0
            if len(audio) < 6400 or STATE["busy"]:
                continue
            peak = float(np.max(np.abs(audio)))
            log("captured: %.1fs peak=%.3f" % (len(audio) / SR, peak))
            if peak > 0.0:
                audio = (audio * min(8.0, 0.9 / peak)).astype("float32")
            STATE["ui"] = "thinking"
            STATE["level"] = 0.0
            if min_words > 1 and peak < 0.045:
                log("follow-up capture too quiet (%.3f), ignored" % peak)
                STATE["ui"] = "idle"
                continue
            text = transcribe(audio)
            raw = text
            if WAKE_RE.search(raw[:25] or ""):
                min_words = 1          # "hey jarvis, ..." inside the follow-up window is a fresh command
            text = re.sub(r"^\s*(?:hey|hi|ok|okay)?[\s,]*" + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", text, flags=re.I).strip()
            if not text and WAKE_RE.search(raw or ""):
                # only "hey jarvis" was caught: keep listening for the actual question
                log("heard only the wake word, waiting for the question")
                STATE["follow"] = True
                STATE["follow_min"] = 1
                STATE["follow_until"] = time.time() + FOLLOW_UP
                STATE["ui"] = "listening"
                continue
            short_ok = bool(SHORT_CMD_RE.fullmatch(text.strip(" .,!?")))   # "pause", "next", "durdur"... in follow-up
            if not short_ok and STATE.get("asked") and YES_NO_RE.fullmatch(text.strip(" .,!?")):
                short_ok = True        # answering Jarvis's own question ("yes", "evet", "no")
            if (not text or (len(text.split()) < min_words and not short_ok)
                    or re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUC):
                log("heard: <nothing useful>", text[:40])
                STATE["ui"] = "idle"
                continue
            log("heard:", text)
            command = _fix_misheard(text)
            if CLOSE_DOC_RE.match(command):
                command = "close doc"
            recent("You: " + command)
            if VOICE_SUBTITLES:
                bubble("> " + command, 2.5)
            if re.search(r"\b(goodbye|go to sleep|stop listening|shut down)\b", command.lower()):
                say("Going quiet. Say hey Jarvis when you need me.")
                continue
            local = lc.handle(command) if lc else None
            if local is not None:
                log("local:", local)
                reply = local
            else:
                t0 = time.time()
                reply = think(command)
                log("reply (%.1fs):" % (time.time() - t0), reply)
            recent("Jarvis: " + reply)
            STATE["asked"] = reply.rstrip().endswith("?")
            if VOICE_SUBTITLES:
                bubble(reply)
            if local is None or SPEAK_LOCAL or _local_failed(local):
                say(reply)
            else:
                STATE["ack"] = time.time()
            STATE["follow"] = not (isinstance(local, str) and local.startswith(("Playing ", "Opening the top YouTube", "Searching YouTube")))
            STATE["follow_min"] = 3
            STATE["follow_until"] = time.time() + FOLLOW_UP if STATE["follow"] else 0.0
            STATE["ui"] = "idle"
        except Exception as e:
            log("error", e)
            STATE["ui"] = "idle"
            STATE["level"] = 0.0
            errors += 1
            time.sleep(1)
            if errors >= 3:
                try:
                    open_stream()
                    log("microphone stream reopened")
                except Exception as e2:
                    log("reopen failed", e2)
                errors = 0


class Bridge(QObject):
    bubble = Signal(str, float)
    recent = Signal(str)
    shot = Signal(object)          # a queue: the GUI thread puts a JPEG screenshot into it


def _grab_screen(q):
    """Runs in the GUI thread (Qt can only grab the screen there)."""
    try:
        from PySide6.QtCore import QBuffer, QIODevice
        pm = QGuiApplication.primaryScreen().grabWindow(0)
        if pm.width() > 1600:
            pm = pm.scaledToWidth(1600, Qt.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "JPG", 80)
        q.put(bytes(buf.data()))
    except Exception as e:
        q.put(e)


def screenshot_jpeg():
    q = queue.Queue()
    BRIDGE.shot.emit(q)
    item = q.get(timeout=10)
    if isinstance(item, Exception):
        raise item
    return item


class Bubble(QLabel):
    """Short notice at the top centre of the screen, in the HUD's red theme.
    Slides/fades in, stays a few seconds, fades out."""

    def __init__(self, orb):
        super().__init__()
        self.orb = orb
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWordWrap(True)
        self.setMaximumWidth(620)
        self.setStyleSheet(
            "QLabel { background: transparent; color: #f3e4e4; padding: 11px 20px 11px 24px; "
            "font-family: 'Segoe UI'; font-size: 14px; }")
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.slide = QPropertyAnimation(self, b"pos", self)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._fade_out)

    def paintEvent(self, e):
        from PySide6.QtGui import QPainter, QColor, QPen, QBrush, QPainterPath
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.setPen(QPen(QColor(225, 40, 40, 160), 1.2))
        p.setBrush(QBrush(QColor(16, 6, 8, 238)))
        p.drawPath(path)
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(r.left() + 7, r.top() + 9, 3.5, r.height() - 18), 1.7, 1.7)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(255, 42, 42)))
        p.drawPath(bar)
        p.end()
        super().paintEvent(e)

    def show_text(self, text, secs):
        self.hide_timer.stop()
        self.fade.stop()
        self.slide.stop()
        if getattr(self, "_hide_hooked", False):
            self.fade.finished.disconnect(self.hide)
            self._hide_hooked = False
        self.setText(text)
        # one line when it fits, otherwise a wide (not tall and narrow) box
        self.setFixedWidth(max(180, min(600, self.fontMetrics().horizontalAdvance(text) + 64)))
        self.setFixedHeight(self.heightForWidth(self.width()) + 6)
        screen = QGuiApplication.screenAt(self.orb.geometry().center()) or QGuiApplication.primaryScreen()
        sg = screen.availableGeometry()
        x = sg.left() + (sg.width() - self.width()) // 2
        y = sg.top() + 26
        self.setWindowOpacity(0.0)
        self.move(x, y - 14)
        self.show()
        self.raise_()
        self.slide.setDuration(220)
        self.slide.setStartValue(QPoint(x, y - 14))
        self.slide.setEndValue(QPoint(x, y))
        self.slide.setEasingCurve(QEasingCurve.OutCubic)
        self.fade.setDuration(220)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.slide.start()
        self.fade.start()
        self.hide_timer.start(int(secs * 1000))

    def _fade_out(self):
        self.fade.stop()
        self.fade.setDuration(350)
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(0.0)
        if not getattr(self, "_hide_hooked", False):
            self.fade.finished.connect(self.hide)
            self._hide_hooked = True
        self.fade.start()


class Controller:
    demo = False

    def __init__(self, app):
        self.app = app
        self.state = STATE

    def on_click_talk(self):
        if STATE["listening"]:
            STATE["follow"] = True
            STATE["follow_min"] = 1
            STATE["follow_until"] = time.time() + FOLLOW_UP

    def on_text(self, text):
        threading.Thread(target=run_text, args=(text,), daemon=True).start()

    def on_toggle_listening(self):
        STATE["listening"] = not STATE["listening"]
        STATE["follow"] = False
        STATE["ui"] = "idle" if STATE["listening"] else "paused"

    def on_quit(self):
        try:
            if tunnel is not None:
                tunnel.terminate()
        except Exception:
            pass
        self.app.quit()


APP_ID = "Karat.Jarvis"


def main():
    global BRIDGE, LOCK_SOCK
    LOCK_SOCK = socket.socket()
    try:
        LOCK_SOCK.bind(("127.0.0.1", 8766))
    except OSError:
        log("another Jarvis is already running, exiting")
        os._exit(0)
    try:   # own taskbar identity, so the pinned "Jarvis" shortcut and the running window are one button
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Jarvis")
    app.setApplicationDisplayName("Jarvis")
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis.ico")
    if os.path.exists(icon_path):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon_path))
    ctl = Controller(app)
    orb = jarvis_hud.HUD(ctl)  # full-screen red HUD by default; right-click to minimize to a small orb
    bub = Bubble(orb)
    BRIDGE = Bridge()
    BRIDGE.bubble.connect(bub.show_text)
    BRIDGE.recent.connect(orb.log.push)
    orb.show()
    log("window shown %.1fs after launch" % (time.time() - _T0))
    threading.Thread(target=voice_loop, daemon=True).start()
    threading.Thread(target=tunnel_watchdog, daemon=True).start()
    try:     # WhatsApp -> PC control (server reaches this through a reverse tunnel)
        import pc_remote
        BRIDGE.shot.connect(_grab_screen)
        pc_remote.serve(lc, screenshot_jpeg)
        if SERVER:
            threading.Thread(target=pc_remote.reverse_tunnel_loop, args=(SERVER, log), daemon=True).start()
        log("pc remote ready")
    except Exception as e:
        log("pc remote failed", e)
    code = app.exec()
    os._exit(code)


if __name__ == "__main__":
    main()
