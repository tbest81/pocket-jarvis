#!/usr/bin/env python3
"""How do the traders really trade? Reads the OLD posts of the chosen Telegram topics and measures it: how big each
position was, stops, additions, how far trades went against them, how long they were held - and what copying them with
different settings would have done to a small account. Research only: it places no orders and changes no settings.

    python trader_history.py fetch [days]     download the posts and cards (Jarvis must be stopped: one login)
    python trader_history.py read [max]       read the cards with Gemini, saved as it goes; run again to continue
    python trader_history.py reread [max]     forget the readings and start over (after the reading rules changed)
    python trader_history.py report [balance] the measurements and the simulation

Run as the jarvis user in /home/jarvis/app. Everything is kept in jarvis-data/history.

What it cannot see: trades they never posted or deleted, and closes they never posted (those count as still open, at
today's price). The simulation enters and leaves at the hourly price of the post, stops are checked on hourly candles,
and fees, funding and slippage are included."""
import bisect
import json
import os
import statistics
import sys
import time

from jarvis import config, llm
from jarvis.skills import autotrade, bingx, copytrade as ct, telegram_watch as tw

DIR = config.data_path("history")
POSTS, READS, REPORT = "posts.jsonl", "reads.jsonl", "report.txt"
HOUR, DAY = 3600000, 86400000
COST = 0.0005 + 0.0010            # taker fee + slippage, per side
READ_PAUSE = 4.5                  # seconds between cards: the free tier allows 15 requests a minute
READ_MAX = 450                    # cards per run: the free tier allows 500 a day for this model
MIN_CLOSED = 30                   # fewer closed trades than this prove nothing


# ---------------------------------------------------------------- files
def _path(name):
    os.makedirs(DIR, exist_ok=True)
    return os.path.join(DIR, name)


def _rows(name):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except FileNotFoundError:
        return []


def _add(name, row):
    with open(_path(name), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 1. fetch
def fetch(days, client=None, login=None):
    login = login or tw._login()
    if not login:
        raise SystemExit("Telegram girişi yok: önce telegram_login.py")
    if client is None:
        from telethon.sessions import StringSession
        from telethon.sync import TelegramClient
        client = TelegramClient(StringSession(login["session"]), int(login["api_id"]), login["api_hash"],
                                device_model="Jarvis")
        client.connect()
        if not client.is_user_authorized():
            raise SystemExit("Telegram oturumu kapanmış: telegram_login.py ile yeniden gir")
    since, have, n = time.time() - days * 86400, {r["id"] for r in _rows(POSTS)}, 0
    dialogs = {d.id: d for d in client.iter_dialogs()}
    for chat in login["chats"]:
        d = dialogs.get(chat["id"])
        for topic in (chat.get("topics") or [None]) if d else []:
            found = []
            only = {"reply_to": topic} if topic and topic != 1 else {}
            for m in client.iter_messages(d.entity, **only):
                if m.date.timestamp() < since:
                    break
                if topic is None or tw._topic(m) == topic:
                    found.append(m)
            for post in tw._posts(found):
                first = post[0]
                key = "%s_%d" % (chat["id"], first.id)
                text, images = tw._words(post), [m for m in post if tw._is_image(m)]
                if key in have or not (images or tw.WORTH.search(text)):
                    continue
                files = []
                for i, m in enumerate(images[:10]):
                    data = client.download_media(m, file=bytes)
                    if data:
                        files.append("%s_%d.jpg" % (key, i))
                        with open(_path(files[-1]), "wb") as f:
                            f.write(data)
                h = first.reply_to
                _add(POSTS, {"id": key, "t": int(first.date.timestamp() * 1000), "text": text, "files": files,
                             "sender": tw._sender(first, chat), "parent": "%s_%d" % (chat["id"], h.reply_to_msg_id)
                             if h is not None and h.reply_to_msg_id else None,
                             "mime": ["image/jpeg" if m.photo else m.file.mime_type for m in images[:10]]})
                n += 1
                if n % 50 == 0:
                    print("%d gönderi indirildi..." % n, flush=True)
    client.disconnect()
    print("Bitti: %d yeni gönderi, toplam %d." % (n, len(have) + n))
    return n


# ---------------------------------------------------------------- 2. read
_memo = {}


def _resolve(name):
    if name not in _memo:
        _memo[name] = ct._resolve(name)
    return _memo[name]


def _open_now(reads, before):
    """The positions still open before this moment, for copytrade._known()."""
    ps = positions([r for r in reads if r["t"] < before], _resolve)
    return ct._known([(p["trader"], ct._short(p["symbol"]), p["side"], p["entry"]) for p in ps if not p["closed"]])


def read(limit=READ_MAX, pause=READ_PAUSE, model=None):
    posts = sorted(_rows(POSTS), key=lambda p: p["t"])
    reads = _rows(READS)
    done = {r["id"] for r in reads}
    texts = {p["id"]: p["text"] for p in posts}
    todo, n, misses = [p for p in posts if p["id"] not in done], 0, 0
    model = model or config.FAST_MODELS[:1]           # 500 a day; the live posts are read by the stronger ones
    queue = todo[:limit]
    while queue:
        p = queue.pop(0)
        parts = []
        for name, mime in zip(p["files"], p["mime"]):
            with open(_path(name), "rb") as f:
                parts.append(llm.types.Part.from_bytes(data=f.read(), mime_type=mime))
        text = p["text"]
        if texts.get(p["parent"]):
            text += "\n(This is a reply to an earlier post: %s)" % texts[p["parent"]][:500]
        try:
            items = ct._read(parts, text, models=model, known=_open_now(reads, p["t"]))
            misses = 0
        except llm.LLMUnavailable as e:
            misses += 1
            print("Model cevap vermedi (%s)" % str(e)[:80], flush=True)
            if misses >= 4:
                print("Günlük kota dolmuş olabilir. Kaldığı yerden devam için aynı komutu yarın çalıştır.")
                break
            time.sleep(pause * 6)
            queue.append(p)                                   # tried again at the end; the report sorts by time
            continue
        except (ValueError, llm.LLMBadRequest) as e:      # an answer that is not JSON: this post is given up
            items = []
            print("Okunamadı:", p["id"], str(e)[:80], flush=True)
        for it in items:
            it["trader"] = ct._who(it["trader"], text, p["sender"])
        reads.append({"id": p["id"], "t": p["t"], "items": items})
        _add(READS, reads[-1])
        n += 1
        if n % 25 == 0:
            print("%d / %d gönderi okundu" % (n, len(todo)), flush=True)
        time.sleep(pause)
    left = len({p["id"] for p in posts} - {r["id"] for r in reads})
    print("Okunan: %d, kalan: %d." % (n, left))
    return left


# ---------------------------------------------------------------- 3. positions, with the same rules as the live copier
def positions(reads, resolve):
    """One dict per position, oldest first. events: (time, "open"|"add"|"cut"|"close", value): their size for open and
    add (None when unknown), the share closed for a cut."""
    out, live, cuts = [], {}, {}
    for r in sorted(reads, key=lambda x: x["t"]):
        for it in r["items"]:
            sym = resolve(it["name"])
            if not sym or it["trader"] not in ct.TRADERS or it.get("misread"):
                continue
            key = (it["trader"], sym, it["side"])
            p = live.get(key)
            if it["closed"] and not p:                          # the direction of a closing card is easily misread
                key = (it["trader"], sym, "long" if it["side"] == "short" else "short")
                p = live.get(key)
            if it["closed"]:
                if p:
                    p["events"].append((r["t"], "close", None))
                    p["closed"], p["exit"] = r["t"], it.get("seen")
                    del live[key]
                continue
            if not p:
                if it.get("part"):
                    continue
                it = dict(it, stop=ct._their_stop(it))
                # plans: the stop and the entry every entry post named, {time: (stop, entry)}
                p = {"trader": it["trader"], "symbol": sym, "side": it["side"], "t": r["t"], "entry": it["their_entry"],
                     "size": it.get("size"), "stop": it["stop"],
                     "plans": {r["t"]: (it["stop"], it["their_entry"])}, "late": it.get("new") is False,
                     "events": [(r["t"], "open", it.get("size"))], "closed": None, "exit": None, "peak": it.get("size"),
                     "stop_from": r["t"], "targets": {r["t"]: it.get("target")}}
                live[key] = p
                out.append(p)
                continue
            old = {"entry": p["entry"], "size": p["size"]}
            change = ("cut", it["part"]) if it.get("part") else ct._change(old, it)
            if change and change[0] == "cut":
                t, share = cuts.get(key, (0, 0))
                if r["t"] - t < ct.SAME_CUT * 1000 and abs(share - change[1]) < 0.1:
                    continue
                cuts[key] = (r["t"], change[1])
                p["events"].append((r["t"], "cut", change[1]))
                p["size"] = it.get("size") or (p["size"] * (1 - change[1]) if p["size"] else None)
            elif change and change[0] == "late":
                p["entry"] = it["their_entry"]
            elif change and change[0] == "again":
                p["events"].append((r["t"], "again", it.get("size")))
                p["entry"], p["size"] = it["their_entry"], it.get("size")
                p["plans"][r["t"]] = (ct._their_stop(it), it["their_entry"])
                p["targets"][r["t"]] = it.get("target")
            elif change:
                p["events"].append((r["t"], "add", it.get("size")))
                p["entry"], p["size"] = it.get("their_entry") or p["entry"], it.get("size") or p["size"]
                p["peak"] = max(p["peak"] or 0, p["size"] or 0) or None
            elif it.get("size") and not p["size"]:
                p["size"] = p["peak"] = it["size"]
                p["events"][0] = (p["events"][0][0], "open", it["size"])
            if ct._their_stop(it) and not p["stop"]:
                p["stop"], p["stop_from"] = ct._their_stop(it), r["t"]
    return out


def legs(ps):
    """Every entry on its own. They often go into a coin again, months later and at three times the price; measured
    as one trade with the last entry, the first one looked like a misread price and was dropped (24 Dec: the first trader's two
    worst trades, shorts that went 2.8 and 11 times against him, were missing from the report)."""
    out = []
    for p in ps:
        starts = sorted(p["plans"])
        for t, following in zip(starts, starts[1:] + [float("inf")]):
            stop, entry = p["plans"][t]
            first = t == p["t"]
            late_stop = first and not stop and p["stop"] and p["stop_from"] < following
            size = next((v for et, k, v in p["events"] if et == t and k in ("open", "again")), None)
            out.append(dict(p, t=t, entry=entry, stop=p["stop"] if late_stop else stop, late=p["late"] and first,
                            stop_from=p["stop_from"] if late_stop else t, again=not first,
                            events=[(t, "open", size)] + [e for e in p["events"] if t <= e[0] < following and
                                                          e[1] in ("add", "cut")]))
    return out


# ---------------------------------------------------------------- prices
PACE = 0.7                        # seconds between requests: Jarvis asks BingX every second from the same address
BUSY = ("100410", "109415", "109429", "Too many", "too many")
WAITS = (30, 60, 120, 300, 900)   # after "too many requests"; retrying at once only prolongs the block
_last = [0.0]


def _bingx(path, **params):
    """24 Dec: at 4 requests a second BingX refused 42 coins, and the report silently rested on the others."""
    for wait in WAITS + (None,):
        time.sleep(max(0.0, PACE - (time.time() - _last[0])))
        _last[0] = time.time()
        try:
            return bingx._get(path, params) or []
        except RuntimeError as e:
            if wait is None or not any(b in str(e) for b in BUSY):
                raise
            print("BingX yavaşla dedi, %d sn bekliyorum" % wait, flush=True)
            time.sleep(wait)


def _cached(name, need, since, get):
    """Rows [[time, ...]] from since on; what is on disk is reused when it reaches back that far and is a day old."""
    try:
        with open(_path(name), encoding="utf-8") as f:
            d = json.load(f)
        if d["since"] <= since and d["until"] >= need - DAY:
            return d["rows"]
    except (FileNotFoundError, ValueError, KeyError):
        pass
    rows = sorted(get())
    with open(_path(name), "w", encoding="utf-8") as f:
        json.dump({"since": since, "until": need, "rows": rows}, f)
    return rows


def hourly(sym, since, now):
    def get():
        out, t = {}, since
        while t < now:
            for c in _bingx("/openApi/swap/v3/quote/klines", symbol=sym, interval="1h", startTime=t,
                            endTime=min(now, t + 900 * HOUR), limit=1000):
                out[int(c["time"])] = [int(c["time"])] + [float(c[k]) for k in ("open", "high", "low", "close")]
            t += 900 * HOUR
        return list(out.values())
    return _cached("k1h_%s.json" % sym, now, since, get)


def funding(sym, since, now):
    def get():
        out, t = {}, since
        while t < now:                                    # windows of 30 days: at most 720 payments each
            for r in _bingx("/openApi/swap/v2/quote/fundingRate", symbol=sym, startTime=t, endTime=min(now, t + 30 * DAY),
                            limit=1000):
                out[int(r["fundingTime"])] = [int(r["fundingTime"]), float(r["fundingRate"])]
            t += 30 * DAY
        return list(out.values())
    return _cached("fund_%s.json" % sym, now, since, get)


def _at(rows, t):
    """The candle a moment falls in (index), or None outside the data."""
    i = bisect.bisect_right(rows, [t, float("inf")]) - 1
    return i if i >= 0 and t - rows[i][0] < 6 * HOUR else None


# ---------------------------------------------------------------- measurements
def measure(p, rows, now):
    """Adds what the market did to this position: result, worst move against it, and the coin's usual daily range."""
    s = ct._sign(p["side"])
    a, b = _at(rows, p["t"]), _at(rows, p["closed"] or now)
    if a is None or b is None or b < a:
        return False
    first = p["first"] = rows[a][4]
    entry = p["plans"][p["t"]][1]                             # the entry of THIS post, not of a later one
    if entry and not 0.5 < first / entry < 2 and not p["late"]:
        p["wrong"] = True                                     # another contract, or a misread price: leave it out
        del p["first"]
        return False
    p["hit"] = None                                           # when the stop they named was reached before the close
    for i in range(a + 1, b + 1):
        if p["stop"] and rows[i][0] >= p["stop_from"] and s * (first - p["stop"]) > 0 and (
                (rows[i][2] >= p["stop"]) if s < 0 else (rows[i][3] <= p["stop"])):
            p["hit"], b = rows[i][0], i
            break
    span = rows[a + 1:b + 1]
    worst = first if not span else max(r[2] for r in span) if s < 0 else min(r[3] for r in span)
    p["against"] = max(0.0, -s * (worst / first - 1))
    left, got = 1.0, 0.0                                      # what they took off on the way counts at its own price
    for t, k, v in p["events"]:
        i = _at(rows, t) if k == "cut" else None
        if i is not None and i <= b and not (p["hit"] and rows[i][0] >= p["hit"]):
            got += left * v * s * (rows[i][4] / first - 1)
            left *= 1 - v
    p["result"] = got + left * s * ((p["stop"] if p["hit"] else rows[b][4]) / first - 1)
    p["hours"] = (rows[b][0] - rows[a][0]) / HOUR
    before = rows[max(0, a - 14 * 24):a]
    days = [before[i:i + 24] for i in range(0, len(before) - 23, 24)]
    p["range"] = statistics.fmean((max(r[2] for r in d) - min(r[3] for r in d)) / d[-1][4] for d in days) if days else None
    p["add_at"] = [-s * (rows[i][4] / first - 1) for t, k, _ in p["events"] if k == "add"
                   for i in [_at(rows, t)] if i is not None]
    return True


def _replay(p, rows, now):
    """Their own position hour by hour: (time, profit in USDT so far, position in USDT). Additions are bought at the
    price of their post; a cut takes its share of the profit."""
    s, i, booked = ct._sign(p["side"]), _at(rows, p["t"]), 0.0
    fills, events = [], list(p["events"])
    while i < len(rows) and rows[i][0] <= now:
        t, px = rows[i][0], rows[i][4]
        while events and events[0][0] < t + HOUR:
            _, k, v = events.pop(0)
            coins = sum(q for q, _ in fills)
            if k in ("open", "add", "again") and v:
                new = v / (p["entry"] or px) - coins if k == "add" else v / px     # "again" comes on top
                if new > 0:
                    fills.append((new, px))
            elif k in ("cut", "close"):
                share = 1.0 if k == "close" else v
                booked += share * sum(s * q * (px - e) for q, e in fills)
                fills = [(q * (1 - share), e) for q, e in fills] if share < 1 else []
        yield t, booked + sum(s * q * (px - e) for q, e in fills), sum(q for q, _ in fills) * px
        i += 1


def account_needed(ps, data, now):
    """(deepest fall in USDT of all their posted trades together, biggest total position). With less money than the
    first a stopless cross account would have been liquidated, so their account is at least that big."""
    total, held = {}, {}
    for p in ps:
        if any(v for _, k, v in p["events"] if k in ("open", "again")) and "first" in p:
            before = 0.0
            for t, pnl, size in _replay(p, data[p["symbol"]], now):
                total[t] = total.get(t, 0.0) + pnl - before       # hourly changes, summed up below
                held[t] = held.get(t, 0.0) + size
                before = pnl
    low = top = run = 0.0
    for t in sorted(total):
        run += total[t]
        top = max(top, run)
        low = max(low, top - run)
    return low, max(held.values(), default=0.0)


# ---------------------------------------------------------------- the simulation
def simulate(ps, data, funds, now, balance, bank, risk, far, start=0, old=False, tp=False, least=None, typical=None):
    """Copies the positions with one set of settings; returns final balance, deepest fall, worst trade, stops, trades.
    bank None = every trade the same size. far = distance of the stop when they gave none (None = really no stop).
    least = {symbol: (smallest quantity, smallest USDT)} BingX accepts: a smaller order is not placed.
    tp = close everything at the first target they named (what the live copier did until 24 Dec).
    typical = "trade birebir": their share exactly, and this size (USDT) for a post that shows none.
    old = the settings of 24 Dec: 10% margin x their leverage (200x), stop where one trade costs 30%."""
    ps = [p for p in ps if "first" in p and not p["late"] and p["t"] >= start]
    if not ps:
        return None
    events = sorted((max(t, p["t"]), n, k, v) for n, p in enumerate(ps) for t, k, v in p["events"])
    cash, held, results, stops = balance, {}, [], 0
    top, fall, gross, e = balance, 0.0, 0.0, 0

    def value(h, price):
        return sum(ct._sign(h["side"]) * q * (price - px) for q, px in h["fills"])

    def out(n, share, price, t):
        nonlocal cash
        h = held[n]
        got = value(h, price) * share - sum(q for q, _ in h["fills"]) * price * share * COST
        cash += got
        h["got"] += got
        h["fills"] = [(q * (1 - share), px) for q, px in h["fills"]]
        h["risk"] *= 1 - share
        if share >= 1:
            if h["got"]:                                         # nothing was opened: not a trade
                results.append(h["got"])
            del held[n]

    def into(n, p, price, target, stop, equity):
        nonlocal cash
        h = held.setdefault(n, {"side": p["side"], "symbol": p["symbol"], "fills": [], "got": 0.0, "stop": stop, "risk": 0.0})
        have = sum(q for q, _ in h["fills"]) * price
        usd = target - have
        dist = abs(price - stop) / price if stop else 1.0
        if not old and not typical and sum(x["risk"] for x in held.values()) + usd * dist > equity * autotrade.OPEN_RISK:
            usd = 0.0                                            # the live copier's limit for all open copies together
        if not old and sum(sum(q * x for q, x in o["fills"]) for o in held.values()) + usd > equity * autotrade.OPEN_SIZE:
            usd = 0.0
        q, u = (least or {}).get(p["symbol"], (0.0, 0.0))
        if usd < max(q * price, u):
            usd = 0.0
        if usd > 0:
            h["risk"] += usd * dist
            h["fills"].append((usd / price, price))
            cash -= usd * COST
            h["got"] -= usd * COST

    for t in range(events[0][0] // HOUR * HOUR, now + HOUR, HOUR):
        price, bars = {}, {}
        for sym in {h["symbol"] for h in held.values()} | {ps[n]["symbol"] for et, n, _, _ in events[e:e + 50] if et < t + HOUR}:
            i = _at(data[sym], t)
            if i is not None:
                bars[sym], price[sym] = data[sym][i], data[sym][i][4]
        for n in list(held):                                     # stops first: the pessimistic order
            h = held[n]
            bar = bars.get(h["symbol"])
            if not bar or bar[0] < t:
                continue
            short = h["side"] == "short"
            goal = tp and h.get("target")
            if goal and not (h["stop"] and ((bar[2] >= h["stop"]) if short else (bar[3] <= h["stop"]))) and (
                    (bar[3] <= goal) if short else (bar[2] >= goal)):
                out(n, 1.0, goal, t)
                continue
            if not h["stop"]:
                continue
            if (bar[2] >= h["stop"]) if short else (bar[3] <= h["stop"]):
                out(n, 1.0, max(bar[1], h["stop"]) if short else min(bar[1], h["stop"]), t)
                stops += 1
        for h in held.values():                                  # funding: a positive rate is paid to shorts
            f = funds.get(h["symbol"], [])
            for ft, rate in f[bisect.bisect_left(f, [t, -1e9]):bisect.bisect_left(f, [t + HOUR, -1e9])]:
                pay = -ct._sign(h["side"]) * rate * sum(q for q, _ in h["fills"]) * price.get(h["symbol"], 0)
                cash += pay
                h["got"] += pay
        equity = cash + sum(value(h, price[h["symbol"]]) for h in held.values() if h["symbol"] in price)
        if equity <= balance * 0.01:                             # cross margin: everything goes at once
            return {"end": 0.0, "fall": 1.0, "worst": min(results + [-balance]), "stops": stops, "n": len(results) + len(held)}
        while e < len(events) and events[e][0] < t + HOUR:
            et, n, kind, v = events[e]
            e += 1
            p = ps[n]
            px = price.get(p["symbol"])
            if not px or (kind not in ("open", "again") and n not in held):
                continue                                         # already stopped out: later posts do not matter
            their_stop, their = p["plans"].get(et, (held[n]["stop"] if n in held else None, None))
            if their and n not in held:
                bar = bars[p["symbol"]]                          # the live copier does not chase a price that ran
                if not bar[3] * (1 - autotrade.SLIPPAGE) <= their <= bar[2] * (1 + autotrade.SLIPPAGE):
                    continue
            s = ct._sign(p["side"])
            if kind == "close":
                out(n, 1.0, px, t)
            elif kind == "cut":
                out(n, min(1.0, v), px, t)
            else:
                stop = their_stop if their_stop and s * (px - their_stop) > 0 else px * (1 - s * far) if far else None
                if old:
                    stop, target = px * (1 - s * 0.015), equity * 20 * (1 + len(held.get(n, {"fills": []})["fills"]))
                else:
                    dist = abs(px - stop) / px if stop else 1.0
                    cap = min(ct.EXACT_MAX if typical else risk / dist, 1.0) * equity
                    v = v or typical
                    have = sum(q for q, _ in held[n]["fills"]) * px if n in held else 0.0
                    if bank and v:
                        target = min(equity * v / bank + (have if kind == "again" else 0.0), cap)
                    else:
                        target = min(have + cap / 2, cap)
                into(n, p, px, target, stop, equity)
                goal = p["targets"].get(et)
                if n in held and goal and s * (goal - px) > 0:
                    held[n]["target"] = goal
        gross = max(gross, sum(sum(q for q, _ in h["fills"]) * price.get(h["symbol"], 0) for h in held.values()) / equity)
        top = max(top, equity)
        fall = max(fall, 1 - equity / top)
    end = cash + sum(value(h, price[h["symbol"]]) for h in held.values() if h["symbol"] in price)
    results += [h["got"] + (value(h, price[h["symbol"]]) if h["symbol"] in price else 0)
                for h in held.values() if h["fills"]]
    if not results:
        return None
    return {"end": end, "fall": fall, "worst": min(results), "stops": stops, "n": len(results),
            "gross": gross}


# ---------------------------------------------------------------- the report
def coverage(reads, resolve, posts):
    """What happened to every trade the model saw, so that a thin report shows where the rest went."""
    n = dict.fromkeys(("seen", "misread", "other", "unknown", "orphan"), 0)
    names, others, live = {}, {}, set()
    for r in sorted(reads, key=lambda x: x["t"]):
        for it in r["items"]:
            n["seen"] += 1
            sym, key = resolve(it["name"]), None
            if it.get("misread"):
                n["misread"] += 1
            elif it["trader"] not in ct.TRADERS:
                n["other"] += 1
                others[it["trader"]] = others.get(it["trader"], 0) + 1
            elif not sym:
                n["unknown"] += 1
                names[it["name"]] = names.get(it["name"], 0) + 1
            else:
                key = (it["trader"], sym)
                if not it["closed"]:
                    if not it.get("part"):
                        live.add(key)
                elif key in live:
                    live.discard(key)
                else:
                    n["orphan"] += 1

    def top(d):
        return ", ".join("%s×%d" % x for x in sorted(d.items(), key=lambda x: -x[1])[:8])
    empty = sum(1 for r in reads if not r["items"])
    return ["Okuma: %d gönderiden %d okundu, %d tanesinde işlem yok, toplam %d işlem satırı" % (
                posts, len(reads), empty, n["seen"]),
            "  elenen: %d şüpheli okuma, %d başka isim%s, %d BingX'te olmayan coin%s" % (
                n["misread"], n["other"], " (%s)" % top(others) if others else "", n["unknown"],
                " (%s)" % top(names) if names else ""),
            "  açılışını görmediğimiz kapanış: %d" % n["orphan"]]


def _market(p, btc, now):
    """What the same direction in BTC brought from this entry to its end."""
    a, b = _at(btc, p["t"]), _at(btc, p["hit"] or p["closed"] or now)
    return None if a is None or b is None else ct._sign(p["side"]) * (btc[b][4] / btc[a][4] - 1)


def listing(ps):
    """Every position on one line, to compare with the posts by eye."""
    out = ["", "İşlem listesi (sonuç: gönderi anından kapanışa ya da bugüne fiyat hareketi)"]
    for p in sorted(ps, key=lambda p: p["t"]):
        if "first" not in p:
            continue
        kinds = "".join({"add": "+", "cut": "-", "again": "*"}.get(k, "") for _, k, _ in p["events"])
        out.append("%s %-5s %-10s %-5s %8s  stop %-6s %-7s %7s  terse %6s %s%s" % (
            time.strftime("%d.%m", time.localtime(p["t"] / 1000)), p["trader"], ct._short(p["symbol"])[:10], p["side"],
            "%.0fk$" % (p["events"][0][2] / 1000) if p["events"][0][2] else "?",
            _pc(abs(p["stop"] / p["first"] - 1)) if p["stop"] else "yok", "stop" if p["hit"] else "kapandı" if p["closed"] else "açık",
            _pc(p["result"]), _pc(p["against"]), kinds, (" (yeniden giriş)" if p["again"] else "") + (" (eski)" if p["late"] else "")))
    return out


def _least():
    return {c.get("symbol"): (bingx._num(c.get("tradeMinQuantity")), bingx._num(c.get("tradeMinUSDT")))
            for c in ct._contract_rows()}


def _pc(x):
    return "%%%.1f" % (x * 100)


def _q(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def _usd(x):
    return "{:,.0f}".format(x).replace(",", ".") + " $"


def describe(who, ps, data, now):
    """ps: whole positions; what is counted is every entry on its own (legs), measured by report()."""
    out = ["", "=" * 60]
    ps, whole = [x for x in legs(ps)], ps
    for p in ps:
        measure(p, data[p["symbol"]], now)
    out.append("%s: %d giriş (%d pozisyon)" % (who, len(ps), len(whole)))
    ok = [p for p in ps if "first" in p]
    closed = [p for p in ok if p["closed"] or p["hit"]]
    out.append("Yazdığı stopa değen: %d, kapanışını paylaştığı: %d, hâlâ açık: %d%s" % (
        sum(1 for p in ok if p["hit"]), sum(1 for p in ok if p["closed"] and not p["hit"]), len(ok) - len(closed),
        "" if len(ok) == len(ps) else ", fiyatı uymadığı için çıkarılan: %d" % (len(ps) - len(ok))))
    if closed:
        wins = [p["result"] for p in closed if p["result"] > 0]
        losses = [p["result"] for p in closed if p["result"] <= 0]
        out.append("Kazanma: %s · ortalama kazanç %s · ortalama kayıp %s" % (
            _pc(len(wins) / len(closed)), _pc(statistics.fmean(wins)) if wins else "-",
            _pc(statistics.fmean(losses)) if losses else "-"))
        out.append("Tutma süresi: ortanca %.0f saat" % statistics.median(p["hours"] for p in closed))
        ag = [p["against"] for p in closed]
        out.append("Kapanmadan önce terse gidiş: ortanca %s, 10'da 9'u en fazla %s, en kötüsü %s" % (
            _pc(statistics.median(ag)), _pc(_q(ag, 0.9)), _pc(max(ag))))
        won = [p["against"] for p in closed if p["result"] > 0]
        for d in (0.015, 0.1, 0.2, 0.5, 1.0):
            if won:
                out.append("  stop %s olsaydı kazançlı işlemlerin %s'i erken kapanırdı" % (
                    _pc(d), _pc(sum(1 for x in won if x >= d) / len(won))))
    if len(ok) > 6:
        every = sorted(p["result"] for p in ok)
        out.append("Giriş başına ortalama sonuç (açıklar dahil): %s · en iyi 3'ü olmasa %s · en kötü 3'ü olmasa %s" % (
            _pc(statistics.fmean(every)), _pc(statistics.fmean(every[:-3])), _pc(statistics.fmean(every[3:]))))
        btc = data.get("BTC-USDT")
        same = [x for x in (_market(p, btc, now) for p in ok) if x is not None] if btc else []
        if same:                                              # was it the choice of coins, or just a falling market?
            out.append("Aynı saatlerde aynı yönde BTC açsaydın ortalama: %s" % _pc(statistics.fmean(same)))
    still = [p for p in ok if not p["closed"] and not p["hit"]]
    if still:
        out.append("Hâlâ açık olanlar şu an ortalama %s; en kötüsü %s" % (
            _pc(statistics.fmean(p["result"] for p in still)), _pc(min(p["result"] for p in still))))
    given = [abs(p["stop"] / p["first"] - 1) for p in ok if p["stop"]]
    out.append("Stop yazdığı: %d/%d%s" % (len(given), len(ok), ", ortanca uzaklık " + _pc(statistics.median(given)) if given else ""))
    adds = [x for p in ok for x in p["add_at"]]
    cuts = sum(1 for p in ok for _, k, _ in p["events"] if k == "cut")
    out.append("Ekleme: %d%s · parça kapanış: %d" % (
        len(adds), ", ortanca %s terste iken" % _pc(statistics.median(adds)) if adds else "", cuts))
    sized = [p for p in ok if p["events"][0][2]]
    if sized:
        xs = [p["events"][0][2] for p in sized]
        out.append("İlk giriş boyutu (%d kartta okunabildi): en küçük %s, ortanca %s, en büyük %s" % (
            len(xs), _usd(min(xs)), _usd(statistics.median(xs)), _usd(max(xs))))
        by = [p for p in sized if p["range"]]
        by.sort(key=lambda p: p["range"])
        if len(by) >= 9:
            k = len(by) // 3
            for name, g in (("sakin", by[:k]), ("orta", by[k:-k]), ("oynak", by[-k:])):
                out.append("  %s coinler (günlük oynama ~%s): ortanca %s" % (
                    name, _pc(statistics.median(p["range"] for p in g)), _usd(statistics.median(p["events"][0][2] for p in g))))
        big = sorted(sized, key=lambda p: -p["events"][0][2])
        out.append("  en büyükleri: " + ", ".join("%s %s" % (ct._short(p["symbol"]), _usd(p["events"][0][2])) for p in big[:5]))
        if len(big) > 5:
            out.append("  en küçükleri: " + ", ".join("%s %s" % (ct._short(p["symbol"]), _usd(p["events"][0][2])) for p in big[-5:]))
    low, peak = account_needed(whole, data, now)
    bank = max(low * 1.5, peak / 2)
    if bank:
        out.append("Aynı anda en büyük toplam pozisyon: %s · paylaştıklarında en derin düşüş: %s" % (_usd(peak), _usd(low)))
        out.append("Kasa tahmini: en az %s (varsayım: gerçek kaldıraç en fazla 2X, düşüşün 1,5 katı para)" % _usd(bank))
    return out, bank


def report(balance=200.0, now=None):
    now = now or int(time.time() * 1000)
    ps = positions(_rows(READS), ct._resolve)
    if not ps:
        print("Okunmuş işlem yok: önce fetch, sonra read.")
        return None
    since = min(p["t"] for p in ps) - 15 * DAY
    since = since // DAY * DAY
    data, funds, missing = {}, {}, set()
    for sym in sorted({p["symbol"] for p in ps}):
        try:
            data[sym], funds[sym] = hourly(sym, since, now), funding(sym, since, now)
        except Exception as e:
            missing.add(sym)
            print("Fiyat verisi yok:", sym, str(e)[:80], flush=True)
    ps = [p for p in ps if p["symbol"] in data]
    for p in ps:
        measure(p, data[p["symbol"]], now)
    if not ps:
        print("Hiçbir coinin fiyat verisi alınamadı.")
        return None
    out = ["Dönem: %d gün, %d pozisyon%s" % ((now - min(p["t"] for p in ps)) // DAY, len(ps),
                                            " (%d coinin verisi yok)" % len(missing) if missing else "")]
    if missing:
        out.append("⚠️ RAPOR EKSİK, sonuç çıkarma: verisi olmayanlar " + ", ".join(ct._short(s) for s in sorted(missing)))
    least = _least()
    out += coverage(_rows(READS), ct._resolve, len(_rows(POSTS)))
    for who in ct.TRADERS:
        mine = [p for p in ps if p["trader"] == who]
        if not mine:
            continue
        lines, bank = describe(who, mine, data, now)
        out += lines + ["", "%.0f USDT ile kopyalasaydın (komisyon, funding, kayma dahil):" % balance,
                        "%-42s %9s %9s %9s %5s   %s" % ("ayar", "sonuç", "en derin", "en kötü", "stop", "ilk yarı / ikinci yarı")]
        usable = sorted(p["t"] for p in mine if "first" in p and not p["late"])
        mid = usable[len(usable) // 2] if usable else now
        rows = [("eski ayar: %10 teminat x 200X, stop %1,5", dict(bank=None, risk=0, far=None, old=True))]
        flat = [dict(p, events=[(t, k, None if k in ("open", "add", "again") else v) for t, k, v in p["events"]]) for p in mine]
        rows.append(("her işlem %%%.0f (likidasyon %gx)" % (100 / (ct.LIQ - 1), ct.LIQ),
                     dict(bank=ct.LIQ - 1, risk=0, far=1.0, typical=1, ps=flat)))
        if bank and who in ct.TYPICAL:
            rows.append(("birebir onların oranı", dict(bank=bank, risk=0, far=1.0, typical=ct.TYPICAL[who])))
        for risk in (0.02, 0.05, 0.10):
            for far in (0.3, 0.5, 1.0, None):
                for b in ([bank, None] if bank else [None]):
                    rows.append(("%s, işlem başı %%%g, stop yoksa %s" % (
                        "onların oranı" if b else "hep aynı boyut", risk * 100, "%%%g" % (far * 100) if far else "stopsuz"),
                        dict(bank=b, risk=risk, far=far)))
        whole = mine
        for name, kw in rows:
            mine = kw.pop("ps", whole)
            r = simulate(mine, data, funds, now, balance, least=least, **kw)
            if not r:
                continue
            a = simulate([p for p in mine if p["t"] < mid], data, funds, now, balance, least=least, **kw)
            b = simulate(mine, data, funds, now, balance, start=mid, least=least, **kw)
            out.append("%-42s %9.1f %9s %9.1f %5d   %s / %s" % (
                name, r["end"], _pc(r["fall"]), r["worst"], r["stops"],
                "%.0f" % a["end"] if a else "-", "%.0f" % b["end"] if b else "-"))
        n = sum(1 for p in mine if p["closed"] or p.get("hit"))
        if n < MIN_CLOSED:
            out.append("⚠️ Sadece %d kapanmış işlem var: bu tablo şans olabilir." % n)
    singles = legs(ps)
    for p in singles:
        measure(p, data[p["symbol"]], now)
    out += ["", "Not: paylaşmadıkları ve sildikleri işlemler burada yok, gerçek sonuç daha kötü olabilir. İki yarıda da",
            "artıda olmayan bir ayar güvenilir değildir."] + listing(singles)
    text = "\n".join(out)
    with open(_path(REPORT), "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print(text)
    return text


def main(argv):
    what = argv[0] if argv else ""
    if what == "fetch":
        fetch(int(argv[1]) if len(argv) > 1 else 180)
    elif what == "read":
        read(int(argv[1]) if len(argv) > 1 else READ_MAX)
    elif what == "reread":
        if os.path.exists(_path(READS)):
            os.replace(_path(READS), _path("reads_old.jsonl"))
        read(int(argv[1]) if len(argv) > 1 else READ_MAX)
    elif what == "report":
        report(float(argv[1]) if len(argv) > 1 else 200.0)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
