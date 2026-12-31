"""Microphone and speaker: recording a command, the "hey jarvis" wake word, and playing answers."""
import os
import queue
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd

import echo
import voice_id
from common import HOME, SR, STATE, TO_SAY, bubble, log
from server_link import _fetch_wav
from speech_text import _speakable, _tts_chunks, spoken_part
from wake_model import fetch_wake_model, wake_model_class, wake_model_present  # noqa: F401  (jarvis_app finds them here)


BLOCK = 800
SIL_BLOCKS = int(1.0 * SR / BLOCK)  # was 0.6s: too quick, cut sentences off mid-pause (e.g. recalling a song title)
MAX_BLOCKS = int(30 * SR / BLOCK)
PRE_BLOCKS = int(0.6 * SR / BLOCK)
NOISE = {"floor": 0.004}
stream = None
_reader = [0]                       # the thread that reads the microphone: two of them would take each other's words


def open_stream():
    global stream
    _reader[0] = threading.get_ident()
    try:
        if stream is not None:
            stream.stop()
            stream.close()
    except Exception:
        pass
    stream = echo.wrap(sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK))
    stream.start()


def flush():
    if stream is None:
        return
    n = stream.read_available
    if n:
        stream.read(n)


def listen(max_wait, long_ok=False):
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
WAKE_THRESHOLD = 0.15
# Measured in his room on 30 Dec (record_room.py): 21 calls, best scores 0.20-0.81 in silence and 0.11-0.98 over loud music; with 0.3,
# the threshold until then, 4 of them were lost, with this one 1. Without echo.py 13 of the 15 over music were. Talk in the room scores
# 0.00-0.03, on 29 Dec also 0.35 and 0.49, and in 12 days of voice.log 41 times 0.15-0.29 (missed calls among them).
# So a weak score alone cannot tell them apart. What woke it is kept and sent with the command, and below SURE the server says
# whether "Jarvis" was called in it (transcribe(..., wake=True)); if not, nothing is answered. From SURE on he is believed
# without asking: on 29 Dec the server refused two clear calls (0.94 and 0.92) and Jarvis seemed broken.
# Where his voice is known (voice_id.py) a weaker call is enough, because anybody else's is refused: then all 21 were heard.
WAKE_HIS = 0.10
SURE = 0.6
RISING = 3             # frames (80 ms) after the threshold in which the score still rises: 0.41 at first is 0.81 two frames later
_score = [0.0]
_woken_by = deque(maxlen=int(2.0 * SR / BLOCK))
# The laptop mic records very quietly (speech peaks ~0.03-0.1), and the wake model expects
# normal levels, so the audio is boosted before it. Tunable in jarvis-data/wake_gain.txt.
WAKE_GAIN = 8.0
oww = None


def say(text):
    """Speak with the cloud voice. Sentence 1 starts playing while the rest is still being made. In the voice loop he may end it with
    "hey jarvis"; then STATE["cut"] is set, and what he says next is a command."""
    text = _speakable(text)
    if not text:
        return
    text = spoken_part(text)
    t0 = time.time()
    q = queue.Queue()
    mine = _reader[0] == threading.get_ident() and STATE["listening"]
    ear = Meanwhile() if mine and stream is not None and oww is not None else None
    if ear:
        flush()
        ear.start()

    def producer():
        for chunk in _tts_chunks(text):
            if ear and ear.called:
                break
            try:
                q.put((chunk, *_fetch_wav(chunk)))
            except Exception as e:
                log("cloud tts error", e)
                q.put(e)
        q.put(None)

    threading.Thread(target=producer, daemon=True).start()
    out, played_any = None, False
    try:
        while not (ear and ear.called):
            item = q.get()
            if item is None:
                break
            if isinstance(item, Exception):
                continue
            chunk, rate, data, voice = item
            if out is None:
                log("tts first audio %.1fs (%s)" % (time.time() - t0, voice))
                STATE["ui"] = "speaking"
                out = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
                out.start()
            played_any = True
            STATE["caption"] = (chunk, time.time(), len(data) / rate)               # the HUD shows the words in time with the voice
            step = rate // 20
            for i in range(0, len(data), step):
                if ear and ear.called:
                    break
                blk = data[i:i + step]
                STATE["level"] = min(1.0, float(np.sqrt(np.mean(blk ** 2))) * 5.0) if len(blk) else 0.0
                out.write(blk.reshape(-1, 1))
    finally:
        STATE["level"], STATE["caption"] = 0.0, None
        if out is not None:
            try:
                (out.abort if ear and ear.called else out.stop)()          # at once, or when all of it has been heard
                out.close()
            except Exception:
                pass
    if ear and ear.end():
        STATE["cut"] = True
        return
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


def unsure():
    """True when the last wake-up was so weak that the server should look for the name."""
    return _score[0] < SURE


def with_wake(audio):
    """The two seconds that woke him, then the command; each brought to a normal level, the call is often quieter."""
    parts = [np.concatenate(list(_woken_by)), audio] if _woken_by else [audio]
    return np.concatenate([(p * min(8.0, 0.9 / max(float(np.max(np.abs(p))), 1e-6))).astype("float32") for p in parts])


class Ear:
    """Hears "hey jarvis" in blocks of sound and keeps the last two seconds, which are what woke him."""

    def __init__(self, model, gain, least=WAKE_THRESHOLD):
        model.reset()
        self.model, self.gain, self.least, self.buf = model, gain, least, np.zeros(0, dtype=np.int16)
        self.best, self.top, self.more, self.deaf = 0.0, 0.0, 0, 0
        self.last = deque(maxlen=int(2.0 * SR / BLOCK))

    def again(self):
        """That call is dealt with: for 0.6 s its rest is not taken for another one. The detector itself goes on, because after a reset
        it needs a second to hear anything, and the owner may be calling right now."""
        self.deaf = int(0.6 * SR / BLOCK)

    def hears(self, block):
        """How sure it is that Jarvis has just been called, 0 = he was not."""
        self.last.append(block.copy())
        self.deaf = max(0, self.deaf - 1)
        self.buf = np.concatenate([self.buf, (np.clip(block * self.gain, -1.0, 1.0) * 32767).astype(np.int16)])
        while len(self.buf) >= 1280:
            frame, self.buf = self.buf[:1280], self.buf[1280:]
            score = float(max(self.model.predict(frame).values()))
            self.best = max(self.best, score)
            if self.deaf:
                continue
            if self.top or score >= self.least:       # the next frames say how sure it is; what comes in meanwhile is in last
                self.top, self.more = max(self.top, score), self.more + 1
                if self.top >= SURE or self.more > RISING:
                    sure, self.top, self.more = self.top, 0.0, 0
                    return sure
        return 0.0


def _his(ear, sure):
    """Was the call his own? Then what woke him is kept for the server."""
    like = voice_id.likeness(np.concatenate(list(ear.last)))
    how = "(%.2f, gain %.0f%s)" % (sure, ear.gain, "" if like is None else ", his voice %.2f" % like)
    if like is None or like >= voice_id.LIMIT:
        _score[0] = sure
        _woken_by.clear()
        _woken_by.extend(ear.last)
        log("wake word", how)
        return True
    log("somebody else called", how)
    ear.again()
    return False


class Meanwhile(threading.Thread):
    """Listens for his "hey jarvis" while Jarvis speaks. (30 Dec: he had to hear out a question of seven seconds before his yes.) With his
    recorded calls under another voice: 4 of 6 were heard when both were equally loud, 1 or 2 when Jarvis was twice as loud or more; no
    false one. echo.py is needed for it, without it none was heard."""

    def __init__(self):
        super().__init__(daemon=True, name="meanwhile")
        self.called = self.over = False

    def run(self):
        try:
            ear = Ear(oww, _wake_gain(), WAKE_HIS if voice_id.active() else SURE)
            while not self.over and not self.called:
                sure = ear.hears(stream.read(BLOCK)[0][:, 0])
                self.called = bool(sure) and _his(ear, sure)
            if self.called:                    # in these two seconds Jarvis speaks too: the server would not find the call in them
                _woken_by.clear()
                _score[0] = 1.0
        except Exception as e:
            log("he is not heard while I speak:", repr(e)[:120])

    def end(self):
        """The microphone belongs to the voice loop again. Did he call?"""
        self.over = True
        self.join(3)
        return self.called


def new_ear():
    """A second detector, for listening through a recording while the first one waits for him."""
    return Ear(wake_model_class()(wakeword_models=["hey_jarvis"], inference_framework="onnx"), _wake_gain(), WAKE_HIS)


def wait_for_wake():
    """Block until he calls "hey jarvis" (True), or listening is switched off or something is to be said (False). Nobody else's call
    counts (voice_id.py)."""
    ear = Ear(oww, _wake_gain())
    looked, peak = time.time(), 0.0
    while True:
        if not STATE["listening"] or TO_SAY:
            return False
        block = stream.read(BLOCK)[0][:, 0]
        if not STATE["busy"]:
            STATE["ui"] = "idle"
            STATE["level"] = 0.0
        peak = max(peak, float(np.max(np.abs(block))))
        ear.least = WAKE_HIS if voice_id.active() else WAKE_THRESHOLD
        sure = ear.hears(block)
        if sure and _his(ear, sure):
            return True
        if time.time() - looked >= 3.0:          # diagnostics: something was said but not enough
            if ear.best >= 0.05 or peak >= 0.05:
                log("wake check: best score %.2f, mic peak %.3f (gain %.0f)" % (ear.best, peak, ear.gain))
            ear.best, looked, peak = 0.0, time.time(), 0.0
