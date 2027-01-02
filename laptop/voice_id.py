"""Whose voice is it? What wakes Jarvis is compared with the owner's own "hey jarvis": nobody else, no film and no song wakes him.

A small speaker model (CAM++ of 3D-Speaker, Apache 2.0, 28 MB, fetched once) turns a piece of speech into 192 numbers, and two pieces of
the same voice point in the same direction. His voice is learned once from the recording of record_room.py: the app's own ear finds the
calls in it. Recording, model and profile stay in ~/jarvis-data on this computer. Without a recording everybody can call, as before.

Measured on 30 Dec with his 21 calls, in silence and over loud music, and with 940 artificial and 60 real other voices sent through his
room: his calls 0.75-0.92 (never below 0.52 from the other end of the room or beside a loud fan), the others 0.13-0.28 on average, fewer
than 1 of 100 above LIMIT. It is no lock: a very similar voice, or a recording of him, gets in."""
import hashlib
import os
import re
import threading
import time
from collections import deque

import numpy as np

import echo
from common import DATA, SR, log

URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
       "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx")
SHA256 = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"
MODEL = os.path.join(DATA, "voice-model.onnx")
PROFILE = os.path.join(DATA, "my-voice.npz")
RECORDING = os.path.join(DATA, "room-test.npz")
OFF = os.path.join(DATA, "any-voice.txt")        # there while everybody may call (right click on the window)
LIMIT = 0.50                                     # a call less like his than this is not his
SURELY, KEEP = 0.55, 40                          # from here on a call is learned from; so many of the newest are kept
SURELY_HIM = 0.4                                # his own words after an answer have 0.41 to 0.74
NOT_HIM = 0.25                                   # what is said after an answer, without a call: songs reach 0.20, other people about 0.3
LEAST, ENOUGH = 1.0, 5                           # seconds of speech that can be compared; calls that make a profile
_model, _him = [None], [None]
_calls = {"calls": [], "later": [], "of": 0.0}         # the recorded ones, the newest answered ones, the time of the recording
_lock = threading.Lock()


# ---------------------------------------------------------------- sound -> 192 numbers
FRAME, HOP, FFT, MEL = 400, 160, 512, 80


def _bank():
    def mel(f):
        return 1127.0 * np.log(1.0 + f / 700.0)
    at, m = np.linspace(mel(20.0), mel(7600.0), MEL + 2), mel(np.arange(FFT // 2 + 1) * SR / FFT)
    up = (m[None] - at[:-2, None]) / (at[1:-1] - at[:-2])[:, None]
    down = (at[2:, None] - m[None]) / (at[2:] - at[1:-1])[:, None]
    return np.maximum(0, np.minimum(up, down))


BANK = _bank()
WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FRAME) / (FRAME - 1))) ** 0.85


def fbank(x):
    """The log mel spectrum the model was trained on, number for number that of Kaldi (dither 0, frames centred, ends mirrored)."""
    x = np.asarray(x, "float64")
    i = HOP // 2 - FRAME // 2 + np.arange((len(x) + HOP // 2) // HOP)[:, None] * HOP + np.arange(FRAME)[None]
    i = np.where(i < 0, -i - 1, i)
    f = x[np.where(i >= len(x), 2 * len(x) - 1 - i, i)]
    f = f - f.mean(1, keepdims=True)
    f = np.concatenate([f[:, :1] * 0.03, f[:, 1:] - 0.97 * f[:, :-1]], 1) * WINDOW
    return np.log(np.maximum(np.abs(np.fft.rfft(f, FFT)) ** 2 @ BANK.T, 1.1920928955078125e-07)).astype("float32")


def _unit(v):
    return v / (np.linalg.norm(v) + 1e-9)


def _numbers(x):
    f = fbank(x)
    m = _model[0]
    return _unit(m.run(None, {m.get_inputs()[0].name: (f - f.mean(0))[None]})[0][0])


def _spoken(x, longest, least, gap=0.25):
    """The last thing said in x: from its end back to the first pause, least to longest seconds."""
    step = SR // 50
    n = len(x) // step
    level = np.sqrt(np.mean(x[:n * step].reshape(n, step) ** 2, 1))
    on = np.flatnonzero(level > max(0.2 * np.percentile(level, 97), 0.003))
    if not len(on):
        return x[:0]
    first = last = on[-1]
    for k in on[::-1]:
        if (first - k) * step > gap * SR or (last - k) * step > longest * SR:
            break
        first = k
    first = min(first, last - int(least * SR / step))
    return x[max(0, first * step - SR // 20):(last + 1) * step + SR // 10]


def _views(two_seconds):
    """The call cut out, and simply the last 1.2 seconds: with music around it sometimes the one is better, sometimes the other."""
    cut = _spoken(two_seconds, 1.3, 0.7)
    return [_numbers(v) for v in (cut, two_seconds[-int(1.2 * SR):]) if len(v) > SR // 2]


# ---------------------------------------------------------------- the questions of the app
def known():
    return _him[0] is not None


def active():
    return known() and not os.path.exists(OFF)


def likeness(two_seconds):
    """How much the call that woke him sounds like the owner (-1..1); None = everybody may call."""
    return _safely(lambda: max((float(v @ _him[0]) for v in _views(two_seconds)), default=0.0))


def talk(sound):
    """The same for a sentence. None too when it is too short to say anything about."""
    def compare():
        said = _spoken(sound, 6.0, 0.0, gap=1.0)
        return float(_numbers(said) @ _him[0]) if len(said) >= LEAST * SR else None
    return _safely(compare)


def remember(two_seconds):
    """A call of his that was answered: his voice is not the same every day (0.80 in the recording, 0.63 an hour later), so the newest
    calls count as much as the recorded ones. Only what is surely his is taken, nobody else came that near."""
    def add():
        like = likeness(two_seconds)
        if like is None or like < SURELY:
            return None
        with _lock:
            _calls["later"] = [*_calls["later"], _unit(np.sum(_views(two_seconds), 0)).astype("float32")][-KEEP:]
            _use()
            _store()
        log("voice: learned from this call (%.2f), %d so far" % (like, len(_calls["later"])))
        return like
    return _safely(add)


def _use():
    parts = [_unit(np.sum(_calls[k], 0)) for k in ("calls", "later") if len(_calls[k])]
    _him[0] = _unit(np.sum(parts, 0))


def _store():
    np.savez(PROFILE + ".new.npz", calls=_calls["calls"], later=_calls["later"], of=_calls["of"], model=SHA256)
    os.replace(PROFILE + ".new.npz", PROFILE)


def _safely(compare):
    """A fault in here must never make Jarvis deaf: then everybody can call again."""
    if not active():
        return None
    try:
        return compare()
    except Exception as e:
        log("voice: not checked any more, everybody can wake me:", repr(e)[:200])
        _him[0] = None
        return None


def who():
    """For the server, so that Jarvis knows it: whose call wakes him now?"""
    return "him" if active() else "everybody" if known() else "everybody, his voice is not known here"


def only_him(on):
    """Only his voice, or everybody's (the menu of the window, or said to Jarvis). It is remembered."""
    if on and os.path.exists(OFF):
        os.remove(OFF)
    elif not on:
        with open(OFF, "w", encoding="utf-8") as f:
            f.write("Everybody can call Jarvis while this file is here.")
    log("voice: only the owner's voice wakes me" if active() else "voice: everybody can wake me")


_ONLY = re.compile(r"^(?:please\s+)?(?:only\s+(?:listen|respond|answer)\s+to\s+(?:me|my voice)|"
                   r"listen\s+(?:only\s+to\s+(?:me|my voice)|to\s+(?:me|my voice)\s+only)|"
                   r"(?:sadece|yaln[ıi]z(?:ca)?|bir tek)\s+ben(?:i|im\s+sesimi)\s+dinle)$", re.I)
_ALL = re.compile(r"^(?:please\s+)?(?:listen\s+to\s+every(?:one|body)(?:'s\s+voice)?|herkes(?:i|in\s+sesini)\s+dinle)$", re.I)


def command(text):
    """"only listen to me" / "sadece beni dinle" and "listen to everyone" / "herkesi dinle"; None = something else was said."""
    said = " ".join(text.strip(" .,!?").split())
    if _ONLY.match(said):
        if not known():
            return "I do not know your voice on this computer yet, sir."
        only_him(True)
        return "Only your voice wakes me now, sir."
    if _ALL.match(said):
        only_him(False)
        return "Anyone can call me now, sir."
    return None


# ---------------------------------------------------------------- learning his voice
def calls_in(file, ear):
    """Every call in the recording, as the app would have had it: the same filter, the same detector, the same two seconds."""
    with np.load(file) as d:
        mic, loop, at = d["mic"].astype("float32") / 32767, d["loop"].astype("float32") / 32767, d["at"]
    played, block, out = echo.Loopback(), echo.BLOCK, []
    played.ready, blocks = True, deque(range(len(at)))

    class Mic:
        def read(self, n):
            k = blocks.popleft()
            if at[k] > played.total:
                played.add(loop[played.total:at[k]])
            return mic[k * block:(k + 1) * block].reshape(-1, 1), False
    stream = echo.CleanStream(Mic(), played)
    while blocks:
        if ear.hears(stream.read(block)[0][:, 0]):
            out.append(np.concatenate(list(ear.last)))
            ear.again()
    return out


def learn(file, ear):
    """The profile: a direction for every call. One that is unlike the others was no call of his (a song, a cough)."""
    prints = np.array([_unit(np.sum(_views(c), 0)) for c in calls_in(file, ear)])
    if len(prints) >= ENOUGH:
        near = np.array([p @ _unit(np.sum(prints, 0) - p) for p in prints])
        prints = prints[near >= LIMIT]
    if len(prints) < ENOUGH:
        log("voice: only %d calls found in the recording, everybody can wake me" % len(prints))
        return None
    _calls.update(calls=prints.astype("float32"), later=[], of=os.path.getmtime(file))
    _store()
    return prints


def _profile(ear):
    """The stored profile, or a new one when there is none yet, or a newer recording or another model."""
    new = os.path.getmtime(RECORDING) if os.path.exists(RECORDING) else None
    try:
        with np.load(PROFILE) as d:
            if str(d["model"]) == SHA256 and new in (None, float(d["of"])):
                _calls.update(calls=list(d["calls"]), later=list(d["later"]) if "later" in d.files else [], of=float(d["of"]))
                return _calls["calls"]
    except (OSError, ValueError, KeyError):
        pass
    return learn(RECORDING, ear()) if new else None


def _fetch():
    import requests
    if os.path.exists(MODEL):
        return
    log("voice: fetching the speaker model (28 MB, once)")
    data = requests.get(URL, timeout=120).content
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("the speaker model is not the one it should be")
    with open(MODEL + ".part", "wb") as f:
        f.write(data)
    os.replace(MODEL + ".part", MODEL)


def start(ear):
    """In the background after the start: until it is ready, everybody can call. ear(): a "hey jarvis" detector of its own."""
    t0 = time.time()
    try:
        if not os.path.exists(RECORDING) and not os.path.exists(PROFILE):
            return log("voice: no recording of the owner (record_room.py), everybody can wake me")
        _fetch()
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = 1
        _model[0] = ort.InferenceSession(MODEL, o, providers=["CPUExecutionProvider"])
        calls = _profile(ear)
        if calls is not None:
            _use()
            who_now = "only the owner's voice wakes me" if active() else "switched off by hand, everybody can wake me"
            log("voice: %s (%d calls known, %d of them new, ready after %.1fs)" % (
                who_now, len(calls) + len(_calls["later"]), len(_calls["later"]), time.time() - t0))
    except Exception as e:
        log("voice: not checked, everybody can wake me:", repr(e)[:200])


def start_later(ear):
    threading.Thread(target=start, args=(ear,), daemon=True, name="voice").start()
