"""record_room.py: what it saves must be what came in, block by block, with the loopback beside it."""
import importlib
import json
import os
import sys
import types

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app_cleanup import APP, _fake_env  # noqa: E402


@pytest.fixture
def tool(monkeypatch, tmp_path):
    _fake_env()
    monkeypatch.syspath_prepend(APP)
    for m in ("record_room", "echo", "common"):
        sys.modules.pop(m, None)
    t = importlib.import_module("record_room")
    t.FILE, t.said, clock = str(tmp_path / "x.npz"), [], [0]

    class Mic:
        latency = 0.18

        def __init__(self, **k):
            assert k == {"samplerate": 16000, "channels": 1, "dtype": "float32", "blocksize": 800}

        start = stop = lambda self: None

        def read(self, n):                                       # every block of the microphone is its own number
            clock[0] += 1
            t.loop.add(np.full(n, t.level, dtype="float32"))
            t.step.acquire()
            return np.full((n, 1), (clock[0] % 100) / 1000, dtype="float32"), False
    monkeypatch.setattr(t.sd, "InputStream", Mic, raising=False)
    monkeypatch.setattr(t.sd, "query_devices", lambda kind: {"name": kind, "hostapi": 0}, raising=False)
    monkeypatch.setattr(t.sd, "query_hostapis", lambda i: {"name": "MME"}, raising=False)
    import threading
    t.step, t.level = threading.Semaphore(0), 0.2
    real = t.Everything

    def make():
        t.loop = real()
        t.loop.run = lambda: None
        return t.loop
    monkeypatch.setattr(t, "Everything", make)
    monkeypatch.setattr("builtins.input", lambda text="": t.said.append(text) or "")
    monkeypatch.setattr("builtins.print", lambda *a, **k: t.said.append(" ".join(map(str, a))))

    def sleep(seconds):                                          # so many blocks come in while he speaks
        import time
        want = clock[0] + int(seconds * 20)
        for _ in range(int(seconds * 20)):
            t.step.release()
        while clock[0] < want:
            time.sleep(.001)
    monkeypatch.setattr(t, "time", types.SimpleNamespace(sleep=sleep))
    return t


def test_the_recording_holds_both_sounds_and_where_each_part_is(tool):
    assert tool.main(quiet=2, music=3) is True
    d = np.load(tool.FILE)
    marks, info = json.loads(str(d["marks"])), json.loads(str(d["info"]))
    assert 38 <= marks["quiet"][1] - marks["quiet"][0] <= 42 and 58 <= marks["music"][1] - marks["music"][0] <= 62
    assert len(d["mic"]) == 800 * len(d["at"]) and marks["music"][1] <= len(d["at"]) and len(d["loop"]) >= d["at"][-1]
    assert abs(d["mic"][800] / 32767 - .002) < .001 and abs(d["loop"][0] / 32767 - .2) < .001
    assert info["mic"] == "input" and info["api"] == "MME" and info["latency"] == 0.18
    assert "sesini bundan öğrenecek" in tool.said[-1] and "KAPALI" in tool.said[0]


def test_a_microphone_that_cannot_be_read_is_told(tool, monkeypatch):
    monkeypatch.setattr(tool.sd.InputStream, "read", lambda self, n: 1 / 0)
    monkeypatch.setattr(tool.time, "sleep", lambda s: None)
    assert tool.main(quiet=1, music=1) is False and "Mikrofon okunamadı" in tool.said[-1] and not os.path.exists(tool.FILE)


def test_music_from_another_device_is_noticed(tool):
    tool.level = 0.0
    assert tool.main(quiet=1, music=1) is False and "Laptoptan müzik sesi gelmedi" in tool.said[-1]
