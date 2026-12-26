"""The pump-short backtest (tools/pump_short_backtest.py) on hand-made candles: no network."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pump_short_backtest as bt  # noqa: E402

D = bt.DAY


def flat(n, price=1.0, vol=100.0):
    return [(k * D, price, price * 1.01, price * 0.99, price, vol) for k in range(n)]


def with_pump(after):
    rows = flat(bt.LOOK + 1)
    rows.append((len(rows) * D, 1.0, 1.6, 1.0, 1.5, 1000.0))          # +50 % on 10x volume
    for k, (o, h, low, c) in enumerate(after):
        rows.append(((len(rows)) * D, o, h, low, c, 300.0))
    return rows


def test_a_pump_is_found_only_with_both_price_and_volume():
    rows = with_pump([])
    assert list(bt.signals(rows, 0.30, 5)) == [bt.LOOK + 1]
    assert list(bt.signals(rows, 0.60, 5)) == []                        # not a big enough move
    assert list(bt.signals(rows, 0.30, 20)) == []                       # not enough volume


def test_take_profit_stop_gap_and_same_day():
    i = bt.LOOK + 1
    tp_day = with_pump([(1.5, 1.52, 1.2, 1.25)])
    assert bt.trade(tp_day, i, 0.30, 0.15, 10) == (i + 1, 1.5 * 0.85, "tp")
    stop_day = with_pump([(1.5, 2.0, 1.45, 1.9)])
    assert bt.trade(stop_day, i, 0.30, 0.15, 10) == (i + 1, 1.5 * 1.3, "stop")
    gap = with_pump([(2.5, 2.6, 2.4, 2.5)])
    assert bt.trade(gap, i, 0.30, 0.15, 10) == (i + 1, 2.5, "stop")     # opened past the stop: worse fill
    both = with_pump([(1.5, 2.0, 1.0, 1.2)])
    assert bt.trade(both, i, 0.30, 0.15, 10)[2] == "stop"               # pessimistic when both are touched


def test_time_exit_and_unfinished_trades():
    i = bt.LOOK + 1
    calm = with_pump([(1.5, 1.55, 1.45, 1.5)] * 3)
    assert bt.trade(calm, i, 0.30, 0.15, 3) == (i + 3, 1.5, "time")
    assert bt.trade(calm, i, 0.30, 0.15, 10) is None                    # still open today: not counted


def test_r_includes_fees_and_funding():
    rows = with_pump([(1.5, 1.52, 1.2, 1.25)])
    entry_ms = rows[bt.LOOK + 1][0] + D
    t = bt.run({"X-USDT": rows}, {}, 0.30, 5, 0.30, 0.15, 10)[0]
    assert abs(t["r"] - (0.15 - 2 * bt.FEE) / 0.30) < 1e-9
    paid = {"X-USDT": [(entry_ms + 1000, -0.01)]}                        # shorts paid 1 % funding
    t2 = bt.run({"X-USDT": rows}, paid, 0.30, 5, 0.30, 0.15, 10)[0]
    assert abs(t2["r"] - (0.15 - 2 * bt.FEE - 0.01) / 0.30) < 1e-9


def test_stats():
    trades = [{"r": r, "entry_ms": k, "exit_ms": k + 1} for k, r in enumerate([1, -1, -1, 2])]
    st = bt.stats(trades)
    assert st["n"] == 4 and st["win"] == 0.5 and st["total_r"] == 1 and st["max_dd_r"] == 2 and st["worst_streak"] == 2


def test_growth_never_goes_below_zero():
    trades = [{"r": 2.0}, {"r": -1.0}, {"r": -15.0}]
    final, low = bt.growth(trades, 0.10)
    assert final == 0.0 and low == 0.0
    assert bt.growth([{"r": 1.0}], 0.05) == (105.0, 100.0)


def test_funding_sum_matches_a_plain_sum():
    fund = [(t, r) for t, r in zip(range(0, 100, 8), [0.001, -0.002, 0.0005] * 5)]
    for a, b in [(0, 50), (7, 8), (-5, 200), (40, 41)]:
        plain = sum(r for t, r in fund if a < t <= b)
        assert abs(bt.funding_paid(fund, a, b) - plain) < 1e-12


def test_signals_match_the_slow_definition():
    import random
    random.seed(3)
    rows, price = [], 1.0
    for k in range(200):
        move = random.choice([0.0, 0.02, -0.03, 0.4, 0.0, 0.01])
        c = price * (1 + move)
        vol = random.choice([100.0, 900.0]) if move > 0.3 else random.choice([100.0, 150.0])
        rows.append((k * D, price, max(price, c), min(price, c), c, vol))
        price = c
    slow = [i for i in range(bt.LOOK, len(rows))
            if rows[i][4] / rows[i - 1][4] - 1 >= 0.3
            and rows[i][5] >= 5 * sum(r[5] for r in rows[i - bt.LOOK:i]) / bt.LOOK]
    assert bt.signals(rows, 0.3, 5) == slow and slow


def test_a_block_is_waited_out_once_and_refusals_are_not_retried(monkeypatch):
    import io
    import json
    answers = [{"code": 109415, "msg": "over 10 error code:109415 requests within 900000"},
               {"code": 0, "data": [7]},
               {"code": 109400, "msg": "X-USDT is currently paused for trading"}]
    waits, calls = [], []

    class Body(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def fake_open(req, timeout=20):
        calls.append(req.full_url)
        return Body(json.dumps(answers.pop(0)).encode())
    monkeypatch.setattr(bt.urllib.request, "urlopen", fake_open)
    monkeypatch.setattr(bt.time, "sleep", waits.append)
    assert bt._get("/a") == [7]
    assert waits.count(bt.BAN_WAIT) == 1 and len(calls) == 2       # one long wait, not a retry every minute
    try:
        bt._get("/b")
        assert False, "a paused market must not be retried"
    except bt.Refused:
        assert len(calls) == 3


def test_funding_is_read_in_windows_and_empty_ones_are_skipped(monkeypatch):
    asked, now = [], 95 * D
    pay = [(t * D, 0.0001) for t in range(40, 95)]                      # listed late: the first windows are empty

    def fake(path, **p):
        asked.append(p)
        return [{"fundingTime": t, "fundingRate": str(r)} for t, r in pay if p["startTime"] <= t <= p["endTime"]]
    monkeypatch.setattr(bt, "_get", fake)
    monkeypatch.setattr(bt, "_cached", lambda name, fetch, refresh: fetch())
    monkeypatch.setattr(bt.time, "time", lambda: now / 1000)
    assert bt.funding("X-USDT", 0, False) == pay
    assert len(asked) == 4 and all(0 < p["endTime"] - p["startTime"] <= 30 * D for p in asked)


def test_no_funding_at_all_is_an_error_and_is_not_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(bt, "CACHE", str(tmp_path))
    monkeypatch.setattr(bt, "_get", lambda path, **p: [])
    monkeypatch.setattr(bt.time, "time", lambda: 10 * D / 1000)
    try:
        bt.funding("X-USDT", 0, False)
        raise AssertionError("an empty answer was accepted")
    except RuntimeError as e:
        assert "X-USDT" in str(e) and not list(tmp_path.iterdir())

