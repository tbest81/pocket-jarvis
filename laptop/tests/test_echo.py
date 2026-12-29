"""echo.py: the laptop's own music is taken out of the microphone sound. A computed room; the loudspeaker plays shaped noise."""
import os
import sys
import types

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, load  # noqa: E402

SR, BLOCK = 16000, 800


@pytest.fixture
def m():
    app = load(os.path.join(APP, "jarvis_app.py"), "app_echo")
    e = app.audio_mod.echo
    e.lines = []
    e.log = lambda *x: e.lines.append(" ".join(map(str, x)))
    e.app = app
    return e


def music(seconds, seed=0):
    r = np.random.default_rng(seed)
    x = np.convolve(r.standard_normal(int(seconds * SR)), np.ones(4) / 4, "same")
    beat = 0.3 + 0.7 * (np.sin(np.arange(len(x)) / SR * 2 * np.pi * 2.3) > 0)
    return (x * beat / np.abs(x).max()).astype("float32")


def voice(seconds):
    t = np.arange(int(seconds * SR)) / SR
    return (0.05 * np.sin(2 * np.pi * 180 * t) * np.sin(2 * np.pi * 3 * t) ** 2).astype("float32")


def room(x, delay=0.06, loud=0.3):
    h = np.zeros(3000)
    h[int(delay * SR)] = loud
    r = np.random.default_rng(5)
    n = 3000 - int(delay * SR) - 1
    h[int(delay * SR) + 1:] = loud * 0.1 * r.standard_normal(n) * np.exp(-np.arange(n) / 500)
    return np.convolve(x, h)[:len(x)].astype("float32")


class Mic:
    """Gives the microphone sound; the loopback gets the same moment, late ms behind, as on a real laptop."""
    def __init__(self, sound, loop, ref, late=20):
        self.sound, self.loop, self.ref, self.late, self.i, self.given = sound, loop, ref, late * 16, 0, 0
        self.read_available = 0

    def read(self, n):
        out = self.sound[self.i:self.i + n]
        self.i += n
        have = max(0, self.i - self.late)
        if self.loop is not None and have > self.given:
            self.loop.add(self.ref[self.given:have])
            self.given = have
        return out.reshape(-1, 1), False


def through(m, sound, ref, **kw):
    loop = m.Loopback()
    loop.ready = True
    s = m.CleanStream(Mic(sound, loop, ref, **kw), loop)
    return np.concatenate([s.read(BLOCK)[0][:, 0] for _ in range(len(sound) // BLOCK)]), s


def db(a, b):
    return 10 * np.log10(np.mean(a ** 2) / np.mean(b ** 2))


def test_the_music_goes_and_the_voice_stays(m):
    ref = music(8)
    echo, says = room(ref), np.zeros(8 * SR, dtype="float32")
    says[6 * SR:7 * SR] = voice(1)
    out, _ = through(m, echo + says, ref)
    late = m.LATE * BLOCK
    assert db(echo[4 * SR:6 * SR], out[4 * SR + late:6 * SR]) > 15
    got, want = out[6 * SR + late:7 * SR + late], says[6 * SR:7 * SR]
    assert np.corrcoef(got, want)[0, 1] > 0.8 and db(want, echo[6 * SR:7 * SR]) < -5       # he was much quieter than the music


def test_a_louder_volume_is_learned_again(m):
    ref = music(12)
    echo = room(ref)
    echo[:6 * SR] *= 0.3
    out, _ = through(m, echo, ref)
    assert db(echo[9 * SR:], out[9 * SR:]) > 12


def test_with_headphones_nothing_is_lost(m):
    ref, says = music(6), np.tile(voice(1), 6)
    out, _ = through(m, says + np.random.default_rng(1).standard_normal(6 * SR).astype("float32") * 0.0005, ref)
    late = m.LATE * BLOCK
    assert abs(db(out[2 * SR + late:6 * SR], says[2 * SR:6 * SR - late])) < 1


def test_without_music_the_sound_is_untouched(m):
    says = np.tile(voice(1), 3)
    out, s = through(m, says, np.zeros(3 * SR, dtype="float32"))
    late = m.LATE * BLOCK
    assert not out[:late].any() and np.array_equal(out[late + 9 * BLOCK:], says[9 * BLOCK:-late])


def test_until_the_loopback_is_there_the_microphone_is_used_as_it_is(m):
    says = voice(1)
    loop = m.Loopback()
    s = m.CleanStream(Mic(says, None, None), loop)
    assert np.array_equal(np.concatenate([s.read(BLOCK)[0][:, 0] for _ in range(20)]), says)
    assert s.read_available == 0                                                             # everything else is the real stream


def test_after_a_gap_the_two_are_laid_side_by_side_again(m):
    ref = music(10)
    echo = room(ref)
    loop = m.Loopback()
    loop.ready = True
    s = m.CleanStream(Mic(echo, loop, ref), loop)
    for _ in range(60):
        s.read(BLOCK)
    s.read(SR + 123)                                                                         # flush() after he has spoken
    assert s.at is None and not s.waiting
    out = np.concatenate([s.read(BLOCK)[0][:, 0] for _ in range(100)])
    assert db(echo[7 * SR:9 * SR], out[-2 * SR:]) > 12


def test_clocks_that_ran_apart_are_noticed(m):
    ref = music(8)
    loop = m.Loopback()
    loop.ready = True
    s = m.CleanStream(Mic(room(ref), loop, ref), loop)
    for _ in range(40):
        s.read(BLOCK)
    loop.total += 4000
    for _ in range(12):
        s.read(BLOCK)
    assert abs(s.at - (loop.total - s.mic.late % BLOCK - m.LATE * BLOCK)) <= 2 * BLOCK and s.off == 0


def test_a_filter_gone_wrong_gives_the_raw_sound_and_starts_anew(m):
    c = m.Canceller()
    ref, mic = music(2), voice(2)
    c.W[:] = 50
    outs = [c.clean(mic[i:i + BLOCK], ref[i:i + BLOCK]) for i in range(0, 12 * BLOCK, BLOCK)]
    assert max(np.abs(o).max() for o in outs) <= np.abs(mic).max() * 1.6 and np.abs(c.W).max() < 5


def test_the_ring(m):
    loop = m.Loopback()
    loop.add(np.arange(5, dtype="float32"))
    assert list(loop.take(-2, 4)) == [0, 0, 0, 1] and list(loop.take(3, 4)) == [3, 4, 0, 0]
    big = np.arange(len(loop.ring) + 10, dtype="float32")
    loop.add(big)
    assert loop.total == 5 + len(loop.ring) and loop.take(loop.total - 1, 1)[0] == big[-1] and loop.take(0, 1)[0] == 0


def test_the_log_says_how_much_it_helps(m, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(m, "time", types.SimpleNamespace(time=lambda: clock[0], sleep=lambda s: None))
    ref = music(30)
    loop = m.Loopback()
    loop.ready = True
    s = m.CleanStream(Mic(room(ref), loop, ref), loop)
    for _ in range(30 * SR // BLOCK):
        clock[0] += 0.11
        s.read(BLOCK)
    assert len(m.lines) == 1 and "dB quieter" in m.lines[0]


# ---------------------------------------------------------------- the loopback thread
class Card:
    """The package soundcard; each speaker plays its own number."""
    def __init__(self, speakers, fail=None):
        self.speakers, self.fail, self.opened, self.reads = speakers, fail, [], 0

    def default_speaker(self):
        return types.SimpleNamespace(id=self.speakers[min(self.reads // 3, len(self.speakers) - 1)])

    def get_microphone(self, name, include_loopback):
        assert include_loopback
        self.opened.append(name)
        card = self

        class Rec:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def record(self, numframes):
                card.reads += 1
                if card.fail or card.reads > 8:
                    raise RuntimeError("device lost")
                return np.full((160, 1), card.reads, dtype="float32")
        return types.SimpleNamespace(recorder=lambda samplerate, channels, blocksize: Rec())


def test_the_thread_follows_the_loudspeaker_and_gives_up_in_the_end(m, monkeypatch):
    clock = [0.0]

    def now():
        clock[0] += 3
        return clock[0]
    monkeypatch.setattr(m, "time", types.SimpleNamespace(time=now, sleep=lambda s: None))
    card = Card(["laptop", "headphones"])
    monkeypatch.setitem(sys.modules, "soundcard", card)
    loop = m.Loopback()
    loop.run()
    assert card.opened == ["laptop"] + ["headphones"] * 5 and loop.total == 8 * 160 and loop.ready is False
    assert len([x for x in m.lines if "loopback failed" in x]) == 5


def test_without_the_package_it_says_so_once(m, monkeypatch):
    monkeypatch.setitem(sys.modules, "soundcard", None)
    loop = m.Loopback()
    loop.run()
    assert m.lines == ["echo: package soundcard is missing, loud music is not taken out of the microphone"] and not loop.ready


def test_the_microphone_is_opened_through_it(m, monkeypatch):
    started = []
    monkeypatch.setattr(m.Loopback, "start", lambda self: started.append(1))
    stream = types.SimpleNamespace(start=lambda: started.append(2))
    monkeypatch.setattr(m.app.audio_mod.sd, "InputStream", lambda **k: stream, raising=False)
    m._loop = None
    m.app.audio_mod.open_stream()
    first = m.app.audio_mod.stream
    m.app.audio_mod.open_stream()
    assert isinstance(first, m.CleanStream) and m.app.audio_mod.stream.loop is first.loop and started == [1, 2, 2]
