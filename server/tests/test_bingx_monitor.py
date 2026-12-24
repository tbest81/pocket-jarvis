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


_REAL = bingx._snapshot, bingx._income, bingx._balance


def setup_function():
    bingx.storage.save(bingx.STATE, {})


def teardown_function():
    bingx._snapshot, bingx._income, bingx._balance = _REAL       # never leak the fakes into other test files


def test_one_empty_glitch_is_ignored():
    assert run([dict(POS), dict(POS), {}, dict(POS), dict(POS)]) == []


def test_two_empty_glitches_are_ignored():
    assert run([dict(POS), {}, {}, dict(POS)]) == []


def test_real_close_is_reported_once_after_three_misses():
    sent = run([dict(POS), {}, {}, {}, {}, {}])
    assert len(sent) == 1 and "BTC-USDT" in sent[0] and "closed" in sent[0]


def test_a_new_position_is_announced_once():
    sent = run([{}, dict(POS), dict(POS), dict(POS)])
    assert len(sent) == 1 and sent[0].startswith(bingx.config.URGENT)
    assert "BTC-USDT long opened" in sent[0] and "entry 45000.00" in sent[0] and "stop loss 44000.00" in sent[0]


def test_a_position_open_when_jarvis_starts_is_not_announced():
    assert run([dict(POS), dict(POS)]) == []


def test_a_missing_stop_loss_is_shouted():
    pos = {"ETH-USDT|SHORT": dict(POS["BTC-USDT|LONG"], symbol="ETH-USDT", side="SHORT", sl=0.0, lev=20.0)}
    sent = run([{}, pos])
    assert "NO STOP LOSS" in sent[0] and "at 20x" in sent[0]


def test_an_open_message_that_fails_is_sent_next_time():
    sent, calls = [], []
    snaps = iter([{}, dict(POS), dict(POS)])
    bingx._snapshot = lambda: next(snaps)

    def flaky(text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("whatsapp down")
        sent.append(text)
    for _ in range(3):
        bingx._cycle(flaky)
    assert len(sent) == 1 and "opened" in sent[0]
