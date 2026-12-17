"""A position must be missing from 3 snapshots in a row before 'closed' is reported."""
import os
import sys
import tempfile

os.environ["JARVIS_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.skills import bingx  # noqa: E402

POS = {"BTC-USDT|LONG": {"symbol": "BTC-USDT", "side": "LONG", "amt": 0.01, "entry": 45000.0, "mark": 46000.0,
                         "margin": 50.0, "upnl": 10.0, "liq": 30000.0, "tp": 47000.0, "sl": 44000.0}}


def run(snaps):
    sent = []
    it = iter(snaps)
    bingx._snapshot = lambda: next(it)
    bingx._income = lambda sym, start: None
    bingx._balance = lambda: {"equity": "60"}
    for _ in snaps:
        bingx._cycle(sent.append)
    return sent


def setup_function():
    bingx.storage.save(bingx.STATE, {})


def test_one_empty_glitch_is_ignored():
    assert run([dict(POS), dict(POS), {}, dict(POS), dict(POS)]) == []


def test_two_empty_glitches_are_ignored():
    assert run([dict(POS), {}, {}, dict(POS)]) == []


def test_real_close_is_reported_once_after_three_misses():
    sent = run([dict(POS), {}, {}, {}, {}, {}])
    assert len(sent) == 1 and "BTC-USDT" in sent[0] and "closed" in sent[0]
