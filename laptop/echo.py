"""Takes what the laptop itself plays out of the microphone sound (29 Dec: with loud music he could not call "hey jarvis").

Windows lets a program hear what goes to the loudspeaker ("loopback"). From that and the microphone a filter learns, all the
time, how the room changes the music on its way to the microphone, and subtracts it; what is left is him. Tried with the real
wake-word model and 20 different calls in a computed room, the music four times as loud as the voice: 0 heard before, 18 with
this; eight times as loud: 14. (More or less gain changed nothing, and knowing his voice would not either: the call was
drowned, not mistaken.)

Needs the package soundcard. Without it, or when anything here fails, the microphone is used as before."""
import threading
import time
import warnings
from collections import deque

import numpy as np

from common import SR, log

BLOCK = 800
PARTS = 8                      # blocks the echo may take: 400 ms
LATE = 3                       # the microphone waits so many blocks (150 ms), so that the loopback is always there first
QUIET = 1e-4                   # loopback below this is silence


class Canceller:
    """A frequency-domain Kalman filter in PARTS blocks. It slows down by itself while he speaks over the music."""

    def __init__(self):
        bins = BLOCK + 1
        self.x = np.zeros(2 * BLOCK)
        self.X, self.W = np.zeros((PARTS, bins), complex), np.zeros((PARTS, bins), complex)
        self.S, self.worse = np.full(bins, 1e-6), 0
        self.learn()

    def learn(self):
        """What is known may be wrong (start, another volume or place): learn fast again."""
        self.R = np.full((PARTS, BLOCK + 1), 10.0)

    def clean(self, mic, ref):
        self.x = np.concatenate([self.x[BLOCK:], ref])
        self.X = np.roll(self.X, 1, 0)
        self.X[0] = np.fft.rfft(self.x)
        out = mic - np.fft.irfft((self.X * self.W).sum(0))[BLOCK:]
        E = np.fft.rfft(np.concatenate([np.zeros(BLOCK), out]))
        power = np.abs(self.X) ** 2
        self.S = 0.8 * self.S + 0.2 * np.abs(E) ** 2
        gain = self.R / (0.5 * (power * self.R).sum(0) + self.S + 1e-9)
        step = np.fft.irfft(gain * np.conj(self.X) * E, axis=1)
        step[:, BLOCK:] = 0
        self.W = 0.9995 * (self.W + np.fft.rfft(step, axis=1))
        self.R = 0.999 * np.maximum(1 - 0.5 * gain * power, 0) * self.R + 0.005 * np.abs(self.W) ** 2 + 1e-9
        if np.mean(out ** 2) > 1.5 * np.mean(mic ** 2) + 1e-9:         # it makes things worse: the raw sound, and learn anew
            self.worse += 1
            if self.worse >= 5:
                self.W[:], self.worse = 0, 0
                self.learn()
            return mic
        self.worse = 0
        return out.astype("float32")


class Loopback(threading.Thread):
    """Keeps the last seconds of what the loudspeaker plays; total counts every sample since the start."""

    def __init__(self):
        super().__init__(daemon=True, name="loopback")
        self.ring, self.total, self.ready = np.zeros(8 * SR, dtype="float32"), 0, False
        self.lock, self.sounded = threading.Lock(), 0.0                       # when something was last to be heard

    def add(self, chunk):
        if len(chunk) and float(np.max(np.abs(chunk))) > 10 * QUIET:
            self.sounded = time.time()
        chunk = chunk[-len(self.ring):]
        with self.lock:
            at = (self.total + np.arange(len(chunk))) % len(self.ring)
            self.ring[at] = chunk
            self.total += len(chunk)

    def take(self, start, n):
        """n samples from start; what has not come yet or is too old is silence."""
        out = np.zeros(n, dtype="float32")
        with self.lock:
            i = np.arange(start, start + n)
            ok = (i >= max(0, self.total - len(self.ring))) & (i < self.total)
            out[ok] = self.ring[i[ok] % len(self.ring)]
        return out

    def run(self):
        fails = 0
        while fails < 5:
            try:
                import soundcard as sc                        # in this thread: it prepares Windows' sound for it
                warnings.filterwarnings("ignore", message="data discontinuity")
                name = str(sc.default_speaker().id)
                with sc.get_microphone(name, include_loopback=True).recorder(samplerate=SR, channels=1, blocksize=BLOCK) as rec:
                    log("echo: listening to what the laptop plays")
                    self.ready, looked, opened = True, time.time(), time.time()
                    while True:
                        self.add(np.asarray(rec.record(numframes=None), dtype="float32").reshape(-1))
                        if time.time() - looked > 5:
                            looked = time.time()
                            fails = 0 if looked - opened > 60 else fails      # it works: older failures no longer count
                            if str(sc.default_speaker().id) != name:
                                break                         # headphones in or out: the other one now
            except ImportError:
                log("echo: package soundcard is missing, loud music is not taken out of the microphone")
                return
            except Exception as e:
                fails += 1
                log("echo: loopback failed:", repr(e)[:150])
                time.sleep(3 * fails)
            self.ready = False


class CleanStream:
    """The microphone stream as audio.py uses it (read, read_available, start, stop, close), without the music."""

    def __init__(self, mic, loop):
        self.mic, self.loop, self.filter = mic, loop, Canceller()
        self.waiting, self.at, self.off = deque(), None, 0
        self.silent, self.gains = 0, None                     # for the log: how much quieter each block with music became
        self.told = time.time()

    def __getattr__(self, name):                              # start, stop, close, read_available
        return getattr(self.mic, name)

    def read(self, n):
        data, over = self.mic.read(n)
        if not self.loop.ready or n != BLOCK or over:         # not ready, or a gap: the two no longer lie side by side
            self.waiting.clear()
            self.at = None
            return data, over
        want = self.loop.total - LATE * BLOCK - BLOCK
        if self.at is None:
            self.at = want + BLOCK * len(self.waiting)
        self.waiting.append(data[:, 0].copy())
        if len(self.waiting) <= LATE:
            return np.zeros_like(data), over
        self.off = self.off + 1 if abs(self.at - want) > 1.5 * BLOCK else 0
        if self.off > 10:                                     # the two clocks have run apart
            self.at, self.off = want, 0
            self.filter.learn()
        ref = self.loop.take(self.at, BLOCK)
        self.at += BLOCK
        return self._clean(self.waiting.popleft(), ref).reshape(-1, 1), over

    def _clean(self, mic, ref):
        playing = float(np.max(np.abs(ref))) > QUIET
        self.silent = 0 if playing else self.silent + 1
        if self.silent > PARTS:                               # nothing is played: nothing to take out
            return mic
        if playing and self.silent == 0 and self.gains is None:
            self.filter.learn()
            self.gains = []
        out = self.filter.clean(mic, ref)
        if self.gains is not None:
            self.gains.append(float((np.mean(mic ** 2) + 1e-12) / (np.mean(out ** 2) + 1e-12)))
        if time.time() - self.told > 60 and len(self.gains or []) > 200:
            # the middle block, not the sum: that was mostly his own voice, and said "0 dB" where the music was 8 dB quieter (30 Dec)
            log("echo: the laptop's own sound is %.0f dB quieter for me" % (10 * np.log10(np.median(self.gains))))
            self.told, self.gains = time.time(), []
        return out


_loop = None


def playing(within=30):
    """Has the laptop played something in the last half minute? None: nobody listens, so nobody can tell."""
    return time.time() - _loop.sounded < within if _loop is not None and _loop.ready else None


def wrap(mic):
    """The stream audio.py should read from."""
    global _loop
    if _loop is None:
        _loop = Loopback()
        _loop.start()
    return CleanStream(mic, _loop)
