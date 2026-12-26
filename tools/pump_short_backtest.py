#!/usr/bin/env python3
"""Pump-short backtest on BingX perpetuals (research only, places no orders, needs no API key).

Rule tested: a coin whose daily candle closes PUMP% or more above the previous close, on a volume at least VOLX times
its 20-day average, is shorted at that close. Stop STOP% above entry, take profit TP% below, closed after HOLD days
at the latest. One position per coin at a time.

Every trade is measured in R: 1R is the amount risked if the stop is hit. Position size = risk / stop distance, which
is what a cross-margin trader with a large account effectively does, whatever leverage the exchange screen shows.
Taker fees (both sides) and the funding actually paid or received while the short was open are included.

Known limits, printed with the results too:
- daily candles: if one day touches both stop and take profit, the stop is assumed first (pessimistic);
- coins already delisted from BingX are missing, and failed pumps of dead coins are exactly the ones that are gone;
- a stop can fill worse than its price in a fast squeeze; the open of a gap day is used when it opens past the stop.

Usage (on the server):  python3 tools/pump_short_backtest.py            first run downloads ~10 min of data
                        python3 tools/pump_short_backtest.py --refresh  download again
"""
import argparse
import bisect
import itertools
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://open-api.bingx.com"
CACHE = os.path.expanduser("~/bt_cache")
FEE = 0.0005               # taker fee per side
LOOK = 20                  # days for the average volume
DAY = 86400000

# tp 0.50/0.70 with a 30-day hold is the "hold it until the coin dies" style
GRID = {"pump": [0.20, 0.30, 0.50], "volx": [3, 5, 10], "stop": [0.15, 0.30], "tp": [0.10, 0.15, 0.25, 0.50, 0.70],
        "hold": [10, 30]}
RISKS = [0.01, 0.05, 0.10]
SHOW = 25                  # rows printed, best average R first


# ------------------------------------------------------------------ data
class Refused(RuntimeError):
    """BingX answered with an error that will not change on a retry (e.g. a market paused for trading)."""


PACE = 0.25                # seconds between requests: 4 a second, far below the public limit
BAN_WAIT = 16 * 60         # code 109415 = more than 10 refused requests in 15 minutes; every retry during it counts
                           # as another refusal and keeps the block alive, so wait the whole window out once
_last = [0.0]


def _get(path, **params):
    """BingX data at a steady pace. A block (109415) is waited out in one go, "too many requests" slows the
    pace; any other refusal is final and not retried."""
    global PACE
    url = API + path + "?" + urllib.parse.urlencode(params)
    for attempt in range(8):
        time.sleep(max(0.0, PACE - (time.time() - _last[0])))
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pump-short-backtest"})
            with urllib.request.urlopen(req, timeout=20) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:              # 4xx/5xx still carry BingX's JSON
            try:
                d = json.loads(e.read().decode("utf-8", "replace"))
            except Exception:
                d = {"code": e.code, "msg": "HTTP %d" % e.code}
        except Exception:
            if attempt == 7:
                raise
            time.sleep(2 * (attempt + 1))
            continue
        if d.get("code") in (0, "0", None):
            return d.get("data") or []
        msg = str(d.get("msg", ""))
        if "109415" in msg or str(d.get("code")) == "109415":
            print("  BingX blocked this server for 15 minutes (too many refused requests): waiting %d min, "
                  "then it continues by itself..." % (BAN_WAIT // 60), flush=True)
            time.sleep(BAN_WAIT)
            continue
        if "too many" in msg.lower() or str(d.get("code")) == "429":
            PACE = min(PACE * 2, 4.0)
            print("  BingX asks to slow down: now one request every %.1f s" % PACE, flush=True)
            time.sleep(10)
            continue
        raise Refused("%s: %s" % (path, msg))
    raise RuntimeError("BingX kept refusing: " + path)


def _cached(name, fetch, refresh):
    path = os.path.join(CACHE, name + ".json")
    if not refresh and os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    data = fetch()
    os.makedirs(CACHE, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f)
    return data


def symbols(refresh):
    data = _cached("contracts", lambda: _get("/openApi/swap/v2/quote/contracts"), refresh)
    # crypto only: "NC..." are BingX's synthetic stock, forex and commodity markets, and status 1 means tradable
    return sorted({c["symbol"] for c in data if str(c.get("symbol", "")).endswith("-USDT")
                   and not str(c["symbol"]).startswith("NC") and str(c.get("status", "1")) == "1"})


def candles(sym, refresh):
    """[(time_ms, open, high, low, close, volume)] oldest first, today's unfinished candle dropped."""
    raw = _cached("k_" + sym, lambda: _get("/openApi/swap/v3/quote/klines", symbol=sym, interval="1d", limit=1000),
                  refresh)
    rows = sorted((int(c["time"]), float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]),
                   float(c["volume"])) for c in raw)
    today = int(time.time() * 1000) // DAY * DAY
    return [r for r in rows if r[0] < today]


def funding(sym, since_ms, refresh):
    """[(time_ms, rate)] oldest first, back to since_ms. A positive rate is paid by longs to shorts.
    Asked in windows of 30 days (at most 720 payments, under the limit of 1000), the way server/trader_history.py
    does: one window over years came back empty for 12 of 15 coins. An empty window is skipped, not taken as the end;
    a coin without any payment is an error, so an empty answer is never cached."""
    def fetch():
        out, t, now = [], since_ms, int(time.time() * 1000)
        while t < now:
            page = _get("/openApi/swap/v2/quote/fundingRate", symbol=sym, startTime=t, endTime=min(now, t + 30 * DAY),
                        limit=1000)
            out += [(int(p["fundingTime"]), float(p["fundingRate"])) for p in page]
            t += 30 * DAY
        if not out:
            raise RuntimeError("BingX sent no funding for " + sym)
        return out
    # "f3_": files of the earlier versions may hold empty or cut lists, so they are not reused
    return sorted(set(map(tuple, _cached("f3_" + sym, fetch, refresh))))


# ------------------------------------------------------------------ strategy
_FEATURES = {}


def features(rows):
    """[(index, daily change, volume / 20-day average)] for every day, computed once per coin."""
    key = id(rows)
    if key not in _FEATURES:
        out, window = [], sum(r[5] for r in rows[:LOOK])
        for i in range(LOOK, len(rows)):
            prev_close, avg = rows[i - 1][4], window / LOOK
            if prev_close > 0 and avg > 0:
                out.append((i, rows[i][4] / prev_close - 1, rows[i][5] / avg))
            window += rows[i][5] - rows[i - LOOK][5]
        _FEATURES[key] = (rows, out)                       # rows kept so the id is never reused
    return _FEATURES[key][1]


def signals(rows, pump, volx):
    """Indexes of days that qualify as a pump."""
    return [i for i, change, vol_ratio in features(rows) if change >= pump and vol_ratio >= volx]


def trade(rows, i, stop, tp, hold):
    """(exit_index, exit_price, outcome) for a short entered at the close of day i, or None if still open."""
    entry = rows[i][4]
    stop_px, tp_px = entry * (1 + stop), entry * (1 - tp)
    last = min(i + hold, len(rows) - 1)
    if last <= i:
        return None
    for j in range(i + 1, last + 1):
        _, o, h, low, c, _ = rows[j]
        if o >= stop_px:
            return j, o, "stop"                            # opened above the stop: filled at the open, worse
        if o <= tp_px:
            return j, o, "tp"
        if h >= stop_px:
            return j, stop_px, "stop"                      # both touched the same day: stop assumed first
        if low <= tp_px:
            return j, tp_px, "tp"
    if last < i + hold:
        return None                                        # not finished yet
    return last, rows[last][4], "time"


_PREFIX = {}


def funding_paid(fund, start_ms, end_ms):
    """Sum of funding rates a short receives between entry and exit (negative = the short paid)."""
    key = id(fund)
    if key not in _PREFIX:
        times, sums, total = [], [0.0], 0.0
        for t, r in fund:
            times.append(t)
            total += r
            sums.append(total)
        _PREFIX[key] = (fund, times, sums)
    _, times, sums = _PREFIX[key]
    return sums[bisect.bisect_right(times, end_ms)] - sums[bisect.bisect_right(times, start_ms)]


def run(data, fund, pump, volx, stop, tp, hold):
    trades = []
    for sym, rows in data.items():
        busy_until = -1
        for i in signals(rows, pump, volx):
            if i <= busy_until:
                continue
            res = trade(rows, i, stop, tp, hold)
            if res is None:
                continue
            j, exit_px, outcome = res
            entry = rows[i][4]
            start_ms, end_ms = rows[i][0] + DAY, rows[j][0] + DAY
            move = (entry - exit_px) / entry - 2 * FEE + funding_paid(fund.get(sym, []), start_ms, end_ms)
            trades.append({"sym": sym, "entry_ms": start_ms, "exit_ms": end_ms, "outcome": outcome,
                           "r": move / stop, "move": move})
            busy_until = j
    trades.sort(key=lambda t: t["exit_ms"])
    return trades


def stats(trades, risk=0.01):
    if not trades:
        return None
    rs = [t["r"] for t in trades]
    cum = peak = dd = 0.0
    streak = worst_streak = 0
    eq = 1.0
    for r in rs:
        cum += r
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
        streak = streak + 1 if r < 0 else 0
        worst_streak = max(worst_streak, streak)
        eq *= 1 + risk * r
    events = sorted([(t["entry_ms"], 1) for t in trades] + [(t["exit_ms"], -1) for t in trades])
    open_now = max_open = 0
    for _, step in events:
        open_now += step
        max_open = max(max_open, open_now)
    return {"n": len(rs), "win": sum(r > 0 for r in rs) / len(rs), "avg_r": statistics.fmean(rs),
            "total_r": sum(rs), "max_dd_r": dd, "worst_streak": worst_streak, "max_open": max_open,
            "equity_1pct": eq}


def growth(trades, risk, start=100.0):
    """(final, lowest) balance when every trade risks this share of the current balance."""
    eq = low = start
    for t in trades:
        eq = max(eq * (1 + risk * t["r"]), 0.0)          # a gap far past the stop can cost more than 1 R
        low = min(low, eq)
    return eq, low


def by_year(trades):
    out = {}
    for t in trades:
        y = datetime.fromtimestamp(t["exit_ms"] / 1000, timezone.utc).year
        out.setdefault(y, []).append(t["r"])
    return {y: (len(v), sum(v)) for y, v in sorted(out.items())}


# ------------------------------------------------------------------ report
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--refresh", action="store_true", help="download the data again")
    ap.add_argument("--limit", type=int, default=0, help="only the first N coins (quick try)")
    args = ap.parse_args()

    syms = symbols(args.refresh)
    if args.limit:
        syms = syms[:args.limit]
    print("Downloading daily candles for %d BingX USDT perpetuals (cached in %s)..." % (len(syms), CACHE))
    data = {}
    for n, s in enumerate(syms, 1):
        try:
            rows = candles(s, args.refresh)
        except Exception as e:
            print("  skipped %s: %s" % (s, str(e)[:80]))
            continue
        if len(rows) > LOOK + 2:
            data[s] = rows
        if n % 50 == 0:
            print("  %d/%d" % (n, len(syms)))

    loosest = min(GRID["pump"]), min(GRID["volx"])
    need = sorted({s for s, rows in data.items() if any(True for _ in signals(rows, *loosest))})
    print("Funding history for the %d coins that ever pumped..." % len(need))
    fund = {}
    for s in need:
        try:
            fund[s] = funding(s, data[s][0][0], args.refresh)
        except Exception as e:
            print("  no funding for %s (%s): counted as zero" % (s, str(e)[:60]))

    first = min(rows[0][0] for rows in data.values())
    print("\nData: %d coins, %s to %s.\n" % (len(data), datetime.fromtimestamp(first / 1000, timezone.utc).date(),
                                            datetime.now(timezone.utc).date()))
    results = []
    keys = list(GRID)
    for combo in itertools.product(*(GRID[k] for k in keys)):
        p = dict(zip(keys, combo))
        trades = run(data, fund, **p)
        st = stats(trades)
        if st and st["n"] >= 30:
            results.append((p, st, trades))
    results.sort(key=lambda x: -x[1]["avg_r"])
    header = "%5s %5s %5s %5s %4s | %6s %5s %7s %8s %7s %6s %5s" % (
        "pump", "volx", "stop", "tp", "days", "trades", "win%", "avg R", "total R", "max DD", "streak", "open")
    print("%d settings with 30+ trades, best %d by average R:\n" % (len(results), SHOW))
    print(header)
    print("-" * len(header))
    for p, st, _ in results[:SHOW]:
        print("%4.0f%% %4dx %4.0f%% %4.0f%% %4d | %6d %4.0f%% %+7.2f %+8.1f %7.1f %6d %5d" % (
            p["pump"] * 100, p["volx"], p["stop"] * 100, p["tp"] * 100, p["hold"], st["n"], st["win"] * 100,
            st["avg_r"], st["total_r"], st["max_dd_r"], st["worst_streak"], st["max_open"]))
    print("... worst average R of all settings: %+.2f" % results[-1][1]["avg_r"] if results else "no results")

    if results:
        p, st, trades = results[0]
        print("\nBest: pump %.0f%%, volume %dx, stop %.0f%%, tp %.0f%%, %d days" % (
            p["pump"] * 100, p["volx"], p["stop"] * 100, p["tp"] * 100, p["hold"]))
        for risk in RISKS:
            final, low = growth(trades, risk)
            print("  100 $ risking %2.0f%% per trade: ends at %10.2f $, lowest point %7.2f $" % (risk * 100, final, low))
        for y, (n, total) in by_year(trades).items():
            print("  %d: %3d trades, %+.1f R" % (y, n, total))
        print("  last 10 trades:")
        for t in trades[-10:]:
            print("    %s %-14s %-5s %+.2f R" % (datetime.fromtimestamp(t["entry_ms"] / 1000, timezone.utc).date(),
                                               t["sym"], t["outcome"], t["r"]))
    print("""
How to read it: avg R above about +0.15 over 100+ trades is interesting; near 0 means fees and funding eat it.
"max DD" is the worst fall from a peak, in R (at 1% risk per trade, 20 R = -20%). "open" is the most shorts open at
once: in an altcoin mania they all go wrong together; at 10% risk each, 5 open shorts put half the balance at risk.
Limits: daily candles (stop assumed first on a day that touched both), delisted coins missing, real stop fills can
be worse. The best row of many is partly luck: a setting is only trusted if its neighbours are good too.""")


if __name__ == "__main__":
    main()
