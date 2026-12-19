#!/usr/bin/env python3
"""Pump-short backtest on HOURLY candles: catch the pump the hour it happens, short it, close within days.

The daily test (pump_short_backtest.py) only sees a pump when the day closes, by which time the dump has often
happened. Here, for every day a coin pumped, its hourly candles from the day before to four days after are
downloaded and the short is simulated hour by hour:

  detect   the first hour of the day whose close is PUMP or more above the close 24 hours earlier, with the volume
           of those 24 hours at least VOLX times the coin's average day (known before the day: no look-ahead)
  entry    now    = at the close of that hour
           fadeN  = only once the price has come N% down from its running high, within 24 hours (else no trade)
  stop     highN  = N% above the pump's high at entry;  fixed30 = 30% above entry
  exit     take profit TP below entry, or after HOLD hours at the close
  filters  btc  = skip when BTC rose more than 5% in the 7 days before;  fund = only when the last funding rate
           before entry was positive (longs crowded and paying)

Settings are chosen on 2024-2025 and judged on 2026, which they never saw. Fees and real funding are included,
a stop and a take profit touched in the same hour count as the stop. Needs the daily cache of the first script.

Usage (on the server):  python3 tools/pump_short_intraday.py      first run downloads the hourly windows
"""
import bisect
import itertools
import statistics
import sys
from datetime import datetime, timezone

import pump_short_backtest as base

HOUR = 3600000
DAY = base.DAY
FEE = base.FEE
SPLIT = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)   # train before, test after
MIN_TRADES = 30

GRID = {"pump": [0.20, 0.30, 0.50], "volx": [3, 5], "entry": ["now", "fade5", "fade10"],
        "stop": ["high5", "high15", "fixed30"], "tp": [0.15, 0.25, 0.40], "hold": [24, 72],
        "btc": [False, True], "fund": [False, True]}


# ------------------------------------------------------------------ data
def candidates(rows):
    """(day index, average daily volume) for days whose HIGH ran 20%+ above the previous close on 3x volume:
    a loose superset, the hourly rule decides. The day's own volume only picks what to download."""
    for i in range(base.LOOK, len(rows)):
        prev, avg = rows[i - 1][4], statistics.fmean(r[5] for r in rows[i - base.LOOK:i])
        if prev > 0 and avg > 0 and rows[i][2] / prev - 1 >= 0.20 and rows[i][5] >= 3 * avg:
            yield i, avg


def hourly(sym, day_ms, refresh=False):
    """Hourly candles from the day before to four days after, [(time, open, high, low, close, volume)]."""
    raw = base._cached("h_%s_%d" % (sym, day_ms),
                       lambda: base._get("/openApi/swap/v3/quote/klines", symbol=sym, interval="1h",
                                         startTime=day_ms - DAY, endTime=day_ms + 5 * DAY - 1, limit=144),
                       refresh)
    return sorted((int(c["time"]), float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]),
                   float(c["volume"])) for c in raw)


def btc_hot_days(btc_rows):
    """Day start (ms) -> True when BTC rose more than 5% over the 7 days before that day."""
    out = {}
    for i in range(8, len(btc_rows)):
        out[btc_rows[i][0]] = btc_rows[i - 1][4] / btc_rows[i - 8][4] - 1 > 0.05
    return out


_TIMES = {}


def last_funding(fund, t_ms):
    """The last funding rate paid at or before t_ms, or None."""
    if id(fund) not in _TIMES:
        _TIMES[id(fund)] = (fund, [t for t, _ in fund])     # fund kept so the id is never reused
    k = bisect.bisect_right(_TIMES[id(fund)][1], t_ms)
    return fund[k - 1][1] if k else None


# ------------------------------------------------------------------ one trade
def simulate(h, day_ms, avg_day_vol, p, fund=(), btc_hot=False):
    """A dict for the short this setting would take on this pump day, or None (no signal, filtered, unfinished)."""
    if p["btc"] and btc_hot:
        return None
    start = next((k for k, row in enumerate(h) if row[0] >= day_ms), None)
    if start is None or start < 24:
        return None
    vols = [0.0]
    for row in h:
        vols.append(vols[-1] + row[5])
    t0 = None
    for k in range(start, min(start + 24, len(h))):
        ref = h[k - 24][4]
        if ref > 0 and h[k][4] / ref - 1 >= p["pump"] and vols[k + 1] - vols[k - 23] >= p["volx"] * avg_day_vol:
            t0 = k
            break
    if t0 is None:
        return None
    high = max(row[2] for row in h[t0 - 23:t0 + 1])

    if p["entry"] == "now":
        e, entry, check_from = t0, h[t0][4], t0 + 1
    else:
        back = int(p["entry"][4:]) / 100
        e = None
        for k in range(t0 + 1, min(t0 + 25, len(h))):
            level = high * (1 - back)
            if h[k][1] <= level:
                e, entry = k, h[k][1]
            elif h[k][3] <= level:
                e, entry = k, level
            if e is not None:
                break
            high = max(high, h[k][2])
        if e is None:
            return None
        check_from = e                                      # the rest of the fill hour may still hit the stop
    entry_ms = h[e][0] + HOUR
    if p["fund"]:
        rate = last_funding(fund, entry_ms)
        if rate is None or rate <= 0:
            return None

    stop_px = entry * 1.30 if p["stop"] == "fixed30" else high * (1 + int(p["stop"][4:]) / 100)
    tp_px = entry * (1 - p["tp"])
    last = e + p["hold"]
    if last >= len(h):
        return None                                         # not enough hours yet: unfinished
    exit_px = outcome = None
    for k in range(check_from, last + 1):
        _, o, hi, lo, c, _ = h[k]
        same_hour = k == e and p["entry"] != "now"
        if not same_hour and o >= stop_px:
            exit_px, outcome = o, "stop"
        elif hi >= stop_px:
            exit_px, outcome = stop_px, "stop"
        elif not same_hour and o <= tp_px:
            exit_px, outcome = o, "tp"
        elif not same_hour and lo <= tp_px:
            exit_px, outcome = tp_px, "tp"
        if outcome:
            exit_ms = h[k][0] + HOUR
            break
    else:
        exit_px, outcome, exit_ms = h[last][4], "time", h[last][0] + HOUR
    risk = stop_px / entry - 1
    move = (entry - exit_px) / entry - 2 * FEE + base.funding_paid(fund, entry_ms, exit_ms)
    return {"entry_ms": entry_ms, "exit_ms": exit_ms, "outcome": outcome, "r": move / risk, "move": move}


# ------------------------------------------------------------------ report
def main():
    refresh = "--refresh" in sys.argv
    syms = base.symbols(False)
    data = {}
    for s in syms:
        try:
            rows = base.candles(s, False)
        except Exception:
            continue
        if len(rows) > base.LOOK + 2:
            data[s] = rows
    if "BTC-USDT" not in data:
        sys.exit("BTC-USDT daily candles missing: run pump_short_backtest.py first.")
    hot = btc_hot_days(data["BTC-USDT"])

    cands = [(s, rows[i][0], avg) for s, rows in data.items() for i, avg in candidates(rows)]
    print("%d pump days on %d coins: downloading their hourly candles (cached)..." % (
        len(cands), len({c[0] for c in cands})))
    windows, funds = [], {}
    for n, (s, day_ms, avg) in enumerate(cands, 1):
        try:
            h = hourly(s, day_ms, refresh)
        except Exception as e:
            print("  skipped %s %s: %s" % (s, datetime.fromtimestamp(day_ms / 1000, timezone.utc).date(), str(e)[:60]))
            continue
        if s not in funds:
            try:
                funds[s] = base.funding(s, data[s][0][0], False)
            except Exception:
                funds[s] = []
        windows.append((s, day_ms, avg, h))
        if n % 50 == 0:
            print("  %d/%d" % (n, len(cands)), flush=True)

    print("Simulating %d settings...\n" % len(list(itertools.product(*GRID.values()))))
    results = []
    for combo in itertools.product(*GRID.values()):
        p = dict(zip(GRID, combo))
        trades, busy = [], {}
        for s, day_ms, avg, h in windows:
            if day_ms < busy.get(s, 0):
                continue                                    # still in the previous short on this coin
            t = simulate(h, day_ms, avg, p, funds.get(s, ()), hot.get(day_ms, False))
            if t:
                t["sym"] = s
                trades.append(t)
                busy[s] = t["exit_ms"]
        trades.sort(key=lambda t: t["exit_ms"])
        train = [t for t in trades if t["entry_ms"] < SPLIT]
        test = [t for t in trades if t["entry_ms"] >= SPLIT]
        if len(train) >= MIN_TRADES:
            results.append((p, base.stats(trades), base.stats(train), base.stats(test), trades, test))
    if not results:
        sys.exit("No setting had %d trades before 2026." % MIN_TRADES)
    results.sort(key=lambda x: -x[2]["avg_r"])

    head = "%4s %4s %6s %7s %4s %3s %3s %4s | %5s %6s | %5s %6s %5s | %6s %6s %5s" % (
        "pump", "vol", "entry", "stop", "tp", "hrs", "btc", "fund", "train", "avg R",
        "2026", "avg R", "win%", "all", "max DD", "open")
    print("Chosen on 2024-2025 (train), then judged on 2026 (never seen). Best 20 by train average R:\n")
    print(head)
    print("-" * len(head))
    for p, st, tr, te, _, _ in results[:20]:
        print("%3.0f%% %3dx %6s %7s %3.0f%% %3d %3s %4s | %5d %+6.2f | %5d %+6.2f %4.0f%% | %6d %6.1f %5d" % (
            p["pump"] * 100, p["volx"], p["entry"], p["stop"], p["tp"] * 100, p["hold"], "on" if p["btc"] else "-",
            "on" if p["fund"] else "-", tr["n"], tr["avg_r"], te["n"] if te else 0, te["avg_r"] if te else 0,
            te["win"] * 100 if te else 0, st["n"], st["max_dd_r"], st["max_open"]))

    tested = [x for x in results[:20] if x[3] and x[3]["n"] >= 10]
    held = sum(x[3]["avg_r"] > 0 for x in tested)
    print("\nOf the best 20 on 2024-2025, %d of %d with 10+ trades in 2026 stayed positive in 2026." % (
        held, len(tested)))
    p, st, tr, te, trades, test = results[0]
    print("Best on train: %s" % ", ".join("%s=%s" % kv for kv in p.items()))
    for label, ts in (("all years", trades), ("2026 only", test)):
        for risk in base.RISKS:
            if ts:
                final, low = base.growth(ts, risk)
                print("  %-9s 100 $ at %2.0f%% risk: ends %9.2f $, lowest %7.2f $" % (label, risk * 100, final, low))
    print("  last 10 trades:")
    for t in trades[-10:]:
        print("    %s %-14s %-5s %+.2f R" % (datetime.fromtimestamp(t["entry_ms"] / 1000, timezone.utc)
                                           .strftime("%Y-%m-%d %H:00"), t["sym"], t["outcome"], t["r"]))
    print("""
How to read it: what counts is the 2026 column, data the settings never saw. A rule that was good on 2024-2025
and stays positive in 2026 is worth paper trading; one that collapses in 2026 was luck. "open" is the most
shorts open at once (they lose together in a mania). Growth lines assume trades one after another, so with
several open at once real swings are bigger.""")


if __name__ == "__main__":
    main()
