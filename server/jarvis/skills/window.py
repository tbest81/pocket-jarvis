"""What the boxes of the laptop window show besides the numbers that change every second: his day, the course of his balance, and a small
line for each price. Read rarely, in a thread of its own, and only for the eye: where a source fails its box stays without it."""
import datetime
import json
import os
import threading
import time
import urllib.parse

from .. import brain, config, storage
from ..log import log
from . import activity, bingx, mail, market, shopping, weather, where

EQUITY = "equity.json"           # his equity every ten minutes, a week of it: [[time, dollars], ...]
WEEK, POINTS = 7 * 86400, 72
KEPT = 8 * 86400
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=5d&interval=60m"
MOVED = ("TRANSFER", "TRIAL_FUND")            # money he put in or took out: no gain and no loss
_got = {"lines": {}, "books": None, "outside": (0.0, None), "mail": (0.0, None)}


# ---------------------------------------------------------------- a line of the last day for each price
def _small(closes):
    """The course as whole numbers from 0 to 99: /status is asked every second."""
    closes = [float(c) for c in closes if c]
    low, high = min(closes), max(closes)
    return [round(99 * (c - low) / (high - low)) if high > low else 50 for c in closes]


def _read_lines():
    for label, src, key in market.HUD:
        try:
            if src == "bingx":
                rows = bingx._get("/openApi/swap/v3/quote/klines", {"symbol": key + "-USDT", "interval": "1h", "limit": 24}) or []
                closes = [r["close"] for r in sorted(rows, key=lambda r: int(r["time"]))]
            elif src == "yahoo":
                got = market._get(YAHOO % urllib.parse.quote(key))["chart"]["result"][0]["indicators"]["quote"][0]["close"]
                closes = [c for c in got if c][-24:]
            else:
                continue
            if len(closes) > 3:
                _got["lines"][label] = _small(closes)
        except Exception as e:
            log("window", "no line for", label, str(e)[:80])
        time.sleep(.2)


# ---------------------------------------------------------------- his balance over the last week
def _jump(a, b):
    return abs(a - b) > .1 * max(a, b)


def _write_equity():
    got, read = bingx.status(), bingx._last.get("balance", (0, None))[1] or {}
    if not got or got.get("equity") is None or "equity" not in read or bingx.busy_for():       # an empty answer is no empty account
        return
    with storage.lock(EQUITY):
        rows = [r for r in storage.load(EQUITY, []) if r[0] > time.time() - KEPT]
        storage.save(EQUITY, rows + [[int(time.time()), got["equity"]]])
    if rows and _jump(got["equity"], rows[-1][1]):
        _read_books()                           # did he move money?


def _read_books():
    """What BingX has booked in the last week: [(time, dollars, did he move it himself)], and what he has now."""
    if not bingx._creds()[0]:
        return
    now = time.time()
    left = bingx._num(bingx._recent("balance", 60, bingx._balance).get("balance"))
    got = bingx._get("/openApi/swap/v2/user/income", {"startTime": int((now - WEEK) * 1000), "endTime": int(now * 1000), "limit": 1000},
                     signed=True) or []
    kinds = [str(r.get("incomeType", "")).upper() for r in got]
    rows = sorted((int(r["time"]) / 1000, bingx._num(r.get("income")), k in MOVED) for r, k in zip(got, kinds))
    if _got["books"] is None:
        log("window", "booked in a week:", ", ".join("%s %d" % (k, kinds.count(k)) for k in sorted(set(kinds))) or "nothing")
    _got["books"] = {"rows": rows, "left": left}


def _made(kept, trades, moved):
    """[(time, dollars that his trades had made until then)]: from the books, and from kept on by what was written down."""
    rows, total = [], 0.0
    for t, v in trades:
        if not kept or t < kept[0][0]:
            total += v
            rows.append((t, total))
    for i, (t, v) in enumerate(kept):
        if i:
            at, old = kept[i - 1]
            booked, own = (sum(x for u, x in what if at < u <= t) for what in (trades, moved))
            step = v - old - own
            if abs(step - booked) > .1 * max(v, old):              # neither a trade nor booked as moved: money he moved all the same
                step = booked
            total += step
        rows.append((t, total))
    return rows


def curve():
    """[[time, dollars], ...] over the last week for the BingX box: his balance as his trades made it. Money he puts in or takes out is no
    step in it, it is as if the most he had in there had been there all week. None while there is nothing to draw."""
    books, kept, now = _got["books"], storage.load(EQUITY, []), time.time()
    trades, moved, levels = [], [], [v for _, v in kept]
    if books:
        trades = [(t, v) for t, v, own in books["rows"] if not own]
        moved = [(t, v) for t, v, own in books["rows"] if own]
        if books["left"] or moved:                                # emptied, and BingX does not say when: what he had is not known
            total = books["left"] - sum(v for _, v, _ in books["rows"])
            levels.append(total)
            for _, v, _ in books["rows"]:
                total += v
                levels.append(total)
    rows = ([(now - WEEK, 0.0)] if books else []) + _made(kept, trades, moved)
    if not rows or now - rows[0][0] < 3600 or max(levels, default=0) < 1:
        return None
    most, made = max(levels), rows[-1][1]
    start, out, i = max(rows[0][0], now - WEEK), [], 0
    for n in range(POINTS):
        t = start + (now - start) * n / (POINTS - 1)
        while i + 1 < len(rows) and rows[i + 1][0] <= t:
            i += 1
        out.append([int(t), round(max(0.0, most + rows[i][1] - made), 2)])
    return out


# ---------------------------------------------------------------- his day
def outside():
    """(degrees, what it looks like, chance of rain in percent) of the last half hour, or None."""
    t, now = _got["outside"]
    if not 0 <= time.time() - t < 1800:
        now = weather.brief()
        if now:
            _got["outside"] = (time.time(), now)
    return now


def _read_mail():
    _got["mail"] = (time.time(), mail.unread())


def _questions():
    """How often he has spoken to Jarvis today, wherever."""
    path, today, n = config.data_path(brain.ARCHIVE), datetime.datetime.now(config.TZ).date().isoformat(), 0
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.stat(path).st_size - 400000))
            for line in f.read().decode("utf-8", "replace").splitlines():
                try:
                    n += json.loads(line)["t"][:10] == today
                except (ValueError, KeyError, TypeError):
                    continue                    # the first line may be cut in the middle
    except FileNotFoundError:
        pass
    return n


def _long(seconds):
    m = int(seconds / 60 + .5)
    return "%d min" % m if m < 60 else "%d h %02d min" % divmod(m, 60)


def _day():
    """[(name, value)] for the Today box."""
    tot, out = activity.totals(activity.spans()), where.rows() + shopping.rows()
    if activity._load()["on"]:
        out += [("Studied", _long(tot.get("study", 0))), ("At the laptop", _long(sum(tot.values())))]
        fun = sum(tot.get(k, 0) for k in ("video", "game", "social"))
        if fun >= 600:
            out.append(("Videos and games", _long(fun)))
    out.append(("Questions to Jarvis", str(_questions())))
    t, now = _got["outside"]
    if now and time.time() - t < 7200:
        out.append(("Outside", "%d°, %s" % now[:2]))
    t, n = _got["mail"]
    if n is not None and time.time() - t < 7200:
        out.append(("Unread mails", "%d%s" % (n, "+" if n >= mail.MOST else "")))
    return out


def _kept(fn, seconds):
    """fn, asked at most every so many seconds: /status comes once a second."""
    box = {"t": 0.0, "v": None}

    def read():
        if not 0 <= time.time() - box["t"] < seconds:
            box["t"] = time.time()
            box["v"] = fn()
        return box["v"]
    return read


JOBS = [(_write_equity, 600), (_read_books, 1500), (_read_lines, 1200), (outside, 1810), (_read_mail, 600)]


def _loop(ctx):
    time.sleep(20)                              # the server has more urgent things to do when it starts
    due = {}
    while True:
        for job, every in JOBS:
            if time.time() >= due.get(job, 0):
                due[job] = time.time() + every
                try:
                    job()
                except Exception as e:
                    log("window", job.__name__, "failed:", str(e)[:100])
        time.sleep(10)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="window").start()


STATUS = {"today": _kept(_day, 20), "curve": _kept(curve, 60), "lines": lambda: _got["lines"]}
