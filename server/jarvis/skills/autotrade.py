"""Opens and closes the copied trades on his BingX account by itself (his decision, 24 Dec 2026).

copytrade reads a post and works out the plan (coin, side, the traders' leverage, the stop, the target); this module
places it. Only code places orders: the model has no tool for it, and a WhatsApp command of his own switches it.

  off   nothing is placed (the default)
  dry   every check runs and the order goes to BingX's TEST endpoint: nothing is opened, nothing is changed
  live  real orders

The safeguards, all here in code:
- a separate key (secrets/bingx_trade.json) with trading rights only; the read key stays read-only
- the quantity comes from his live balance and copytrade's weight (their size as a share of their account), never from
  the model; one coin with its additions stays under the weight's cap, and an order larger than planned (+2%) is not
  sent; the position is read back after the fill and anything above that is closed again
- all open copies together may cost at most OPEN_RISK of the balance if every stop is hit (not in "trade birebir",
  where their share is copied as it is), and all positions in the
  account (his own too: cross margin shares one balance) stay under OPEN_SIZE x the balance, far from liquidation
- the stop goes with the entry order; after the fill the stop is looked up on BingX, placed again if missing, and
  if it still is not there the position is closed
- a side (long/short) that nothing else on the post, nor a second model, confirms is not traded (copytrade)
- a misread card, a price already past their stop, or a price that has run more than SLIPPAGE from their entry is
  not traded; at most MAX_ENTRIES entries per coin; a coin he holds himself is not touched
- one clientOrderId per post: the same post read twice cannot open twice; a lost reply is never sent again blindly. Only a job
  that failed before anything was sent is done again (AGAIN), at the price of then
- the entry is a post-only limit order (maker fee); if it is not filled in WAIT seconds it is cancelled and, while the
  price is still within SLIPPAGE of their entry, a market order is sent
- after a partial close a stop over the whole position is put beside the old one, which is too large by then (_fit)
- when they close part of a position, the same share of his is closed; when they close it, his is closed; a close that does not
  go through (BingX down, market shut, server restarted) is kept and tried again until the position is gone
- every half minute the copies are compared with BingX: one that its stop, its target or he himself closed is forgotten, one
  without a stop is reported
- "trade dur" stops everything at once; "trade kapat" closes the positions Jarvis opened and calls off an entry on its way
How it all fits together: docs/copy-trading.md. Messages to him are in Turkish."""
import hashlib
import hmac
import itertools
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from .. import config, storage
from ..log import log
from . import bingx

STATE = "autotrade.json"
KEY_FILE = config.secret_path("bingx_trade.json")
MODES = ("off", "dry", "live")
MAX_ENTRIES = 3            # entries per coin (his choice, 24 Dec)
SLIPPAGE = 0.03            # the price may be this far from their entry
OPEN_RISK = 0.40           # what all open copies may cost together at their stops, share of the balance
OPEN_SIZE = 3.0            # all positions in the account together, times the balance: a stop that fills badly in a
                           # sudden jump must not reach the liquidation price
SLACK = 1.02               # an order may be this much above the planned size (rounding), never more
WAIT = 120                 # seconds a post-only entry may wait to be filled
POLL = 3
AGAIN = (5, 20, 60)        # a job that failed before anything was sent is tried again after so many seconds
GIVE_UP = 600              # seconds (and 10 tries) an interrupted entry is looked after before he is asked to look too
GONE = 4                   # rounds (half a minute each) a copy must be missing on BingX before it counts as closed
DOUBT = 10                 # tries to close a position BingX does not show while its stop is still there
_locks = {}
_seq = itertools.count(1)
_guard = threading.Lock()


class BingXError(RuntimeError):
    """BingX answered and refused. Anything else (timeout, lost connection) is an UNKNOWN outcome."""
    def __init__(self, code, msg):
        super().__init__("BingX %s: %s" % (code, msg))
        self.code = str(code)

    def no_order(self):
        """"There is no such order", and not "busy" or "try again"."""
        return self.code in ("80016", "109404", "109421", "100404") or "not exist" in str(self).lower() or "not found" in str(self).lower()


class Unsure(RuntimeError):
    """BingX's answers do not fit together: look again, he need not know."""


# ---------------------------------------------------------------- the trading key and signed calls
def _creds():
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            d = json.load(f)
        k, s = str(d.get("key", "")).strip(), str(d.get("secret", "")).strip()
        return (k, s) if k and s else ("", "")
    except Exception:
        return ("", "")


def _signed(params, secret):
    """BingX signs the parameters sorted by name and NOT url-encoded; the URL then carries them encoded."""
    raw = "&".join("%s=%s" % (k, params[k]) for k in sorted(params))
    sig = hmac.new(secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    url = "&".join("%s=%s" % (k, urllib.parse.quote(str(params[k]), safe="")) for k in sorted(params))
    return url + "&signature=" + sig


def _call(method, path, params=None):
    """One signed call. Reading is tried again after a network error; an order never is (see _place)."""
    for wait in (1, 2) if method == "GET" else ():
        try:
            return _call_once(method, path, params)
        except BingXError:
            raise
        except Exception as e:
            log("autotrade", "reading again:", path.rsplit("/", 1)[-1], repr(e)[:80])
            time.sleep(wait)
    return _call_once(method, path, params)


def _ask(read, *a):
    """The same for a question of another module: a lost answer is asked for again, reading changes nothing."""
    for wait in (1, 3):
        try:
            return read(*a)
        except Exception as e:
            if bingx.busy_for():
                raise
            log("autotrade", "reading again:", repr(e)[:80])
            time.sleep(wait)
    return read(*a)


def trouble():
    """What BingX says against the trading key, "" when nothing. The key is used only when there is something to do: without this
    question the next trade would be the first to find out that it is no longer taken."""
    try:
        _call("GET", "/openApi/swap/v1/positionSide/dual")
    except BingXError as e:
        return "" if bingx.busy_for() else str(e)
    except Exception as e:                        # no connection: that is told with the account and the prices
        log("autotrade", "key not checked:", repr(e)[:80])
    return ""


def _call_once(method, path, params):
    key, secret = _creds()
    if not key:
        raise BingXError("nokey", "no trading key")
    if method == "GET" and bingx.busy_for():      # an order is tried all the same: perhaps only reading is refused
        raise BingXError("100410", "asked too often, it answers again in %d s" % (bingx.busy_for() + 1))
    bingx.wait_turn(path)
    bingx._asked.append(time.time())
    p = {k: v for k, v in (params or {}).items() if v is not None}
    p["timestamp"] = str(int(time.time() * 1000))
    p["recvWindow"] = "5000"
    req = urllib.request.Request(bingx.BASE + path + "?" + _signed(p, secret), method=method,
                                 headers={"X-BX-APIKEY": key, "User-Agent": "jarvis"})
    try:
        with bingx._OPENER.open(req, timeout=15) as r:
            body = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
    j = json.loads(body)
    if isinstance(j, dict) and str(j.get("code", "0")) != "0":
        bingx.note_refusal(j.get("code"), j.get("msg"), path)
        raise BingXError(j.get("code"), str(j.get("msg"))[:150])
    return j.get("data") if isinstance(j, dict) else j


# ---------------------------------------------------------------- state
def _load():
    st = storage.load(STATE, None) or {}
    if st.get("mode") not in MODES:
        st["mode"] = "off"
    st.setdefault("held", {})              # "SYM|side" -> {"entries", "notional", "trader", "stop", "risk" (USDT at the stop)}
    st.setdefault("done", [])              # clientOrderIds already used
    st.setdefault("pending", {})           # entries sent but not finished: _recover() completes them after a crash
    st.setdefault("begun", {})             # "SYM|side" -> [kind, t]: decided but not sent yet; told when a restart cut it off
    st.setdefault("closing", {})           # "SYM|side" -> {"why", "t", "n" (failed tries), "next", "told"}: _reclose() finishes them
    return st


def _save(st):
    st["done"] = st["done"][-300:]
    storage.save(STATE, st)


def mode():
    return _load()["mode"]


def _lock(sym):
    with _guard:
        return _locks.setdefault(sym, threading.Lock())


# ---------------------------------------------------------------- numbers
def _rule(sym):
    from . import copytrade
    return next((c for c in copytrade._contract_rows() if c.get("symbol") == sym), None)


def _shut(rule):
    return str(rule.get("apiStateOpen", "true")).lower() == "false" or str(rule.get("status", 1)) == "0"


def blocked(sym):
    """BingX lets nobody open this contract through the API (28 Dec: 138 of 1339), only by hand in its app."""
    try:
        rule = _rule(sym)
    except Exception:
        return False                              # the order itself is checked again before it is sent
    return bool(rule) and _shut(rule)


def _fmt(x, places):
    places = max(0, min(int(places), 12))
    return ("%.*f" % (places, x)).rstrip("0").rstrip(".") if places else "%d" % round(x)


def _plain(x):
    """A number as BingX writes it itself. "%.12f" made 8192.200000000001 of 8192.2 (from about 8000 coins on, in every second amount with
    a fraction), which a closing order must not have, and str() writes 0.00007 as 7e-05."""
    s = format(Decimal(repr(round(float(x), 10))), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _step(rule):
    return 10 ** -int(bingx._num(rule.get("quantityPrecision")))


def _qty(notional, price, rule):
    """Coins for a position worth `notional` USDT, rounded DOWN to the contract's step: never more than asked."""
    step = _step(rule)
    q = int(notional / price / step + 1e-9) * step
    return float(_fmt(q, bingx._num(rule.get("quantityPrecision")))) if q > 0 else 0.0


def _px(x, rule):
    places = rule.get("pricePrecision")
    return _fmt(x, 6 if places in (None, "") else int(bingx._num(places)))


def _trigger(kind, px, rule):
    """The stop or the target that goes along with an entry. BingX wants its price as a JSON number; json.dumps writes a small one as
    7e-05."""
    px = _px(px, rule)
    return '{"type":"%s","stopPrice":%s,"workingType":"MARK_PRICE"}' % (kind, px if "." in px else px + ".0")


def _cid(p, n):
    raw = "%s|%s|%s|%s|%s" % (p.get("post", ""), p["symbol"], p["side"], n, p.get("their_entry"))
    return "j" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


_dual = [None, 0.0]                       # can a coin be held long and short side by side (hedge mode)? BingX's last answer, and when


def _hedge():
    """Asked once a minute: BingX allows this question only twice a second, and "all shorts closed" starts ten closes at once. It cannot
    be changed while a position is open."""
    if time.time() - _dual[1] > 60:
        said = (_call("GET", "/openApi/swap/v1/positionSide/dual") or {}).get("dualSidePosition")
        if said is None:
            return bool(_dual[0])
        _dual[:] = str(said).lower() == "true", time.time()
    return _dual[0]


def _all_positions():
    """His positions on BingX. An empty answer is not believed at once: it comes for a moment now and then."""
    ps = _ask(bingx._positions)
    for wait in (1, 2):
        if ps:
            break
        time.sleep(wait)
        ps = _ask(bingx._positions)
    return ps


def _isolated(p):
    return str(p.get("isolated", "")).lower() == "true"


def _mine(ps, sym, side):
    """His position in this coin and direction, or None. A copy is always cross: a voucher of BingX on the same coin is isolated."""
    return min((p for p in ps if p.get("symbol") == sym and bingx.side_of(p) == side and bingx._num(p.get("positionAmt"))),
               key=_isolated, default=None)


def _position(sym, side, ps=None):
    """(amount in coins, mark price) of his position in this coin and direction; (0, 0) when there is none. Of a copy it is known whether
    BingX shows it as isolated: once it is gone, a voucher of his in the same coin is not taken for it (and closed)."""
    ps, copy = _all_positions() if ps is None else ps, _load()["held"].get("%s|%s" % (sym, side), {}).get("isolated")
    p = _mine(ps if copy is None else [p for p in ps if _isolated(p) == copy], sym, side) or {}
    return abs(bingx._num(p.get("positionAmt"))), bingx._num(p.get("markPrice")) or bingx._num(p.get("avgPrice"))


def _upnl(sym, side):
    """The open profit BingX shows for his position, before the closing fee; None when it cannot be read."""
    try:
        shown = (_mine(bingx._positions(), sym, side) or {}).get("unrealizedProfit")
        return None if shown in (None, "") else bingx._num(shown)
    except Exception as e:
        log("autotrade", "profit unreadable:", repr(e)[:80])
    return None


def _guards(sym, side, hedge):
    """The stop and target orders that belong to his position in this direction (never an entry order of his own)."""
    orders = _call("GET", "/openApi/swap/v2/trade/openOrders", {"symbol": sym}) or {}
    orders = orders.get("orders") or [] if isinstance(orders, dict) else orders
    other = ("positionSide", "LONG" if side == "short" else "SHORT") if hedge else ("side", "SELL" if side == "short" else "BUY")
    return [o for o in orders if re.search("STOP|TAKE_PROFIT", str(o.get("type", "")).upper())
            and str(o.get(other[0]) or "").upper() not in (other[1], "BOTH" if hedge else other[1])]


def _is_stop(o):
    typ = str(o.get("type", "")).upper()
    return "STOP" in typ and "TAKE_PROFIT" not in typ and "TRAILING" not in typ


def _protected(sym, side, hedge, amount):
    """True when stop orders on BingX cover the whole position."""
    return _covers(_guards(sym, side, hedge), amount)


def _covers(orders, amount):
    covered = 0.0
    for o in filter(_is_stop, orders):
        if str(o.get("closePosition", "")).lower() == "true":
            return True
        covered += bingx._num(o.get("origQty"))
    return covered >= amount * 0.999


_by_me = {}                                       # "SYM|side" -> when an order of this process closed all of it


def closed_by_me(sym, side, since):
    """Did the bot itself close this position after since? For the notice of bingx.py, which only sees that it is gone."""
    return _by_me.get("%s|%s" % (sym, side), -1) >= since


def _close_all(sym, side, hedge, amount):
    """The order that closes the whole position. (its id or None, why not)"""
    oid, why = _place(_closing(sym, side, hedge, amount))
    if oid or why == "UNKNOWN":
        _by_me["%s|%s" % (sym, side)] = time.time()
    return oid, why


def _closing(sym, side, hedge, qty, price_type="MARKET", stop=None, rule=None):
    """An order that can only make this position smaller."""
    p = {"symbol": sym, "side": "BUY" if side == "short" else "SELL", "type": price_type, "quantity": _plain(qty),
         "positionSide": side.upper() if hedge else "BOTH"}
    if price_type == "MARKET":                    # BingX takes a clientOrderId only on market and limit orders
        p["clientOrderId"] = "jc%d_%d" % (time.time() * 1000, next(_seq))       # unique even within one ms
    if not hedge:
        p["reduceOnly"] = "true"
    if stop is not None:
        p.update({"stopPrice": _px(stop, rule), "workingType": "MARK_PRICE"})
    return p


# ---------------------------------------------------------------- opening
def _gate(p, st, eq, rule, ps, hedge):
    """(coins, None) when this plan can be traded now, else (0, why not). ps: his positions on BingX."""
    sym, side = p["symbol"], p["side"]
    key = "%s|%s" % (sym, side)
    held, away = st["held"].get(key), abs(p["price"] / p["their_entry"] - 1) if p.get("their_entry") else 0.0
    want = _want(p, eq, held) if p.get("stop") else 0.0
    risk = want * abs(p["stop"] - p["price"]) / p["price"] if p.get("stop") else 0.0
    for why, stop in (
            ("kartı tam okuyamadım", p.get("misread")),
            ("yönünden (long/short) emin olamadım, Telegram'dan bak", p.get("doubt")),
            ("stop yok ya da fiyat onların stopunu geçmiş", not p.get("stop")),
            ("BingX bu kontratta API ile pozisyon açtırmıyor", not rule or _shut(rule)),
            ("bu coinde %s'nun işlemini taşıyorum" % (held or {}).get("trader"),
             held and p.get("trader") and held.get("trader") not in (p["trader"], None, "?")),
            ("önceki pozisyonu kapatmaya çalışıyorum, daha kapanmadı", held and key in st["closing"]),
            ("bu işlemi zaten açtım", held and p["kind"] == "open"),
            ("ilk girişi ben açmamıştım", not held and p["kind"] == "add"),
            ("bu coinde %d giriş sınırı doldu" % MAX_ENTRIES, held and held["entries"] >= MAX_ENTRIES),
            ("fiyat onların girişinden %%%.1f uzaklaşmış" % (away * 100), (p["kind"] == "open" or p.get("again")) and away > SLIPPAGE),
            ("bakiye 0", eq <= 0),
            ("bu coinde senin kendi pozisyonun var, ona dokunmam", not held and _mine(ps, sym, side)),
            ("bu coinde ters yönde pozisyonun var", not hedge and _mine(ps, sym, "long" if side == "short" else "short")),
            ("fiyat (%s) stopu (%s) geçmiş" % (bingx._p(p["price"]), bingx._p(p["stop"] or 0)), p.get("stop") and _past(p)),
            ("bu coinde sınırına geldin", held and want < eq * p["weight"] / 2 and _sized(want, rule or {}, p["price"])[1]),
            ("açık işlemlerin stoplarda toplam kaybı bakiyenin %%%g'ini geçerdi" % (OPEN_RISK * 100),
             not p.get("exact") and _open_risk(st, ps) + risk > eq * OPEN_RISK),
            ("açık pozisyonların toplamı bakiyenin %g katını geçerdi (likidasyondan uzak durmak için)" % OPEN_SIZE,
             _open_size(st, ps) + want > eq * OPEN_SIZE)):
        if stop:
            return 0, why
    return _sized(want, rule, p["price"])


def why_not(p, ps, eq):
    """Why the order for this plan would be refused now, or "" when it would go out. ps and eq: his positions and his balance as read a
    moment ago; None when BingX did not answer, then only the order itself can tell."""
    if ps is None or eq is None:
        return ""
    st, key = _load(), "%s|%s" % (p["symbol"], p["side"])
    return _gate(_kind(p, st["held"].get(key)), st, eq, _rule(p["symbol"]), ps, _dual[0] is not False)[1] or ""


def _kind(p, held):
    """"again": they went in anew, which is an addition for him only if he is still in."""
    return dict(p, kind="add" if held else "open", again=True) if p["kind"] == "again" else p


def _past(p, price=None):
    """Has the price already passed the stop of this plan?"""
    return ((price or p["price"]) - p["stop"]) * (-1 if p["side"] == "short" else 1) <= 0


def _want(p, eq, held):
    """USDT to add now. A known size is the whole position they hold, so what he already has is taken off."""
    have = held.get("notional", 0.0) if held else 0.0
    want = eq * p["weight"] - (have if p["total"] else 0.0)
    return min(want, eq * p["cap"] - have)


def _open_risk(st, ps):
    """USDT that all copies still open would lose at their stops. One that was stopped out no longer counts; an empty
    answer from BingX is not believed (it happens for a moment), then all of them count."""
    live = {p.get("symbol") for p in ps}
    return sum(h.get("risk", 0.0) for k, h in st["held"].items() if not live or k.split("|")[0] in live)


def _open_size(st, ps):
    """USDT value of every open cross position in the account; for an empty answer, what Jarvis remembers having opened.
    An isolated one (BingX's position vouchers are isolated too) can lose only its own margin, never the balance the
    copies stand on, so it takes none of their room (he asked, 25 Dec)."""
    if not ps:
        return sum(h.get("notional", 0.0) for h in st["held"].values())
    return sum(abs(bingx._num(p.get("positionAmt"))) * (bingx._num(p.get("markPrice")) or bingx._num(p.get("avgPrice")))
               for p in ps if not _isolated(p))


def _sized(notional, rule, price):
    """(coins, None) for this much USDT, or (0, why not)."""
    qty = _qty(notional, price, rule)
    if qty <= 0 or qty < bingx._num(rule.get("tradeMinQuantity")) or qty * price < bingx._num(rule.get("tradeMinUSDT")):
        least = max(price * max(bingx._num(rule.get("tradeMinQuantity")), _step(rule)), bingx._num(rule.get("tradeMinUSDT")))
        return 0, "emir BingX'in en küçük emrinin altında kalıyor (%.2f USDT, en az %.2f lazım)" % (notional, least)
    if qty * price > notional * SLACK:                            # the last line of defence against a wrong unit
        return 0, "hesaplanan miktar fazla büyük çıktı (%s), göndermedim" % qty
    return qty, None


def _entry_order(p, sym, qty, price_px, cid, hedge, rule, market=False):
    o = {"symbol": sym, "side": "SELL" if p["side"] == "short" else "BUY", "positionSide": p["side"].upper() if hedge
         else "BOTH", "type": "MARKET" if market else "LIMIT", "quantity": _plain(qty), "clientOrderId": cid,
         "stopLoss": _trigger("STOP_MARKET", p["stop"], rule)}
    if not market:
        o.update({"price": price_px, "timeInForce": "PostOnly"})
    if p.get("target"):
        o["takeProfit"] = _trigger("TAKE_PROFIT_MARKET", p["target"], rule)
    return o


def _wait_free(notify=None, name=""):
    """Waits until BingX answers this account again; returns the seconds it took. Nothing is lost by waiting: the stops
    are orders on BingX, and an entry is measured again at the price of then."""
    start, told = time.time(), False
    while bingx.busy_for() and time.time() - start < 900:
        if notify and not told and bingx.busy_for() > 20:
            notify("⏳ *%s*: BingX şu an hesaba cevap vermiyor (çok sık sordum), %s sonra açılıyor. Açılır açılmaz yapacağım." % (
                name, bingx.busy_words()))
            told = True
        time.sleep(min(5.0, bingx.busy_for() + 0.2))
    return time.time() - start


def _place(order):
    """_place_once, and once more when BingX refused it only because the account had asked too often: that order was not taken.
    A market entry is not repeated here: its price must be looked at again first (_enter)."""
    oid, why = _place_once(order)
    if not oid and why != "UNKNOWN" and bingx.busy_for() and not (order.get("stopLoss") and order["type"] == "MARKET"):
        _wait_free()
        oid, why = _place_once(order)
    return oid, why


_sent = set()                                     # coins for which the job that runs now has sent an order
_PERHAPS = re.compile(r"internal|time.?out|timed out|busy|unavailable|try again|system error", re.I)       # may have been taken after all


def _place_once(order):
    """(order id, None) or (None, reason). A lost reply is looked up by its clientOrderId, never sent again."""
    _sent.add(order["symbol"])
    refusal = "BingX'ten cevap gelmedi ve emir orada görünmüyor; tekrar göndermedim"
    try:
        d = _call("POST", "/openApi/swap/v2/trade/order", order)
        d = d.get("order", d) if isinstance(d, dict) else {}
        if d.get("orderId") or d.get("orderID"):
            return str(d.get("orderId") or d.get("orderID")), None
    except BingXError as e:
        if not _PERHAPS.search(str(e)) or not order.get("clientOrderId"):
            return None, str(e)
        refusal = str(e)
    except Exception as e:
        log("autotrade", "order reply lost:", repr(e)[:150])
    if not order.get("clientOrderId"):
        return None, "UNKNOWN"
    gone = False
    for wait in (0.3, 0.8, 2.0, 5.0):
        time.sleep(wait)
        try:
            d = _call("GET", "/openApi/swap/v2/trade/order", {"symbol": order["symbol"], "clientOrderId": order["clientOrderId"]})
            d = d.get("order", d) if isinstance(d, dict) else {}
            if d.get("orderId"):
                return str(d["orderId"]), None
        except BingXError as e:
            gone = e.no_order()                                   # perhaps only not there YET: look until the end
        except Exception:
            gone = False
    return None, refusal if gone else "UNKNOWN"


def _order(sym, oid):
    d = _call("GET", "/openApi/swap/v2/trade/order", {"symbol": sym, "orderId": oid}) or {}
    return d.get("order", d) if isinstance(d, dict) else {}


CLOSED = "%s kapattı, ben de çıktım"
NO_MORE = "🤖 %s: *trade kapat* dediğin için girmedim."
OVER = ("FILLED", "CANCELLED", "CANCELED", "FAILED", "EXPIRED")


def _cancel(sym, oid):
    """Cancels a waiting entry and returns it once BingX shows that it is over. A refusal can mean "already filled" but also "system
    busy": an order still waiting must not be left behind, or it fills later beside the market order that replaced it."""
    for wait in (0, 1, 2, 4, 8):
        time.sleep(wait)
        _wait_free()
        try:
            _call("DELETE", "/openApi/swap/v2/trade/order", {"symbol": sym, "orderId": oid})
        except Exception as e:
            log("autotrade", "cancel refused or unanswered:", repr(e)[:120])
        try:
            o = _order(sym, oid)                              # a fill can race the cancel
        except Exception:
            continue
        if str(o.get("status", "")).upper() in OVER:
            return o
    raise RuntimeError("bekleyen emri iptal edemedim, birazdan tekrar bakacağım")       # stays in "pending": _recover() goes on


_called_off = {}                                  # coin -> when he said "trade kapat": an entry decided before that is not made any more


def _unwanted(p):
    return max(_called_off.get(p["symbol"], 0), _load().get("called_off", {}).get(p["symbol"], 0)) >= p.get("t", float("inf"))


def _wait_fill(sym, oid, p):
    """Waits for a post-only order; cancels it when time is up, he stopped everything or wants out. Returns the filled coins.
    A failed look (network) does not end the wait: the order must never be left behind unwatched."""
    from . import copytrade
    end = time.time() + WAIT
    while True:
        try:
            o = _order(sym, oid)
        except Exception as e:
            log("autotrade", "order status unreadable:", repr(e)[:120])
            o = {}
        if str(o.get("status", "")).upper() in OVER:
            return bingx._num(o.get("executedQty"))
        if time.time() >= end or mode() == "off" or _unwanted(p) or not copytrade.still_on(p):
            return bingx._num(_cancel(sym, oid).get("executedQty"))
        time.sleep(POLL)


def _book(sym):
    d = bingx._first(_ask(bingx._get, "/openApi/swap/v2/quote/bookTicker", {"symbol": sym}))
    d = d.get("book_ticker", d) if isinstance(d, dict) else {}
    return bingx._num(d.get("bidPrice") or d.get("bid_price")), bingx._num(d.get("askPrice") or d.get("ask_price"))


def _side_price(sym, side):
    """The price a post-only entry can have now: the ask for a short, the bid for a long."""
    bid, ask = _book(sym)
    return ask if side == "short" else bid


def _leverage(sym, ps, side, want, held, dry):
    """The leverage the order will really have: theirs, capped at BingX's maximum, read back from BingX."""
    cur = _call("GET", "/openApi/swap/v2/trade/leverage", {"symbol": sym}) or {}
    top = bingx._num(cur.get("max%sLeverage" % side.capitalize())) or want
    now = bingx._num(cur.get("%sLeverage" % side))
    lev = int(min(want, top))
    if held or dry or now == lev:                 # an addition keeps the leverage the position already has
        return int(now) if held and now else lev
    _call("POST", "/openApi/swap/v2/trade/leverage", {"symbol": sym, "side": ps, "leverage": lev})
    back = _call("GET", "/openApi/swap/v2/trade/leverage", {"symbol": sym}) or {}
    if int(bingx._num(back.get("%sLeverage" % side))) != lev:
        raise BingXError("lev", "kaldıraç %dx ayarlanamadı" % lev)
    return lev


def _cross(sym):
    path = "/openApi/swap/v2/trade/marginType"

    def now():
        return str((_call("GET", path, {"symbol": sym}) or {}).get("marginType", "")).upper() in ("CROSSED", "CROSS")
    if not now():
        _call("POST", path, {"symbol": sym, "marginType": "CROSSED"})
        if not now():
            raise BingXError("cross", "Cross ayarlanamadı")


def _look_again(sym, side, hedge):
    """A copy that BingX does not show is looked at again before it is forgotten: (positions, is it surely gone?)."""
    for _ in range(3):
        time.sleep(2)
        ps = _all_positions()
        if _position(sym, side, ps)[0]:
            return ps, False
    # BingX lists no position at all, and yet the stop of this one is there: then it answered badly, and _sync() finds out in some
    # minutes. Forgetting a copy that is still open would be worse than missing an entry: nobody would close it
    return ps, bool(ps) or not any(map(_is_stop, _guards(sym, side, hedge)))


def _open(p, notify):
    from . import copytrade
    if not _on():
        return
    st, sym, side = _load(), p["symbol"], p["side"]
    dry, key, name = st["mode"] == "dry", "%s|%s" % (sym, side), "%s %s" % (sym.replace("-USDT", ""), side.upper())
    if _unwanted(p):
        notify(NO_MORE % name)
        return
    hedge, ps = _hedge(), _all_positions()
    if key in st["held"] and not _position(sym, side, ps)[0]:
        ps, gone = _look_again(sym, side, hedge)
        if gone:                                  # the stop or the target closed it: forget it, with a close that was still waiting
            _clean(sym, side, hedge)              # to be done, it would hit the new trade
            _forget(key)
            st = _load()
        elif not _position(sym, side, ps)[0]:
            notify("🚫 *%s* · girmedim: BingX eski pozisyonu göstermiyor ama stopu duruyor, kapandı mı emin olamadım. BingX'ten bir "
                   "bak; hâlâ girmek istersen birkaç dakika sonra *trade gir %s* yaz." % (name, name.split()[0]))
            return
        if gone and p["kind"] == "add":
            notify("🚫 *%s* · eklemedim, ilk pozisyon kapanmış (stop olmuş olabilir)." % name)
            return
    held, rule, eq = st["held"].get(key), _rule(sym), copytrade._equity()
    if eq is None:
        raise RuntimeError("bakiyeni okuyamadım")
    p = _kind(p, held)
    if rule:
        p = dict(p, price=_side_price(sym, side) or p["price"])       # the price of now: the plan may have waited its turn
    cid = _cid(p, held["entries"] + 1 if held else 1)
    if cid in st["done"]:
        return
    qty, why = _gate(p, st, eq, rule, ps, hedge)
    if not copytrade.still_on(p):
        why = why or "%s bu arada kapattı" % p["trader"]
    if why:
        notify("🚫 *%s* · %s, %s." % (name, "eklemedim" if p["kind"] == "add" else "açmadım", why))
        return
    if not dry and not held:                      # every check passed: only now is the account touched
        _tidy(sym, side, hedge)                   # no position here, so a stop still waiting is left over from an older one
        _cross(sym)
    lev, price = _leverage(sym, side.upper() if hedge else "BOTH", side, int(p["lev"]), held, dry), p["price"]
    order = _entry_order(p, sym, qty, _px(price, rule), cid, hedge, rule)
    plan = "%gx Cross · %s adet (~%.2f USDT, teminat ~%.2f) · limit %s · stop %s%s" % (
        lev, _plain(qty), qty * price, qty * price / lev, _px(price, rule), _px(p["stop"], rule),
        (" · hedef %s" % _px(p["target"], rule)) if p.get("target") else "")
    if dry:
        try:
            _call("POST", "/openApi/swap/v2/trade/order/test", order)
            said = "✅ BingX bu emri kabul ederdi. Gerçeğe geçmek için: trade canlı"
        except BingXError as e:
            said = "❌ BingX bunu reddederdi: " + str(e)[:120]
        _pending(cid, None)
        notify("🧪 *PROVA · %s*\n%s\n%s" % (name, plan, said))
        return
    held = dict(held, coins=_position(sym, side, ps)[0]) if held else None
    log("autotrade", "opening:", name, plan)      # he already got the card (copytrade); the next message is the result
    _pending(cid, {"p": p, "qty": qty, "held": held, "name": name, "t": time.time()})
    _enter(p, sym, side, hedge, rule, qty, cid, order, notify, name, held)
    _pending(cid, None)                           # not reached when something failed on the way: _recover() looks at it


def _pending(cid, what):
    """What _recover() needs to finish this entry, or None: it is finished. Either way the same order is never sent again."""
    with storage.lock(STATE):
        st = _load()
        if cid not in st["done"]:
            st["done"].append(cid)
        if what:
            st["pending"][cid] = what
            st["begun"].pop("%s|%s" % (what["p"]["symbol"], what["p"]["side"]), None)
        else:
            st["pending"].pop(cid, None)
        _save(st)


def _enter(p, sym, side, hedge, rule, qty, cid, order, notify, name, held):
    from . import copytrade
    oid, why = _place(order)
    if not oid:
        if why == "UNKNOWN":
            raise RuntimeError("BingX'ten cevap gelmedi, birazdan tekrar bakacağım")
        notify("⚠️ %s açılamadı: %s." % (name, why))
        return
    filled = _wait_fill(sym, oid, p)
    for again in (True, False) if not filled else ():
        now = _side_price(sym, side)
        if _unwanted(p):
            notify(NO_MORE % name)
            return
        if mode() != "live":
            notify("🤖 %s: durdurduğun için emri iptal ettim, girmedim." % name)
            return
        if not copytrade.still_on(p):
            notify("🤖 %s: emir dolmadan %s kapattı; girmedim." % (name, p["trader"]))
            return
        near = p["price"] if p["kind"] == "add" and not p.get("again") else p.get("their_entry")
        if (near and abs(now / near - 1) > SLIPPAGE) or _past(p, now):
            notify("🤖 %s: limit emir %d sn'de dolmadı, fiyat kaçtı; girmedim." % (name, WAIT))
            return
        m_order = _entry_order(p, sym, qty, None, cid + "m", hedge, rule, market=True)
        oid, why = _place(m_order)
        if oid:
            break
        if again and why != "UNKNOWN" and bingx.busy_for():
            _wait_free()                                          # and then the price is looked at again
        else:
            if why == "UNKNOWN":
                raise RuntimeError("BingX'ten cevap gelmedi, birazdan tekrar bakacağım")
            notify("⚠️ %s market emir açılamadı: %s." % (name, why))
            return
    _after_fill(p, sym, side, hedge, rule, qty, notify, name, held, cid)


def _after_fill(p, sym, side, hedge, rule, qty, notify, name, held, cid=None):
    """Reads the position back: too big -> the excess is closed; no stop -> one is placed, or the position is closed."""
    from . import copytrade
    key = "%s|%s" % (sym, side)
    for _ in range(5):
        time.sleep(1.5)
        amount, mark = _position(sym, side)
        if amount:
            break
    else:                                         # stays in "pending": _recover() looks again, so it is never lost from sight
        raise RuntimeError("emir doldu ama pozisyonu henüz göremiyorum, birazdan tekrar bakacağım")
    # in coins, not in USDT: he adds after the price has moved, and what he had is worth more by then (part of it was closed as "too big")
    had = (held.get("coins") or held["notional"] / (mark or p["price"])) if held else 0
    for _ in range(4) if held else ():
        if amount > had * 1.0001:
            break
        time.sleep(1.5)
        amount, mark = _position(sym, side)
    if held and amount <= had * 1.0001:           # the order was taken and yet not carried out: nothing was added
        notify("⚠️ %s: ekleme emri gitti ama pozisyon büyümedi. BingX'ten bir bak." % name)
        return
    allowed = had + qty * SLACK
    if amount > allowed * 1.03:
        extra = _qty(amount - allowed, 1.0, rule)
        if extra > 0:
            oid, why = _place(_closing(sym, side, hedge, extra))
            notify("⚠️ %s beklenenden büyük açıldı, fazlası (%s adet) kapatıldı." % (name, _plain(extra)) if oid else
                   "🚨 %s beklenenden büyük açıldı (%s adet fazla) ve fazlasını kapatamadım: %s. BingX'ten kendin küçült." % (
                       name, _plain(extra), why))
            amount, mark = _position(sym, side)
    seen = _protected(sym, side, hedge, amount)
    if not seen:
        taken = _place(_closing(sym, side, hedge, amount, "STOP_MARKET", p["stop"], rule))[0]
        for _ in range(5):
            time.sleep(1)
            seen = _protected(sym, side, hedge, amount)
            if seen:
                break
        if not seen and not taken:                # (taken but not shown yet: no reason to give the trade up, _sync() goes on looking)
            _close_all(sym, side, hedge, amount)
            for _ in range(5):
                time.sleep(1)
                if not _position(sym, side)[0]:
                    notify("🚨 %s: stop konulamadı, pozisyonu kapattım." % name)
                    _clean(sym, side, hedge)      # its target may have been taken
                    return
            raise RuntimeError("stop konulamadı, pozisyon da kapanmadı")       # stays in "pending": looked at again
    with storage.lock(STATE):
        st = _load()
        h = st["held"].get(key) or {"entries": 0, "notional": 0.0, "trader": p.get("trader", "?")}
        before, shown = h.get("stop"), _mine(_all_positions(), sym, side) if "isolated" not in h else None
        if shown:
            h["isolated"] = _isolated(shown)
        h["entries"] += 1
        h["notional"] = amount * mark
        h["risk"] = h.get("risk", 0.0) + qty * abs(p["stop"] - mark)
        h["stop"] = p["stop"]
        st["held"][key] = h
        st["pending"].pop(cid, None)              # together: a restart in between counted the entry twice
        _save(st)
    try:
        copytrade.entered(p)
    except Exception as e:                        # only for the list of what he can still be let into
        log("autotrade", "not marked as entered:", repr(e)[:100])
    stop, was = _px(p["stop"], rule), before and _px(before, rule)
    notify("✅ *%s açıldı*\n💵 %.2f USDT · %s adet · %d. giriş\n🛡 Stop %s%s, %s%s" % (
        name, amount * mark, _plain(amount), h["entries"], stop, " (eklediğim kısmın), öncekinin %s" % was if was and was != stop else "",
        "BingX'te yerinde" if seen else "BingX aldı ama listesinde henüz göremedim, bakmaya devam ediyorum",
        "" if amount - had > qty / 2 else "\n⚠️ Emrin sadece %%%.0f'i doldu" % (100 * (amount - had) / qty)))


def _recover(notify):
    """Entries whose job died on the way (server restarted, connection lost): what is still waiting is cancelled, and
    what was filled gets its stop checked and is followed like any other. A failed look leaves it for the next round."""
    for cid, w in list(_load()["pending"].items()):
        p = w["p"]
        sym, side = p["symbol"], p["side"]
        lock = _lock(sym)
        if not lock.acquire(blocking=False):                      # its job is still running
            continue
        try:
            if cid not in _load()["pending"]:
                continue
            filled = 0.0
            for c in (cid, cid + "m"):
                try:
                    o = _call("GET", "/openApi/swap/v2/trade/order", {"symbol": sym, "clientOrderId": c}) or {}
                except BingXError as e:
                    if not e.no_order():
                        raise
                    continue
                o = o.get("order", o)
                if o.get("orderId") and str(o.get("status", "")).upper() not in OVER:      # BingX writes PARTIALLYFILLED
                    o = _cancel(sym, o["orderId"])
                filled += bingx._num(o.get("executedQty"))
            if filled and not _position(sym, side)[0] and _look_again(sym, side, _hedge())[1]:
                _clean(sym, side, _hedge())       # or the next position in this coin, his own too, would pass for this one for a day
                notify("ℹ️ *%s*: yarım kalan girişim dolmuş ama pozisyon çoktan kapanmış (stop, hedef ya da sen)." % w["name"])
            elif filled:
                _after_fill(p, sym, side, _hedge(), _rule(sym), w["qty"], notify, w["name"], w["held"], cid)
                from . import copytrade
                if _unwanted(p) or not copytrade.still_on(p):         # closed while it could not be looked after: _reclose() does it now
                    _wish(sym, side, "sen istedin" if _unwanted(p) else CLOSED % p["trader"])
            else:
                notify("🤖 *%s*: yarım kalan emir dolmamış, iptal; girmedim. Hâlâ istersen: *trade gir %s*" % (
                    w["name"], w["name"].split()[0]))
            _pending(cid, None)
        except Exception as e:
            log("autotrade", "not recovered yet:", cid, repr(e)[:150])
            _tried[cid] = _tried.get(cid, 0) + 1
            if time.time() - w["t"] > GIVE_UP and _tried[cid] >= 10 and not w.get("told") and not bingx.busy_for():
                notify("🚨 %s: yarım kalan emri BingX'ten doğrulayamadım. BingX'i aç, pozisyona ve stopa kendin bak; ben de bakmaya "
                       "devam ediyorum." % w["name"])
                _pending(cid, dict(w, told=True))             # an open position is never forgotten: looked at for a day more
            elif time.time() - w["t"] > 24 * 3600 and _tried[cid] >= 10:
                _pending(cid, None)
        finally:
            lock.release()


_tried = {}                                       # clientOrderId -> failed looks at an interrupted entry in this process
_told_cut = {}                                    # "SYM|side" -> when that was decided of which _cut_off() told him in this process
_born = [time.time()]                             # when this process started
_missing, _bare = {}, {}                          # "SYM|side" -> rounds in a row without the position / without its stop
_fitted = {}                                      # "SYM|side" -> (coins, how often a stop over the whole position was tried for them)
_stops = {}                                       # "SYM|side" -> (price of the stop order on BingX or None, when it was looked at)


def stop_words(key):
    """What is known about the stop of a copy, for the model. 28 Dec: it told him before sleep that HOME had no stop on the
    exchange, while the order was there: nothing in its prompt said so."""
    px, t = _stops.get(key, (None, 0))
    if time.time() - t > 900:
        return "stop not looked at lately (that does not mean there is none), call bingx_trade_status"
    return "its stop %s is a real order on BingX, seen there %d s ago" % (bingx._p(px), time.time() - t) if px else (
        "NO STOP seen on BingX, tell him")


def _fit(key, sym, side, hedge, amount, orders):
    """After a partial close the stop is still for the whole old amount, and BingX refuses closing orders larger than the position
    (its error codes 101290 and 110203; whether that also holds for a stop that is triggered is not written anywhere). So a second
    stop is put beside it at the same price that closes whatever is there (closePosition). Nothing is cancelled for it, and
    when BingX does not take it everything stays as it was."""
    stops, (was, n) = [o for o in orders if _is_stop(o)], _fitted.get(key, (0, 0))
    n = n if was == amount else 0
    if not stops or n >= 3 or any(str(o.get("closePosition", "")).lower() == "true" for o in stops):
        return
    sized = [(bingx._num(o.get("stopPrice")), bingx._num(o.get("origQty"))) for o in stops]
    price = (min if side == "short" else max)(px for px, _ in sized)
    if sum(q for _, q in sized) <= amount * 1.001 or all(abs(q / amount - 1) <= 0.001 for px, q in sized if px == price):
        return                                    # it fits, or the first one to be reached closes everything (perhaps his own, by hand)
    order = _closing(sym, side, hedge, amount, "STOP_MARKET", price, _rule(sym) or {})
    order.pop("reduceOnly", None)
    oid, why = _place(dict(order, closePosition="true"))
    refused = why != "UNKNOWN" and not _PERHAPS.search(why or "")      # three refusals are enough; silence and "busy" are none
    _fitted[key] = (amount, 3 if oid else n + refused)
    log("autotrade", "stop over the rest of", key, "at", price, "placed" if oid else "not taken: %s" % why)


def _sync(notify):
    """Compares the copies with BingX. One that is gone (stop, target, or he closed it himself; the BingX watcher tells him)
    is forgotten: otherwise a position he opens by hand in that coin later would pass for a copy and be closed with it."""
    held = _load()["held"]
    for d in (_missing, _bare, _stops, _fitted):
        for key in set(d) - set(held):
            d.pop(key)
    if not held or mode() == "dry":
        return
    hedge = _hedge()
    for key in held:
        sym, side = key.split("|")
        lock = _lock(sym)
        if not lock.acquire(blocking=False):
            continue
        try:
            amount, _ = _position(sym, side)
            if amount:
                _missing.pop(key, None)
                orders = _guards(sym, side, hedge)
                _bare[key] = 0 if _covers(orders, amount) else _bare.get(key, 0) + 1
                if orders or _bare[key] > 2:                      # one empty answer of BingX is not a missing stop
                    _stops[key] = (next((bingx._num(o.get("stopPrice")) for o in filter(_is_stop, orders)), None), time.time())
                _fit(key, sym, side, hedge, amount, orders)
                if _bare[key] == 3:
                    has = sum(bingx._num(o.get("origQty")) for o in filter(_is_stop, orders))
                    notify("🚨 *%s*: %s" % (key.replace("-USDT|", " ").upper(), (
                        "BingX'teki stop pozisyonun hepsini kapsamıyor (%s / %s adet). Elle eklediysen kalanına da stop koy." % (
                            _plain(has), _plain(amount))) if has else
                        "BingX'te bunun stopu görünmüyor. Sen kaldırdıysan sorun yok, kaldırmadıysan BingX'ten stop koy."))
                continue
            _missing[key] = _missing.get(key, 0) + 1
            if _missing[key] < GONE or (_missing[key] < GONE + DOUBT and any(map(_is_stop, _guards(sym, side, hedge)))):
                continue                          # its stop goes with it: a stop still there means BingX answered badly
            log("autotrade", "closed on BingX, forgotten:", key)
            _clean(sym, side, hedge)
            _forget(key)
        finally:
            lock.release()


def checking(sym):
    """The coin "trade kontrol" is trying right now, on disk: the next process has to end what a restart cuts off."""
    try:
        with storage.lock(STATE):
            st = _load()
            left = {k: v for k, v in st["begun"].items() if sym or k.split("|")[0] != st.get("check")}
            _save(dict(st, check=sym, begun=left))
    except Exception as e:
        log("autotrade", "not written down:", repr(e)[:100])


def _watch(notify):
    from . import copytrade
    while True:
        for job in (_recover, _reclose, _sync, _sweep, copytrade.check_cut_off, _cut_off) if not bingx.busy_for() else ():
            try:
                job(notify)
            except Exception as e:
                log("autotrade", job.__name__, repr(e)[:150])
        time.sleep(30)


# ---------------------------------------------------------------- closing
def _forget(key):
    with storage.lock(STATE):
        st = _load()
        st["held"].pop(key, None)
        st["closing"].pop(key, None)
        _save(st)


def _tidy(sym, side, hedge):
    """Cancels the left-over stop and target of a closed position; his own orders in the coin stay. Raises when one cannot be cancelled:
    a new entry must not begin beside the stop of an older trade (_work tries again)."""
    for o in _guards(sym, side, hedge):
        try:
            _call("DELETE", "/openApi/swap/v2/trade/order", {"symbol": sym, "orderId": o["orderId"]})
        except BingXError as e:
            if not e.no_order():
                raise


def _clean(sym, side, hedge):
    """_tidy() after a close; what it could not take away is noted, and _sweep() goes on: such a stop would close his own next position."""
    key = "%s|%s" % (sym, side)
    try:
        _tidy(sym, side, hedge)
    except Exception as e:
        log("autotrade", "leftover orders, tried again later:", key, repr(e)[:100])
        try:
            with storage.lock(STATE):
                st = _load()
                _save(dict(st, untidy=sorted({*st.get("untidy", []), key})))
        except Exception as e2:
            log("autotrade", "not written down:", repr(e2)[:80])


def _sweep(notify):
    for key in _load().get("untidy", []):
        sym, side = key.split("|")
        lock = _lock(sym)
        if not lock.acquire(blocking=False):
            continue
        try:
            if key not in _load()["held"] and not _mine(_all_positions(), sym, side):         # (what is open there again may need them)
                _tidy(sym, side, _hedge())
            with storage.lock(STATE):
                st = _load()
                _save(dict(st, untidy=[k for k in st.get("untidy", []) if k != key]))
        finally:
            lock.release()


def _wish(sym, side, why):
    """Writes down that this copy must be closed, before anything is tried: a restart or an error cannot lose it."""
    key = "%s|%s" % (sym, side)
    with storage.lock(STATE):
        st = _load()
        if key in st["held"]:
            st["closing"].setdefault(key, {"why": why, "t": time.time(), "n": 0, "next": 0, "told": 0})
            _save(st)


def _not_his(key, trader):
    """The copy of another trader: it was still on its way when this one's close or cut was read."""
    return bool(trader) and _load()["held"].get(key, {}).get("trader", trader) not in (trader, "?")


def _close(sym, side, notify, why, trader=None):
    """Closes a copy; when it does not go through, says so once and leaves it to _reclose()."""
    if _not_his("%s|%s" % (sym, side), trader):
        return
    try:
        _wish(sym, side, why)
    except Exception as e:                        # a full disk must not keep the position open
        log("autotrade", "close not written down:", sym, repr(e)[:100])
    try:
        _close_now(sym, side, notify, why)
    except Exception as e:
        log("autotrade", "not closed yet:", sym, repr(e)[:150])
        now, key = time.time(), "%s|%s" % (sym, side)
        with storage.lock(STATE):
            st = _load()
            w = st["closing"].get(key)
            if not w:
                return
            w["n"] += 1
            w["next"] = now + (0 if w["n"] < 20 else 300)
            tell = not isinstance(e, Unsure) and (not w["told"] or now - w["told"] > (3600 if w["n"] < 40 else 12 * 3600))
            if tell:
                w["told"] = now
            _save(st)
        if tell:
            notify("⚠️ *%s* %s kapatılamadı: %s.\nKapanana kadar kendim tekrar deniyorum; acelen varsa BingX'ten elle kapat." % (
                key.replace("-USDT|", " ").upper(), "hâlâ" if w["n"] > 1 else "şu an", str(e)[:120]))


def _reclose(notify):
    """Closes that did not go through, or that a restart cut off, are tried again."""
    for key, w in list(_load()["closing"].items()):
        sym, side = key.split("|")
        lock = _lock(sym)
        if time.time() < w.get("next", 0) or not lock.acquire(blocking=False):
            continue
        try:
            _close(sym, side, notify, w["why"])
        finally:
            lock.release()


def _went_out(key):
    """Notes that a closing order was taken; how many so far. Until 30 Dec a look that failed after it was told as "could not close"."""
    try:
        with storage.lock(STATE):
            st = _load()
            w = st["closing"].setdefault(key, {"why": "", "t": time.time(), "n": 0, "next": 0, "told": 0})
            w["sent"] = w.get("sent", 0) + 1
            _save(st)
            return w["sent"]
    except Exception as e:
        log("autotrade", "not written down:", repr(e)[:80])
        return 1


def _close_now(sym, side, notify, why):
    name = "%s %s" % (sym.replace("-USDT", ""), side.upper())
    key = "%s|%s" % (sym, side)
    st = _load()
    if key not in st["held"]:
        return
    if st["mode"] == "dry":
        with storage.lock(STATE):
            st = _load()
            st["closing"].pop(key, None)
            _save(st)
        notify("🧪 Deneme: %s pozisyonunu kapatırdım (%s)." % (name, why))
        return
    hedge = _hedge()
    amount, _ = _position(sym, side)
    known = st["closing"].get(key, {})
    if not amount and not known.get("sent") and known.get("n", 0) < DOUBT and any(map(_is_stop, _guards(sym, side, hedge))):
        raise Unsure("BingX pozisyonu göstermiyor ama stopu duruyor")       # never cancel a stop on a bad answer
    money = _upnl(sym, side) if amount else None
    if amount:
        oid, err = _close_all(sym, side, hedge, amount)
        if not oid:
            raise RuntimeError("BingX'ten cevap gelmedi" if err == "UNKNOWN" else err)
        sent = _went_out(key)
        try:
            for _ in range(5):
                time.sleep(1)
                if not _position(sym, side)[0]:
                    break
            else:
                raise RuntimeError("emir gitti ama pozisyon hâlâ açık görünüyor")
        except Exception as e:
            raise RuntimeError(str(e)) if sent > 3 else Unsure("the closing order was taken; looked at again")
    _clean(sym, side, hedge)
    try:
        _forget(key)
    finally:                                      # it is closed, whether that can be written down or not
        notify("🏁 *%s kapatıldı*%s\n%s" % (name, "" if money is None else "\n%s yaklaşık %+.2f USDT" % (
            "💰" if money >= 0 else "🔻", money), why[:1].upper() + why[1:]) if amount or known.get("sent") else
               "ℹ️ *%s* zaten kapalıydı (stop ya da hedef olmuş)." % name)


def _reduce(sym, side, share, notify, trader=None):
    """They closed part of the position: the same share of his is closed, rounded down to BingX's step."""
    name = "%s %s" % (sym.replace("-USDT", ""), side.upper())
    st = _load()
    if "%s|%s" % (sym, side) not in st["held"] or _not_his("%s|%s" % (sym, side), trader):
        return
    if st["mode"] == "dry":
        notify("🧪 Deneme: %s pozisyonunun %%%g'ini kapatırdım." % (name, round(share * 100, 1)))
        return
    hedge = _hedge()
    amount, _ = _position(sym, side)
    if not amount:                                # stopped out, or BingX answered badly: then a cut of 30% must not close everything
        ps, gone = _look_again(sym, side, hedge)
        if gone:
            return _close(sym, side, notify, "onlar kısmen kapattı")
        amount, _ = _position(sym, side, ps)
        if not amount:
            raise RuntimeError("BingX pozisyonu göstermiyor ama stopu duruyor")
    rule = _rule(sym) or {}
    part = _qty(amount * share, 1.0, rule)                    # coins, rounded down
    rest = amount - part
    if share >= 0.95 or rest <= 0 or rest < bingx._num(rule.get("tradeMinQuantity")):
        return _close(sym, side, notify, "onlar neredeyse tamamını kapattı")       # no crumbs left behind
    if part <= 0:
        notify("🤖 %s: kapatılacak kısım BingX'in en küçük adımından küçük, dokunmadım." % name)
        return
    for wait in (*AGAIN, None):
        oid, err = _place(_closing(sym, side, hedge, part))
        if oid or err == "UNKNOWN" or not wait:
            break
        time.sleep(wait)                          # refused ("busy"): BingX has such a moment now and then, and nobody else would do it
        now = _position(sym, side)[0]
        if now != amount:                         # taken all the same, or he did something himself: never cut twice
            oid, err, part, rest = ("?", None, amount - now, now) if 0 < now < amount else (None, "UNKNOWN", part, rest)
            break
    if not oid:
        notify("⚠️ %s kısmen kapatılamadı: %s. %%%g'ini elle kapat." % (
            name, "BingX'ten cevap gelmedi, önce bir bak" if err == "UNKNOWN" else err, round(share * 100, 1)))
        return
    for _ in range(5) if oid != "?" else ():
        if _position(sym, side)[0] < amount:
            break
        time.sleep(1)
    else:
        if oid != "?":
            notify("⚠️ %s: %%%g'ini kapatma emri gitti ama pozisyon hâlâ aynı görünüyor. BingX'ten bir bak." % (name, round(share * 100, 1)))
            return
    with storage.lock(STATE):
        st = _load()
        h = st["held"].get("%s|%s" % (sym, side))
        if h:
            h["notional"] = h.get("notional", 0) * (1 - share)
            h["risk"] = h.get("risk", 0) * (1 - share)
        _save(st)
    notify("✂️ *%s · %%%g kapatıldı*\n💵 %s adet kapandı, %s adet devam\n🛡 Stop yerinde" % (
        name, round(share * 100, 1), _plain(part), _plain(rest)))
    try:                                          # at once, not with the next round of _sync(): the trader may cut because the stop is near
        _fit("%s|%s" % (sym, side), sym, side, hedge, _position(sym, side)[0], _guards(sym, side, hedge))
    except Exception as e:                        # the cut is done whatever happens here, and _sync() goes on
        log("autotrade", "stop for the rest: later,", name, repr(e)[:100])


# ---------------------------------------------------------------- entry points
def _run(fn, sym, notify, *a):
    _work(fn, sym, notify, *a)
    if fn is not _close:
        _begun({"%s|%s" % ((a[0]["symbol"], a[0]["side"]) if fn is _open else a[:2]): None})


def _work(fn, sym, notify, *a):
    with _lock(sym):                              # one job per coin at a time: an addition waits for the entry
        _sent.discard(sym)
        for wait in (*AGAIN, None):
            try:
                _wait_free(notify, sym.replace("-USDT", ""))
                return fn(*a)
            except Exception as e:
                log("autotrade", "failed:", fn.__name__, sym, repr(e)[:200])
                if wait and sym not in _sent:     # until 29 Dec one lost answer before the order cost the whole trade
                    time.sleep(wait)
                    continue
                try:
                    notify(_failed(fn, sym, a, str(e)[:120]))
                except Exception as e2:
                    log("autotrade", "not told:", repr(e2)[:100])
                return


def _failed(fn, sym, a, why):
    """What he hears of a job that did not come to its end: what was not done, and what he can do."""
    coin = sym.replace("-USDT", "")
    name = "%s %s" % (coin, (a[0]["side"] if fn is _open else a[1]).upper())
    if sym in _sent:
        return "⚠️ *%s*: emri yolladım ama sonucu daha belli değil (%s)." % (name, why)
    if fn is _close:
        return "⚠️ *%s* · kapatamadım (%s). BingX'ten elle kapat." % (name, why)
    if fn is _open:
        return "🚫 *%s* · %s, BingX'e soramadım (%s). Hâlâ istersen: *trade gir %s*" % (
            name, "eklemedim" if a[0]["kind"] == "add" else "açmadım", why, coin)
    return "⚠️ *%s* · onlar %%%g'ini kapattı, ben kapatamadım (%s). BingX'ten elle kapat." % (name, round(a[2] * 100, 1), why)


def _begun(what):
    """{"SYM|side": [kind, t]} is written down, {"SYM|side": None} taken off. Only for telling him: it must never cost an order."""
    try:
        with storage.lock(STATE):
            st = _load()
            left = {k: v for k, v in dict(st["begun"], **what).items() if v}
            if left != st["begun"]:
                _save(dict(st, begun=left))
    except Exception as e:
        log("autotrade", "not written down:", repr(e)[:100])


def _on():
    return mode() != "off" and bool(_creds()[0])


def _key(a):
    return "%s|%s" % ((a[1]["symbol"], a[1]["side"]) if isinstance(a[1], dict) else a[1:3])


def _of_his(a):
    """One trader closing or cutting his UNI must not touch the copy of the other one's."""
    return a[0] not in ("close", "reduce") or _load()["held"].get(_key(a), {}).get("trader", a[-1]) in (a[-1], "?")


def begin(actions):
    """Called before copytrade remembers a post as done; what is written down here is not lost when the process ends right after it.
    A close is carried out then (_reclose). Of the others he is told (_cut_off): the post is not read as news a second time, and
    until 29 Dec "Giriyorum" was the last he heard."""
    if not _on():
        return
    for a in filter(_of_his, actions):
        if a[0] == "close":
            try:
                _wish(a[1], a[2], CLOSED % a[3])
            except Exception as e:                # a full disk must not keep a position open: the close itself goes on
                log("autotrade", "not written down:", a[1], repr(e)[:100])
            continue
        if a[0] != "reduce":
            a[1].setdefault("t", time.time())
        _begun({_key(a): [a[0], time.time()]})


def _cut_off(notify):
    """Tells him what was decided and never sent: cut off by a restart, or lost in this run (no job takes an hour). Two minutes after
    the start: until then the post may be read again."""
    if time.time() - _born[0] < 120:
        return
    for key, (kind, t) in list(_load()["begun"].items()):
        if t >= _born[0] and time.time() - t < 3600 or _told_cut.get(key) == t:
            continue                                              # of this run: its job is on the way (or told already: the disk is full)
        name = key.replace("-USDT|", " ").upper()
        notify("⚠️ *%s*: tam onlar küçültürken yarıda kaldım, sende de küçülttüm mü emin değilim. BingX'ten bir bak." % name
               if kind == "reduce" else "⚠️ *%s*: tam buna girerken yarıda kaldım, girmedim. Hâlâ istersen: *trade gir %s*" % (
                   name, name.split()[0]))
        _told_cut[key] = t
        _begun({key: None})                                       # last: a second crash right here repeats it, instead of losing it


def _spawn(fn, sym, notify, *a):
    threading.Thread(target=_run, args=(fn, sym, notify) + a, daemon=True).start()


def submit(actions, notify):
    """actions from copytrade: ("open"|"add"|"again", plan), ("close", symbol, side, trader) or
    ("reduce", symbol, side, share, trader)."""
    if not _on():
        _begun(dict.fromkeys(map(_key, actions)))             # he switched it off a moment ago
        return
    begin(actions)                                # (again for a post; for "trade gir" the first time)
    for a in filter(_of_his, actions):
        if a[0] == "reduce":
            _spawn(_reduce, a[1], notify, a[1], a[2], a[3], notify, a[4])
        elif a[0] == "close":
            _spawn(_close, a[1], notify, a[1], a[2], notify, CLOSED % a[3], a[3])
        else:
            _spawn(_open, a[1]["symbol"], notify, a[1], notify)


def note():
    m = mode()
    if m == "off" or not _creds()[0]:
        return ""
    return "🧪 Prova yapıyorum, gerçek emir yok" if m == "dry" else "⚡ Giriyorum…"


def held():
    """{"SOL-USDT|short", ...}: the open positions this code opened; every other one in the account is his own."""
    return set(_load()["held"])


def coming():
    """Entries that are decided or already sent, but not open yet."""
    st = _load()
    return {k for k, (kind, _) in st["begun"].items() if kind != "reduce"} | {
        "%s|%s" % (w["p"]["symbol"], w["p"]["side"]) for w in st["pending"].values()}


def mine():
    """The copies that are open, then the entries on their way: what "trade kapat" can be about."""
    held = _load()["held"]
    return [*held, *sorted(coming() - set(held))]


def busy(sym):
    """An entry for this coin is decided or on its way, or one that broke off still has to be looked up."""
    st = _load()
    return _lock(sym).locked() or any(w["p"]["symbol"] == sym for w in st["pending"].values()) or any(
        k.split("|")[0] == sym for k in st["begun"])


def status_line():
    st = _load()
    if not _creds()[0]:
        return "Otomatik işlem: kapalı (işlem anahtarı yok)"
    text = {"off": "⏸ Otomatik işlem kapalı", "dry": "🧪 Prova modu, gerçek emir yok", "live": "🟢 CANLI, gerçek emir"}[st["mode"]]
    return text


def _set(m):
    with storage.lock(STATE):
        st = _load()
        st["mode"] = m
        _save(st)


def _cmd_mode(text, m):
    word = m.group("w").lower()
    if word in ("dur", "stop", "durdur", "kapali", "kapalı"):
        _set("off")
        return ("🛑 Otomatik işlem durdu. Açık pozisyonlara dokunmadım; trader kapatınca da kendim kapatmam, sana yazarım. "
                "Kapatmak için 'trade kapat' ya da 'trade kapat ARC'.")
    if not _creds()[0]:
        return ("Önce BingX'te sadece Perpetual Futures Trading yetkili (çekim kapalı, IP kısıtlı) bir anahtar açıp "
                "sunucuya bingx_trade.json olarak koymalısın.")
    if word in ("deneme", "test"):
        _set("dry")
        return "🧪 Deneme modu: işlemleri hesaplayıp BingX'e test emri gönderirim, gerçek emir yok."
    from . import copytrade
    c = copytrade._load()
    over = [key for key, h in _load()["held"].items() if not copytrade.still_on(
        dict(zip(("symbol", "side"), key.split("|")), trader=h.get("trader")))]          # closed while this was off: nobody else will
    _set("live")
    return "🤖 Otomatik işlem AÇIK: %s işlemlerini onların kaldıracıyla açarım; boyut: %s. Durdurmak için 'trade dur'.%s" % (
        " ve ".join(c["follow"]), copytrade._size_rule(c), "".join(
            "\n⚠️ *%s %s*: kapalıyken trader bunu kapattı, sende hâlâ açık. Çıkmak için: *trade kapat %s*" % (
                _coin(k), k.split("|")[1].upper(), _coin(k)) for k in over))


def _coin(key):
    from . import copytrade
    return copytrade._short(key.split("|")[0])


def _cmd_close(text, m):
    """"trade kapat" closes every copy, "trade kapat ARC" that one. What he opened by hand is never touched. An entry still on its way is
    called off: until 29 Dec the answer was "I have no position there", and two minutes later it was open."""
    from . import copytrade
    held_, sent, all_, word, side_ = held(), coming(), mine(), m.group("sym"), (m.group("side") or "").lower()
    if not all_:
        return "Benim açtığım pozisyon yok. Elle açtıklarına dokunmam, onları BingX'ten kapatırsın."
    keys = [k for k in all_ if (not word or copytrade._meant(word, k.split("|")[0])) and (not side_ or k.endswith("|" + side_))]
    if not keys:
        return "%s'de benim açtığım%s pozisyon yok. Açtıklarım: %s" % (
            word.upper(), side_ and " " + side_, ", ".join("%s %s" % (_coin(k), k.split("|")[1].upper()) for k in all_))
    for key in keys:
        sym, side = key.split("|")
        try:
            if key in sent:
                _called_off[sym] = time.time()
                with storage.lock(STATE):
                    st = _load()
                    _save(dict(st, called_off={sym: time.time(), **{s: t for s, t in st.get("called_off", {}).items()
                                                                     if s != sym and time.time() - t < 86400}}))
            _wish(sym, side, "sen istedin")
        except Exception as e:                    # a full disk must not keep his positions open
            log("autotrade", "not written down:", sym, repr(e)[:100])
        _spawn(_close, sym, _notify_later[0], sym, side, _notify_later[0], "sen istedin")
    return "Kapatıyorum: " + ", ".join("%s %s%s" % (_coin(k), k.split("|")[1].upper(), "" if k in held_ else
                                                    " (emri yoldaydı, girmiyorum)") for k in keys)


def _cmd_close_words(text, m):
    """"ARC'ı kapat": closing real money takes the exact command, so that is the answer; no model promises anything."""
    said = re.findall(r"\w+", text.upper())
    keys = [k for k in mine() if any(                             # "injyi" is INJ, but "hadi" is not the coin H
        w == _coin(k) or len(_coin(k)) > 1 and w.startswith(_coin(k)) and len(w) <= len(_coin(k)) + 3 for w in said)]
    if not keys or len(text) > 80:
        return None
    return "Yanlış anlamayayım, kapatmam için şunu yaz:\n" + "\n".join("👉 *trade kapat %s*" % c for c in dict.fromkeys(map(_coin, keys)))


def _cmd_unclear(text, m):
    """28 Dec: "trade gir H" fitted no command (names had to have two letters), so the model answered and made up a decision
    of its own not to enter. A trade command never reaches the model, also when it is not written exactly."""
    if "?" in text:
        return None                                             # a question about the commands
    return ("Bu komutu anlamadım, hiçbir şey açmadım, kapatmadım, değiştirmedim. Tam böyle yaz: *trade gir COIN*, *trade kapat COIN*, "
            "*trade dur*, *trade canlı*. Hepsi: *trade yardım*")


_notify_later = [lambda text: log("autotrade", text)]


def start(ctx):
    _notify_later[0] = notify = getattr(ctx, "sure", ctx.notify)
    threading.Thread(target=_watch, args=(notify,), daemon=True, name="autotrade").start()


_T = r"(?:trades?|[iİıI][sşSŞ]lem(?:ler)?)"
COMMANDS = [
    (re.compile(r"^\W*%s\W+(?P<w>canl[ıi]|live|deneme|test|dur|durdur|stop|kapal[ıi])\W*$" % _T, re.I), _cmd_mode),
    (re.compile(r"^\W*%s\W+kapat(?:\W+(?P<sym>\w{1,20})(?:\W+(?P<side>long|short))?)?\W*$" % _T, re.I), _cmd_close),
    (re.compile(r"\bkapat(?:abilirsin|sana|sene|al[ıi]m|[ıi]r m[ıi]s[ıi]n)?\W*$|^\W*(?:please )?close\b", re.I), _cmd_close_words),
    (re.compile(r"^\W*%s\W+(?:gir|onay|kapat|dur|durdur|canl[ıi]|deneme|kontrol|liq|bire\s?bir|pay|kasa|takip)\b(?:\W+\w+){0,4}\W*$"
                r"|^\W*(?:\w+\W+){1,3}trade\W+(?:gir|kapat|dur|durdur|canl[ıi])\b(?:\W+\w+){0,2}\W*$"
                % _T, re.I), _cmd_unclear),                       # last: only what no trade command understood
]
