"""The hourly pump-short simulation on hand-made candles: no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pump_short_intraday as ib  # noqa: E402

H = ib.HOUR
DAY0 = 10 * ib.DAY
P = {"pump": 0.30, "volx": 3, "entry": "now", "stop": "high5", "tp": 0.25, "hold": 24, "btc": False, "fund": False}


def window(day0_path, after=(), vol=100.0, pump_vol=2000.0):
    """24 flat hours at 1.0 before the day, then the day's closes, then later closes."""
    rows, t = [], DAY0 - ib.DAY
    for _ in range(24):
        rows.append((t, 1.0, 1.01, 0.99, 1.0, vol))
        t += H
    prev = 1.0
    for c in list(day0_path) + list(after):
        rows.append((t, prev, max(prev, c) * 1.001, min(prev, c) * 0.999, c, pump_vol if c > 1.2 else vol))
        prev, t = c, t + H
    return rows


def test_short_at_once_and_take_profit():
    h = window([1.1, 1.4, 1.35], after=[1.2, 1.0] + [1.0] * 30)
    t = ib.simulate(h, DAY0, 1000.0, P)
    assert t["outcome"] == "tp"                          # entered 1.4, tp at 1.05, reached when it fell to 1.0
    stop_dist = (1.4 * 1.001 * 1.05) / 1.4 - 1
    assert abs(t["r"] - (0.25 - 2 * ib.FEE) / stop_dist) < 1e-9


def test_no_pump_no_trade_and_volume_matters():
    assert ib.simulate(window([1.1, 1.2, 1.25] + [1.2] * 40), DAY0, 1000.0, P) is None
    h = window([1.1, 1.4, 1.35], after=[1.0] * 30)
    assert ib.simulate(h, DAY0, 100000.0, P) is None    # move without the volume


def test_stop_above_the_high():
    h = window([1.1, 1.4], after=[1.45, 1.6] + [1.6] * 30)
    t = ib.simulate(h, DAY0, 1000.0, P)
    assert t["outcome"] == "stop" and t["r"] < -1


def test_fade_entry_waits_for_the_turn():
    p = dict(P, entry="fade10")
    h = window([1.1, 1.4, 1.5], after=[1.45, 1.3, 1.1, 1.0] + [1.0] * 40)
    t = ib.simulate(h, DAY0, 1000.0, p)
    assert t and t["outcome"] == "tp"
    never = window([1.1, 1.4, 1.5], after=[1.48] * 40)
    assert ib.simulate(never, DAY0, 1000.0, p) is None   # never turned: no trade


def test_filters():
    h = window([1.1, 1.4, 1.35], after=[1.0] * 30)
    assert ib.simulate(h, DAY0, 1000.0, dict(P, btc=True), btc_hot=True) is None
    entry_ms = h[25][0] + H
    paying = [(entry_ms - 1000, 0.0005)]
    assert ib.simulate(h, DAY0, 1000.0, dict(P, fund=True), fund=paying)
    assert ib.simulate(h, DAY0, 1000.0, dict(P, fund=True), fund=[(entry_ms - 1000, -0.0005)]) is None


def test_unfinished_trades_are_not_counted():
    h = window([1.1, 1.4, 1.35], after=[1.38] * 5)
    assert ib.simulate(h, DAY0, 1000.0, P) is None
