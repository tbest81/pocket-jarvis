"""His own BingX perpetual-futures account, read with a read-only key (orders: only autotrade, with its own key).

Tools: live contract data, the account status (positions, P&L, TP/SL, liquidation, balance, recent closes),
risk/position-size math. Background: watches positions every 2 s and tells him on WhatsApp when one closes
(take profit, stop loss, liquidation or manual) with the result. A position only counts as closed after it
is missing from 3 snapshots in a row, so a momentary empty answer from BingX never fakes a close.
"""
import collections
import hashlib
import hmac
import http.client
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from decimal import Decimal

from .. import config, storage
from ..claims import claim, live
from ..log import log

STATE = "bx_state.json"
TZ = config.TZ
POLL = 2           # seconds between position checks
SLOW = 5            # the same after BingX refused us for asking too often
CONFIRM = 3        # snapshots a position must be missing from before it counts as closed
_lock = threading.Lock()


class _V4Conn(http.client.HTTPSConnection):
    def connect(self):
        addr = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        sock = socket.create_connection(addr, self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _V4Handler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_V4Conn, req, context=self._context)


_OPENER = urllib.request.build_opener(_V4Handler())

BASE = "https://open-api.bingx.com"
KEY_FILE = config.secret_path("bingx.json")


def _creds():
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            d = json.load(f)
        k = str(d.get("key", "")).strip()
        s = str(d.get("secret", "")).strip()
        return (k, s) if k and s else ("", "")
    except Exception:
        return ("", "")


def _num(x):
    try:
        return float(str(x).replace("%", ""))
    except Exception:
        return 0.0


def _p(x):
    if x >= 100:
        return "%.2f" % x
    if x >= 1:
        return "%.4f" % x
    return format(Decimal("%.6g" % x), "f")                   # never as 7e-05


def _usd(x):
    if x >= 1e9:
        return "%.2fB" % (x / 1e9)
    if x >= 1e6:
        return "%.1fM" % (x / 1e6)
    return "%.0f" % x


def _sym(s):
    t = re.sub(r"[^A-Za-z0-9]", "", str(s)).upper()
    if t.endswith("USDT") and len(t) > 4:
        t = t[:-4]
    return t + "-USDT"


def _first(d):
    if isinstance(d, list):
        return d[0] if d else {}
    return d if isinstance(d, dict) else {}


# BingX lets an account ask each address so many times a second (5 for most); one more and that address is shut for five minutes ("100410
# Account rate limit exceeded. Please retry after ..."). Both keys share that. 28 Dec: twice. 30 Dec: more than once in an hour, since the
# fourth position: the watcher and autotrade._sync() each read the stops of all positions one after the other, and when both did it in the
# same second there were eight questions for the stops. So the calls wait for their turn: half of what is allowed, because two such
# halves can still arrive within one of BingX's seconds.
PER_SECOND = {"/openApi/swap/v2/trade/order": 5, "/openApi/swap/v2/user/positions": 5,             # 10 allowed
              "/openApi/swap/v2/trade/marginType": 1, "/openApi/swap/v1/positionSide/dual": 1}     # 2 allowed
_turns, _turn_lock = {}, threading.Lock()       # address -> when it was asked, the calls that are still waiting included
_busy = [0.0]                                   # BingX answers this account again from this time on
_refused = collections.deque(maxlen=20)         # when it cut us off
_asked = collections.deque(maxlen=3000)         # times of the account calls, for the health report


def wait_turn(path):
    """Waits until this address may be asked again."""
    with _turn_lock:
        times, now = _turns.setdefault(path, collections.deque(maxlen=10)), time.time()
        most = PER_SECOND.get(path, 2)
        at = max(now, times[-most] + 1.05) if len(times) >= most else now
        at = at if at - now < 30 else now       # the clock was set back
        times.append(at)
    if at > now:
        time.sleep(at - now)


def busy_for():
    """Seconds until BingX answers account calls again; 0 = now."""
    return max(0.0, _busy[0] - time.time())


def busy_words():
    s = busy_for()
    return "%d sn" % (s + 1) if s < 90 else "%d dk" % (s / 60 + 0.5)


def _pace():
    """Seconds between two looks at the positions. The real limit is not known: after a refusal it is slower for 6 hours."""
    return SLOW if _refused and time.time() - _refused[-1] < 6 * 3600 else POLL


def note_refusal(code, msg, path=""):
    if str(code) != "100410":
        return
    now, m = time.time(), re.search(r"\b1\d{12}\b", str(msg))
    until = min(max(int(m.group()) / 1000 if m else now + 30, now + 1), now + 600)
    if not busy_for():
        _refused.append(now)
        log("bingx", "asked too often (%s): BingX answers again in %d s (%d account calls in the last 5 min)" % (
            path.rsplit("/", 1)[-1], until - now, asked()))
    _busy[0] = max(_busy[0], until)


def asked(seconds=300):
    now = time.time()
    return sum(now - t < seconds for t in list(_asked))


def _get(path, params=None, signed=False):
    p = dict(params or {})
    headers = {"User-Agent": "jarvis"}
    secret = ""
    if signed:
        k, secret = _creds()
        if not k:
            raise RuntimeError("no_key")
        if busy_for():                          # asking again now would not be answered
            raise RuntimeError("BingX error 100410: asked too often, it answers again in %d s" % (busy_for() + 1))
        wait_turn(path)
        _asked.append(time.time())
        p["timestamp"] = str(int(time.time() * 1000))
        p["recvWindow"] = "10000"
        headers["X-BX-APIKEY"] = k
    qs = "&".join("%s=%s" % (a, urllib.parse.quote(str(p[a]), safe="")) for a in sorted(p))
    if signed:
        sig = hmac.new(secret.encode("utf-8"), qs.encode("utf-8"), hashlib.sha256).hexdigest()
        qs += "&signature=" + sig
    url = BASE + path + ("?" + qs if qs else "")
    req = urllib.request.Request(url, headers=headers)
    try:
        with _OPENER.open(req, timeout=15) as r:
            body = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
    try:
        j = json.loads(body)
    except Exception:
        raise RuntimeError("unreadable reply: " + body[:100])
    if isinstance(j, dict) and str(j.get("code", "0")) != "0":
        if signed:
            note_refusal(j.get("code"), j.get("msg"), path)
        raise RuntimeError("BingX error %s: %s" % (j.get("code"), str(j.get("msg"))[:120]))
    return j.get("data") if isinstance(j, dict) else j


def _find_balance(d):
    if isinstance(d, dict) and isinstance(d.get("balance"), dict):
        return d["balance"]
    if isinstance(d, dict) and ("equity" in d or "availableMargin" in d):
        return d
    if isinstance(d, dict) and isinstance(d.get("balances"), list):
        d = d["balances"]
    if isinstance(d, list):
        for coin in ("USDT", "USDC"):                                # his contracts are in USDT, whatever stands first
            for x in d:
                if isinstance(x, dict) and str(x.get("asset", "")).upper() == coin:
                    return x
        for x in d:
            if isinstance(x, dict):
                return x
    return {}


def _balance():
    last = None
    for path in ("/openApi/swap/v3/user/balance", "/openApi/swap/v2/user/balance"):
        try:
            b = _find_balance(_get(path, signed=True))
            if b:
                return b
        except RuntimeError as e:
            if str(e) == "no_key":
                raise
            last = e
    if last:
        raise last
    return {}


def side_of(p):
    """"long" or "short" for a position of BingX's list: it names the direction, or (one-way mode) only the sign of the amount tells."""
    side = str(p.get("positionSide", "")).lower()
    return side if side in ("long", "short") else "long" if _num(p.get("positionAmt")) > 0 else "short"


def _numbers(p, ask=True):
    """One position in numbers; the mark price and the margin are worked out when BingX leaves them out. ask=False: without a question to
    BingX, for the laptop screen, which looks every second."""
    amt, mark, lev = abs(_num(p.get("positionAmt"))), _num(p.get("markPrice")), _num(p.get("leverage"))
    if not mark and ask:
        try:
            mark = _num(_first(_get("/openApi/swap/v2/quote/premiumIndex", {"symbol": p.get("symbol")})).get("markPrice"))
        except Exception:
            mark = 0.0
    return {"symbol": p.get("symbol", "?"), "side": side_of(p).upper(), "amt": amt, "mark": mark, "lev": lev,
            "entry": _num(p.get("avgPrice")) or _num(p.get("entryPrice")), "upnl": _num(p.get("unrealizedProfit")),
            "liq": _num(p.get("liquidationPrice")),
            "margin": _num(p.get("initialMargin")) or _num(p.get("margin")) or (amt * mark / lev if lev else 0.0)}


def _positions():
    d = _get("/openApi/swap/v2/user/positions", signed=True)
    if isinstance(d, dict):
        d = d.get("positions") or []
    got = [p for p in (d or []) if isinstance(p, dict) and abs(_num(p.get("positionAmt"))) > 0]
    _last["positions"] = (time.time(), got)
    return got


_last = {}                                      # what the watcher read last, so that the screen need not ask again
SCREEN_BALANCE = 10                             # seconds the balance on the screen may be old
STOP_AGE = 30                                   # seconds after which the stop of an unchanged position is read again
_levels = {}                                    # "SYM|SIDE" -> (when, amount, (take profit, stop loss))


def _recent(name, age, read):
    t, v = _last.get(name, (0, None))
    if time.time() - t > age:
        v = read()
        _last[name] = (time.time(), v)
    return v


def _levels_of(sym, side, amt):
    """The stop and target of a position for the watcher, which looks every 2 seconds: read when it is new or has changed,
    else every 30 seconds (10 without a stop). None = could not be read and nothing is known."""
    key = "%s|%s" % (sym, side)
    t, was, got = _levels.get(key, (0, None, None))
    if was != amt or time.time() - t > (STOP_AGE if got and got[1] else 10):
        new = _tpsl(sym)
        if new is not None:
            got = new
            _levels[key] = (time.time(), amt, got)
    return got


def _just_seen(sym, side, amt):
    """The stop and target the watcher read in the last half minute, when there is a stop; asking for each position again cost seconds."""
    t, was, got = _levels.get("%s|%s" % (sym, side), (0, None, None))
    return got if got and got[1] and was == amt and time.time() - t <= STOP_AGE else None


def _tpsl_sure(sym):
    """_tpsl for an answer to him. Without a stop it looks twice: BingX answers empty for a moment now and then, and "no stop"
    must be true when he hears it."""
    got = _tpsl(sym)
    if got and not got[1]:
        time.sleep(0.5)
        got = _tpsl(sym) or got
    return got


def _tpsl(sym):
    """(take profit, stop loss) from the orders on BingX, 0 = none; None = could not be read."""
    tp = sl = 0.0
    try:
        d = _get("/openApi/swap/v2/trade/openOrders", {"symbol": sym}, signed=True)
        orders = d.get("orders", []) if isinstance(d, dict) else (d or [])
        for o in orders:
            typ = str(o.get("type", "")).upper()
            px = _num(o.get("stopPrice")) or _num(o.get("price"))
            if "TAKE_PROFIT" in typ:
                tp = px
            elif "STOP" in typ:
                sl = px
    except Exception:
        return None
    return tp, sl


def bingx_market(symbol: str) -> str:
    """Live data for one BingX perpetual futures contract: last and mark price, 24h change, 24h range, volume
    and funding rate. Use when the user asks about a BingX price or market, or before discussing a trade. Coin
    names look like BTC, ETH, SOL."""
    sym = _sym(symbol)
    try:
        t = _first(_get("/openApi/swap/v2/quote/ticker", {"symbol": sym}))
        pi = _first(_get("/openApi/swap/v2/quote/premiumIndex", {"symbol": sym}))
    except Exception as e:
        return "BingX data is not available right now: " + str(e)[:150]
    last = _num(t.get("lastPrice"))
    if not last:
        return "I found no BingX perpetual named %s." % sym
    mark = _num(pi.get("markPrice")) or last
    out = "%s perpetual on BingX: last price %s, mark price %s, 24h change %+.2f%%, 24h range %s to %s" % (
        sym, _p(last), _p(mark), _num(t.get("priceChangePercent")), _p(_num(t.get("lowPrice"))), _p(_num(t.get("highPrice"))))
    vol = _num(t.get("quoteVolume"))
    if vol:
        out += ", 24h volume about %s USDT" % _usd(vol)
    fr = pi.get("lastFundingRate")
    if fr not in (None, ""):
        out += ", funding rate %+.4f%% per funding interval (usually every 8 hours, positive means longs pay shorts)" % (_num(fr) * 100)
    return out + ". Live data."


def bingx_trade_status() -> str:
    """Status of the user's own BingX perpetual futures account: open positions with profit or loss in dollars
    and percent, the exchange's own liquidation price, take profit and stop loss levels, and the balance in
    USDT. Also lists positions that closed in the last 24 hours. Use it first in the morning briefing and
    whenever he asks about his BingX trades, positions, profit or balance."""
    k, _ = _creds()
    if not k:
        return "No BingX API key is saved on the server yet."
    try:
        bal = _recent("balance", SCREEN_BALANCE, _balance)    # the watcher and the laptop screen have just read them
        pos = _recent("positions", POLL + 1, _positions)
    except Exception as e:
        return "BingX account data is not available right now: " + str(e)[:150]
    lines = []
    from . import autotrade                           # it imports this module
    mine = autotrade.held()
    for p in pos:
        n = _numbers(p)
        sym, side, entry, mark, liq = (n[k] for k in ("symbol", "side", "entry", "mark", "liq"))
        move = ((mark / entry - 1) * 100 * (1 if side == "LONG" else -1)) if entry and mark else 0.0
        roe = n["upnl"] / n["margin"] * 100 if n["margin"] else 0.0
        liq_txt = "none"
        if liq > 0:
            liq_txt = _p(liq) + ((" (%.1f%% from the current price)" % (abs(liq - mark) / mark * 100)) if mark else "")
        tpsl = _just_seen(sym, side, n["amt"]) or _tpsl_sure(sym)
        if tpsl is None:
            tps = ", take profit and stop loss could not be read just now (that does NOT mean there is no stop: say you could not check)"
        else:
            tps = ", take profit %s, stop loss %s" % (_p(tpsl[0]) if tpsl[0] else "not set", _p(tpsl[1]) if tpsl[1] else "not set")
        lines.append(
            "%s %s (%s): entry %s, now %s (%+.2f%% price move), unrealized %+.2f USDT "
            "(%+.1f%% on margin), leverage %gx %s, liquidation %s%s."
            % (sym, side.lower(), "opened by you as a copy" if "%s|%s" % (sym, side.lower()) in mine else
               "opened by him by hand, NOT by you", _p(entry), _p(mark), move, n["upnl"], roe, n["lev"],
               "isolated" if str(p.get("isolated", "")).lower() == "true" else "cross", liq_txt, tps))
    if not lines:
        lines.append("No open positions.")
    if bal:
        eq = _num(bal.get("equity")) or _num(bal.get("balance"))
        lines.append("Balance: equity %.2f USDT, available margin %.2f USDT, unrealized %+.2f USDT. Live data."
                     % (eq, _num(bal.get("availableMargin")), _num(bal.get("unrealizedProfit"))))
    else:
        lines.append("I could not read the balance.")
    cutoff = (time.time() - 24 * 3600) * 1000
    for r in _read_state().get("last_closed", []):
        if r.get("ts", 0) >= cutoff:
            when = datetime.fromtimestamp(r["ts"] / 1000, TZ).strftime("%d %b %H:%M")
            lines.append("Closed %s: %s %s, entry %s, exit about %s (%+.2f%% move), result %+.2f USDT after fees "
                         "(%+.1f%% on margin), %s." % (when, r["symbol"], r["side"], _p(r["entry"]), _p(r["exit"]),
                                                       r["move"], r["net"], r["roe"],
                                                       _HOW_SHORT.get(r.get("how"), "closed manually or by another trigger")))
    return "\n".join(lines)


def bingx_risk(balance: float, entry: float, stop: float, leverage: float = 3, risk_percent: float = 2,
               take_profit: float = 0, fee_percent: float = 0.05, maintenance_percent: float = 1.0) -> str:
    """Position sizing and risk math for a leveraged BingX perpetual trade, with fees included. It is a long if
    the stop is below the entry and a short if above. Use it for any position size, margin, fee, liquidation or
    reward to risk number instead of calculating yourself. Say that the liquidation price is an estimate (the
    exchange shows the real one) and that this is not financial advice. Use only when the user asks about sizing
    or risk."""
    try:
        balance, entry, stop = float(balance), float(entry), float(stop)
        lev, rp = float(leverage), float(risk_percent)
        tp = float(take_profit or 0)
        fee = float(fee_percent) / 100.0
        mm = float(maintenance_percent) / 100.0
    except Exception:
        return "I need numbers for balance, entry, stop, leverage and risk percent."
    if min(balance, entry, stop, lev, rp) <= 0 or entry == stop or fee < 0 or mm < 0:
        return "Balance, entry, stop, leverage and risk percent must be positive, and the stop must differ from the entry."
    if 1.0 / lev <= mm:
        return "At %.1fx with %.2f%% maintenance margin the position would be liquidated right away. Lower the leverage." % (lev, mm * 100)
    is_long = stop < entry
    dist = abs(entry - stop) / entry
    risk_usd = balance * rp / 100.0
    notional = risk_usd / (dist + 2 * fee)
    note = ""
    if notional / lev > balance:
        notional = balance * lev
        note = " The size is capped by your balance, so the real risk is lower than requested."
    margin = notional / lev
    fees = notional * 2 * fee
    loss = notional * dist + fees
    liq = entry * (1 - 1.0 / lev + mm) if is_long else entry * (1 + 1.0 / lev - mm)
    liq_dist = abs(liq - entry) / entry
    warn = ""
    if liq_dist <= dist:
        warn = (" WARNING: the estimated liquidation price is at or beyond your stop, "
                "so liquidation would come before the stop. Lower the leverage.")
    elif liq_dist < dist * 1.5:
        warn = (" Warning: liquidation is only %.1f%% from entry versus a stop %.1f%% away, which is too tight with "
                "slippage. Consider lower leverage." % (liq_dist * 100, dist * 100))
    out = ("%s: entry %s, stop %s (%.2f%% away). Position about %.2f USDT (%s units), margin about %.2f USDT at %.1fx, "
           "fees about %.2f USDT for entry and exit at %.3f%% each. "
           "Loss at the stop including fees: about %.2f USDT (%.1f%% of your balance). "
           "Estimated liquidation %s (%.1f%% from entry, assuming %.2f%% maintenance margin).%s%s"
           % ("Long" if is_long else "Short", _p(entry), _p(stop), dist * 100, notional, "%.6g" % (notional / entry),
              margin, lev, fees, fee * 100, loss, loss / balance * 100, _p(liq), liq_dist * 100, mm * 100, note, warn))
    if tp > 0:
        if (is_long and tp <= entry) or ((not is_long) and tp >= entry):
            out += " The take profit is on the wrong side of the entry."
        else:
            gain = notional * abs(tp - entry) / entry - fees
            if gain <= 0:
                out += " The take profit does not even cover the fees."
            else:
                out += (" At the take profit %s: net gain about %.2f USDT after fees, reward to risk %.2f, "
                        "and you must win at least %.0f%% of such trades to break even." % (
                    _p(tp), gain, gain / loss, loss / (gain + loss) * 100))
    return out + " Funding is not included. Not financial advice."



_HOW = {"take profit": "your take profit was hit", "stop loss": "your stop loss was hit", "liquidated": "you were LIQUIDATED",
        "me": "I closed it myself, my message about it says why"}
_HOW_SHORT = {"take profit": "take profit hit", "stop loss": "stop loss hit", "liquidated": "liquidated",
              "me": "closed by you (the copy trading)"}


def _read_state():
    return storage.load(STATE, {})


def _write_state(d):
    storage.save(STATE, d)


def _snapshot():
    out = {}
    for p in _positions():
        n = _numbers(p)
        levels = _levels_of(n["symbol"], n["side"], n["amt"])
        tp, sl = levels or (0.0, 0.0)
        out["%s|%s" % (n["symbol"], n["side"])] = dict(n, tp=tp, sl=sl, unread=levels is None)
    for key in set(_levels) - set(out):
        _levels.pop(key)                            # opened again with the same amount, it is a new position
    return out


AGAIN = (60, 300, 1800)          # seconds after a close at which its result is read again
_wait = {}                       # ts of a close -> not asked again before this time
OFF = 0.02                       # USDT: a smaller difference is not worth a message


def _income(sym, start_ms, end_ms=None):
    try:
        d = _get("/openApi/swap/v2/user/income", {
            "symbol": sym, "startTime": int(start_ms),
            "endTime": int(end_ms or time.time() * 1000 + 60000), "limit": 100}, signed=True)
    except Exception:
        return None
    rows = d if isinstance(d, list) else (d.get("data", []) if isinstance(d, dict) else [])
    pnl = fee = fund = 0.0
    liq = False
    for r in rows or []:
        t = str(r.get("incomeType", "")).upper()
        v = _num(r.get("income"))
        if t == "REALIZED_PNL":
            pnl += v
        elif t == "TRADING_FEE":
            fee += v
        elif t == "FUNDING_FEE":
            fund += v
        elif t == "INSURANCE_CLEAR":
            liq = True
    return {"pnl": pnl, "fee": fee, "fund": fund, "liq": liq, "n": len(rows or [])}


def _close_record(prev, inc):
    entry, amt = prev["entry"], prev["amt"]
    is_long = prev["side"] == "LONG"
    if inc and inc["n"]:
        pnl, fee, fund, known = inc["pnl"], inc["fee"], inc["fund"], True
        if amt:
            exit_px = entry + pnl / amt if is_long else entry - pnl / amt
        else:
            exit_px = prev["mark"]
    else:
        pnl, fee, fund, known = prev["upnl"], 0.0, 0.0, False
        exit_px = prev["mark"]
    how = ""
    if inc and inc.get("liq"):
        how = "liquidated"
    else:
        for name, lvl, up in (("take profit", prev["tp"], is_long), ("stop loss", prev["sl"], not is_long)):
            past = (exit_px / lvl - 1) * (1 if up else -1) if lvl and exit_px else -1      # > 0: beyond it. 28 Dec: a stop
            if past > -0.01:                                      # that slipped 1.3% was called "closed by hand"
                how = name
        if not how and prev["liq"] and exit_px and abs(exit_px / prev["liq"] - 1) < 0.01:
            how = "liquidated"
    move = ((exit_px / entry - 1) * 100 * (1 if is_long else -1)) if entry and exit_px else 0.0
    net = pnl + fee + fund
    roe = net / prev["margin"] * 100 if prev["margin"] else 0.0
    return {"symbol": prev["symbol"], "side": prev["side"].lower(), "entry": entry, "exit": exit_px,
            "move": move, "net": net, "fee": fee, "fund": fund, "roe": roe, "how": how,
            "known": known, "ts": int(time.time() * 1000), "reads": 0,
            "prev": {k: prev[k] for k in ("symbol", "side", "entry", "amt", "mark", "margin", "upnl", "tp", "sl", "liq")}}


def closed_since(sym, side, t):
    """The newest close of his position in this coin after t (seconds): {"how", "net", "ts" ...}, or None."""
    return next((r for r in reversed(_read_state().get("last_closed", [])) if r.get("symbol") == sym and r.get("side") == side and
                 r.get("ts", 0) / 1000 > t), None)


def last_closed(days=7):
    """His closed positions of the last days, newest first."""
    since = (time.time() - days * 86400) * 1000
    return [r for r in reversed(_read_state().get("last_closed", [])) if r.get("ts", 0) > since]


def _close_text(r, eq):
    how = _HOW.get(r["how"], "it was closed (manually, or by a trigger I could not identify)")
    est = "" if r["known"] else " (estimate, I could not read the closing trade yet)"
    s = ("Sir, your %s %s on BingX is closed: %s.\nEntry %s, exit about %s (%+.2f%% price move).\n"
         "Result: %+.2f USDT after fees and funding (%+.1f%% on margin)%s. Fees %+.3f, funding %+.3f USDT.\n"
         % (r["symbol"], r["side"], how, _p(r["entry"]), _p(r["exit"]), r["move"], r["net"], r["roe"], est, r["fee"], r["fund"]))
    if eq is not None:
        s += "Balance now: %.2f USDT." % eq
    return config.URGENT + s                        # he wants every BingX event to ring, good or bad


def _open_text(p):
    lev = (" at %gx" % p["lev"]) if p.get("lev") else ""
    tp = ("take profit %s" % _p(p["tp"])) if p.get("tp") else "no take profit"
    sl = ("stop loss %s" % _p(p["sl"])) if p.get("sl") else "stop loss not read yet" if p.get("unread") else "NO STOP LOSS"
    liq = (", liquidation at %s" % _p(p["liq"])) if p.get("liq") else ""
    return (config.URGENT + "Sir, a %s %s opened on BingX%s: entry %s, margin %.2f USDT. %s, %s%s."
            % (p["symbol"], p["side"].lower(), lev, _p(p["entry"]), p["margin"], tp, sl, liq))


def _cycle(notify):
    from . import autotrade                           # it imports this module
    snap = _snapshot()
    with _lock:
        state = _read_state()
        now_ms = int(time.time() * 1000)
        if "positions" not in state:
            _write_state({"positions": snap, "ts": now_ms, "last_closed": []})
            return
        prev = state.get("positions", {})
        missing = state.get("missing", {})
        closed = []
        for k in prev:
            if k in snap:
                missing.pop(k, None)
            else:
                missing[k] = missing.get(k, 0) + 1
                if missing[k] >= CONFIRM:
                    closed.append(k)
        newpos = dict(snap)
        for k in prev:                       # not confirmed closed yet: keep remembering it
            if k not in snap and k not in closed:
                newpos[k] = prev[k]
        for k in snap:
            if k not in prev:
                try:
                    notify(_open_text(snap[k]))
                except Exception as e:
                    print("bx notify failed:", str(e)[:100], flush=True)
                    newpos.pop(k)                    # not remembered, so it is announced on the next check
        last_closed = state.get("last_closed", [])
        ts = now_ms
        for k in closed:
            p = prev[k]
            since = state.get("ts", now_ms) - 180000
            rec = dict(_close_record(p, _income(p["symbol"], since)), since=since)
            if rec["how"] != "liquidated" and autotrade.closed_by_me(p["symbol"], p["side"].lower(), since / 1000):
                rec["how"] = "me"                             # until 30 Dec: "manually, or by a trigger I could not identify"
            try:
                b = _balance()
                eq = _num(b.get("equity")) or _num(b.get("balance"))
            except Exception:
                eq = None
            try:
                notify(_close_text(rec, eq))
            except Exception as e:
                print("bx notify failed:", str(e)[:100], flush=True)
                newpos[k] = p
                ts = state.get("ts", now_ms)
                continue
            last_closed.append(rec)
            missing.pop(k, None)
        _write_state({"positions": newpos, "ts": ts, "last_closed": last_closed[-30:], "missing": missing})


def _again(notify):
    """BingX books the closing trade a little later than the position is gone. 28 Dec: FRAX was reported as -2.39 USDT, the
    last price seen; the stop had slipped and it was -3.58. The result is read again, and he is told when it differs."""
    now = time.time()
    for r in _read_state().get("last_closed", []):
        n = r.get("reads", 0)
        if n >= len(AGAIN) or now - r["ts"] / 1000 < AGAIN[n] or now < _wait.get(r["ts"], 0):
            continue
        since = r.get("since", r["ts"] - 180000)
        inc = _income(r["symbol"], since, r["ts"] + 5000)
        if inc is None and now - r["ts"] / 1000 < 86400:
            _wait[r["ts"]] = now + 60                             # BingX did not answer: asked again in a minute
            continue
        new = dict(r, reads=sum(now - r["ts"] / 1000 >= s for s in AGAIN))
        if inc and inc["n"]:
            if r.get("prev"):
                new.update({k: v for k, v in _close_record(r["prev"], inc).items() if k not in ("ts", "reads", "prev")
                            and not (k == "how" and r.get("how") == "me")})
            else:                                                 # stored before this was kept: only the result can be mended
                new.update(net=inc["pnl"] + inc["fee"] + inc["fund"], fee=inc["fee"], fund=inc["fund"], known=True)
        with _lock:
            st = _read_state()
            st["last_closed"] = [new if (x["symbol"], x["side"], x["ts"]) == (r["symbol"], r["side"], r["ts"]) else x
                                 for x in st.get("last_closed", [])]
            _write_state(st)
        if abs(new["net"] - r["net"]) >= OFF:
            notify("Sir, the exact result of your %s %s that closed on %s is in: %+.2f USDT after fees and funding, not %+.2f.%s" % (
                r["symbol"], r["side"], datetime.fromtimestamp(r["ts"] / 1000, TZ).strftime("%d %b at %H:%M"), new["net"], r["net"],
                " Reason: %s." % _HOW[new["how"]] if new.get("how") in _HOW else ""))


def _loop(ctx):
    time.sleep(10)
    while True:
        try:
            if _creds()[0] and not busy_for():
                _cycle(getattr(ctx, "sure", ctx.notify))
                _again(getattr(ctx, "sure", ctx.notify))
                _recent("balance", 300, _balance)         # kept for a trade that is told while BingX does not answer
        except Exception as e:
            log("bingx", "monitor error:", str(e)[:150])
        time.sleep(_pace())


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="bingx").start()




def _status():
    """HUD BingX card: equity, available margin and every open position."""
    if not _creds()[0]:
        return None
    try:
        bal, pos = _recent("balance", SCREEN_BALANCE, _balance), _recent("positions", SLOW + 3, _positions)
    except Exception:
        return None
    positions = [{"symbol": n["symbol"], "side": n["side"], "leverage": int(n["lev"]), "pnl": round(n["upnl"], 2),
                  "pnl_pct": round(n["upnl"] / n["margin"] * 100, 1) if n["margin"] else 0.0}
                 for n in (_numbers(p, ask=False) for p in pos)]
    return {"balance": round(_num(bal.get("availableMargin")), 2),
            "equity": round(_num(bal.get("equity")) or _num(bal.get("balance")), 2),
            "positions": positions}


_status_cache = {"t": 0.0, "v": None}


def status():
    if time.time() - _status_cache["t"] > 3:
        new = _status()
        if new is None and busy_for() and _status_cache["v"]:
            return _status_cache["v"]                   # cut off for some minutes: the last numbers are better than none
        _status_cache["v"], _status_cache["t"] = new, time.time()
    return _status_cache["v"]


TOOLS = [bingx_market, bingx_trade_status, bingx_risk]
STATUS = {"bingx": status}
RULE = ("BINGX: these tools only read; copied trades are opened by your own code (see COPY TRADES). For his account, positions, profit "
        "or balance call bingx_trade_status; for sizing or liquidation maths call bingx_risk instead of calculating. "
        "Never state his stop loss, take profit, entry or leverage from the conversation or a plan you proposed: what "
        "he actually did is only what bingx_trade_status shows now. If it shows no stop loss, say so plainly first. "
        "You cannot watch the market for an entry; never promise to tell him when to enter. Offer a price alert "
        "(set_price_alert) at a level he picks instead.")
# 19 Dec: the model told him "you opened it with a stop loss at 45,000, as we discussed" while the position had none
CLAIMS = [claim(r"stop[- ]?loss|take[- ]?profit|SL|TP|positions?|longs?|shorts?|liquidation|margin|leverage|entry",
                {"bingx_trade_status", "copy_trades", "recent_alerts"})]
LIVE = live(r"\b(?:balance|positions?|my trades?|pnl|profit|bakiye|pozisyon\w*|equity)\b")
_HIS = re.compile(r"\b(?:trades?|stop(?:s|u\w*|lar\w*)?|[iİıI][sşSŞ]lem\w*|liq\w*|likit\w*|bakiye\w*)\b", re.I)


def _about_his_trades(text):
    """Does this question need his account: a word for it, or a coin he holds?"""
    from .. import spoken
    held = [p.get("symbol", "") for p in _last.get("positions", (0, []))[1] or []]
    return bool(_creds()[0]) and bool(LIVE.search(text) or _HIS.search(text) or spoken._coins(text, held))


AHEAD = [(_about_his_trades, bingx_trade_status)]
