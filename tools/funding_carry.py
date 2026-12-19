#!/usr/bin/env python3
"""Funding carry backtest on BingX: buy the coin on spot, short the same amount on the perpetual.

Price moves cancel out (the spot gains what the short loses and the other way round); what is left is the funding
the longs pay the shorts, every 1-8 hours, while the rate is positive (and what the short pays when it is
negative). Who pays, and why: traders who want leveraged longs pay for it. Research only, places no orders.

Three ways of running it, each judged year by year:
  always    stay in the position the whole time
  switch    be in it only while the average of the last 3 funding payments is positive (decided on past data)
  rotate K  every week hold the K coins whose funding paid the most in the past 7 days, among the most traded

Returns are on the capital really needed: the spot coin plus the margin for the short at 3x (1 + 1/3 = 1.33 per
1 of exposure), with spot 0.1% and perpetual 0.05% fees on every entry and exit. Not included: the small gap
between spot and perpetual prices when entering and leaving, and whether BingX spot lists every one of the coins.

Usage (on the server, after pump_short_backtest.py has cached the daily candles):
    python3 tools/funding_carry.py
"""
import statistics
import sys
from datetime import datetime, timezone

import pump_short_backtest as base

DAY = base.DAY
FEE_ONE_WAY = 0.001 + 0.0005          # spot + perpetual, for one entry or one exit of the pair
CAPITAL = 1 + 1 / 3                   # spot bought + perpetual margin at 3x, per 1 of exposure
LOOK = 3                              # payments averaged by "switch"
WEEK = 7 * DAY
TOP = 15                              # most traded coins considered by "rotate"


# ------------------------------------------------------------------ strategies: day -> return on exposure
def day_of(t_ms):
    return t_ms // DAY * DAY


def always(fund):
    out = {}
    for t, r in fund:
        out[day_of(t)] = out.get(day_of(t), 0.0) + r
    if out:
        first = min(out)
        out[first] -= FEE_ONE_WAY                       # entered once (the exit is left out: still open)
    return out


def switch(fund, look=LOOK):
    """In the position only while the mean of the previous `look` payments was positive."""
    out, inside = {}, False
    for k, (t, r) in enumerate(fund):
        if k < look:
            continue
        want = statistics.fmean(x for _, x in fund[k - look:k]) > 0
        d = day_of(t)
        if want != inside:
            out[d] = out.get(d, 0.0) - FEE_ONE_WAY
            inside = want
        if inside:
            out[d] = out.get(d, 0.0) + r
    return out


def rotate(funds, k, start_ms, end_ms):
    """Every week, equal weights in the k coins with the highest positive funding sum over the past week."""
    out, held, t = {}, set(), start_ms + WEEK
    while t < end_ms:
        scores = {}
        for s, fund in funds.items():
            if fund and fund[0][0] <= t - 4 * WEEK:           # listed for a month at least
                past = sum(r for ft, r in fund if t - WEEK <= ft < t)
                if past > 0:
                    scores[s] = past
        pick = set(sorted(scores, key=scores.get, reverse=True)[:k])
        changed = len(pick ^ held)
        if changed:
            out[day_of(t)] = out.get(day_of(t), 0.0) - changed * FEE_ONE_WAY / k
        held = pick
        for s in held:
            for ft, r in funds[s]:
                if t <= ft < t + WEEK:
                    out[day_of(ft)] = out.get(day_of(ft), 0.0) + r / k
        t += WEEK
    return out


# ------------------------------------------------------------------ measuring
def year_table(daily):
    """{year: (annualised % on capital, worst month %, share of losing months)}"""
    years = {}
    for d, r in daily.items():
        y = datetime.fromtimestamp(d / 1000, timezone.utc)
        years.setdefault(y.year, {}).setdefault(y.month, 0.0)
        years[y.year][y.month] += r / CAPITAL
    out = {}
    for y, months in sorted(years.items()):
        days = len({d for d in daily if datetime.fromtimestamp(d / 1000, timezone.utc).year == y})
        total = sum(months.values())
        out[y] = (100 * total * 365 / max(days, 1), 100 * min(months.values()),
                  sum(v < 0 for v in months.values()) / len(months))
    return out


def max_drawdown(daily):
    cum = peak = dd = 0.0
    for d in sorted(daily):
        cum += daily[d] / CAPITAL
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return 100 * dd


def most_traded(data, n):
    """The n coins with the highest median daily turnover (volume x price) over their history."""
    turnover = {s: statistics.median(r[5] * r[4] for r in rows) for s, rows in data.items() if len(rows) > 60}
    return sorted(turnover, key=turnover.get, reverse=True)[:n]


def line(label, daily, years):
    t = year_table(daily)
    cells = "".join("%9s" % ("%+.1f%%" % t[y][0] if y in t else "-") for y in years)
    worst = min((v[1] for v in t.values()), default=0)
    losing = statistics.fmean(v[2] for v in t.values()) if t else 0
    print("%-18s%s %9.1f%% %8.0f%% %7.1f%%" % (label, cells, worst, losing * 100, max_drawdown(daily)))


def main():
    data = {}
    for s in base.symbols(False):
        try:
            rows = base.candles(s, False)
        except Exception:
            continue
        if rows:
            data[s] = rows
    if not data:
        sys.exit("No daily candles cached: run pump_short_backtest.py first.")
    coins = most_traded(data, TOP)
    for must in ("BTC-USDT", "ETH-USDT"):
        if must in data and must not in coins:
            coins.insert(0, must)
    print("Funding history for the %d most traded coins..." % len(coins), flush=True)
    funds = {}
    for s in coins:
        try:
            funds[s] = base.funding(s, data[s][0][0], False)
        except Exception as e:
            print("  no funding for %s: %s" % (s, str(e)[:60]))
    if not any(funds.values()):
        sys.exit("BingX returned no funding history: nothing to test.")
    start = min(f[0][0] for f in funds.values() if f)
    end = max(f[-1][0] for f in funds.values() if f)
    years = sorted({datetime.fromtimestamp(t / 1000, timezone.utc).year for t in (start, end)} |
                   set(range(datetime.fromtimestamp(start / 1000, timezone.utc).year,
                             datetime.fromtimestamp(end / 1000, timezone.utc).year + 1)))

    head = "%-18s%s %10s %9s %8s" % ("", "".join("%9d" % y for y in years), "worst mo", "losing mo", "max DD")
    print("\nYearly return on capital (annualised for part years), fees included:\n")
    print(head)
    print("-" * len(head))
    for s in coins:
        if funds.get(s):
            name = s.replace("-USDT", "")
            line(name + " always", always(funds[s]), years)
            line(name + " switch", switch(funds[s]), years)
    print()
    for k in (3, 5, 10):
        line("rotate top %d" % k, rotate({s: funds[s] for s in coins if funds.get(s)}, k, start, end), years)
    print("""
How to read it: a few % a year on BTC/ETH "always" is the baseline; "switch" shows whether stepping out of
negative funding helps after fees; "rotate" chases the highest funding, more return and more risk (those coins
can be delisted, and their spot may not be on BingX). "worst mo" is the worst single month, "losing mo" the
share of months that lost, "max DD" the deepest fall. Leaving the price gap between spot and perpetual out
flatters small, illiquid coins the most.""")


if __name__ == "__main__":
    main()
