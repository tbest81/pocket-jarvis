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
- one clientOrderId per post: the same post read twice cannot open twice; a lost reply is never sent again blindly
- the entry is a post-only limit order (maker fee); if it is not filled in WAIT seconds it is cancelled and, while the
  price is still within SLIPPAGE of their entry, a market order is sent
- after a partial close a stop over the whole position is put beside the old one, which is too large by then (_fit)
- when they close part of a position, the same share of his is closed; when they close it, his is closed; a close that does not
  go through (BingX down, market shut, server restarted) is kept and tried again until the position is gone
- every half minute the copies are compared with BingX: one that its stop, its target or he himself closed is forgotten, one
  without a stop is reported
- "trade dur" stops everything at once; "trade kapat" closes the positions Jarvis opened
Messages to him are in Turkish."""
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


def _call_once(method, path, params):
    key, secret = _creds()
    if not key:
        raise BingXError("nokey", "no trading key")
    if method == "GET" and bingx.busy_for():      # an order is tried all the same: perhaps only reading is refused
        raise BingXError("100410", "asked too often, it answers again in %d s" % (bingx.busy_for() + 1))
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
        bingx.note_refusal(j.get("code"), j.get("msg"))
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


def _qty(notional, price, rule):
    """Coins for a position worth `notional` USDT, rounded DOWN to the contract's step: never more than asked."""
    places = int(bingx._num(rule.get("quantityPrecision")))
    step = 10 ** -places
    q = int(notional / price / step + 1e-9) * step
    return float(_fmt(q, places)) if q > 0 else 0.0


def _px(x, rule):
    return _fmt(x, int(bingx._num(rule.get("pricePrecision")) or 6))


def _cid(p, n):
    raw = "%s|%s|%s|%s|%s" % (p.get("post", ""), p["symbol"], p["side"], n, p.get("their_entry"))
    return "j" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _hedge():
    d = _call("GET", "/openApi/swap/v1/positionSide/dual")
    return str((d or {}).get("dualSidePosition", "false")).lower() == "true"


def _all_positions():
    """His positions on BingX. An empty answer is not believed at once: it comes for a moment now and then."""
    ps = bingx._positions()
    for wait in (1, 2):
        if ps:
            break
        time.sleep(wait)
        ps = bingx._positions()
    return ps


def _position(sym, side, hedge):
    """(amount in coins, mark price) of his position in this coin and direction; (0, 0) when there is none."""
    for p in _all_positions():
        if p.get("symbol") != sym:
            continue
        amt = bingx._num(p.get("positionAmt"))
        ps = str(p.get("positionSide", "")).upper()
        mine = ps == side.upper() if hedge and ps in ("LONG", "SHORT") else (amt < 0) == (side == "short")
        if mine and amt:
            return abs(amt), bingx._num(p.get("markPrice")) or bingx._num(p.get("avgPrice"))
    return 0.0, 0.0


def _upnl(sym, side, hedge):
    """The open profit BingX shows for his position, before the closing fee; None when it cannot be read."""
    try:
        for p in bingx._positions():
            ps, amt = str(p.get("positionSide", "")).upper(), bingx._num(p.get("positionAmt"))
            mine = ps == side.upper() if hedge and ps in ("LONG", "SHORT") else (amt < 0) == (side == "short")
            if p.get("symbol") == sym and mine and amt and p.get("unrealizedProfit") not in (None, ""):
                return bingx._num(p["unrealizedProfit"])
    except Exception as e:
        log("autotrade", "profit unreadable:", repr(e)[:80])
    return None


def _guards(sym, side, hedge):
    """The stop and target orders that belong to his position in this direction (never an entry order of his own)."""
    orders = _call("GET", "/openApi/swap/v2/trade/openOrders", {"symbol": sym}) or {}
    orders = orders.get("orders", []) if isinstance(orders, dict) else orders
    return [o for o in orders if re.search("STOP|TAKE_PROFIT", str(o.get("type", "")).upper()) and not (
        hedge and str(o.get("positionSide", "")).upper() not in (side.upper(), ""))]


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


def _closing(sym, side, hedge, qty, price_type="MARKET", stop=None, rule=None):
    """An order that can only make this position smaller."""
    p = {"symbol": sym, "side": "BUY" if side == "short" else "SELL", "type": price_type, "quantity": qty,
         "positionSide": side.upper() if hedge else "BOTH"}
    if price_type == "MARKET":                    # BingX takes a clientOrderId only on market and limit orders
        p["clientOrderId"] = "jc%d_%d" % (time.time() * 1000, next(_seq))       # unique even within one ms
    if not hedge:
        p["reduceOnly"] = "true"
    if stop is not None:
        p.update({"stopPrice": _px(stop, rule), "workingType": "MARK_PRICE"})
    return p


# ---------------------------------------------------------------- opening
def _gate(p, st, eq, rule):
    """Why this plan must not be traded, or None."""
    key = "%s|%s" % (p["symbol"], p["side"])
    held = st["held"].get(key)
    if p.get("misread"):
        return "kartı tam okuyamadım"
    if p.get("doubt"):
        return "yönünden (long/short) emin olamadım, Telegram'dan bak"
    if not p.get("stop"):
        return "stop yok ya da fiyat onların stopunu geçmiş"
    if not rule or _shut(rule):
        return "BingX bu kontratta API ile pozisyon açtırmıyor"
    if held and p.get("trader") and held.get("trader") not in (p["trader"], None, "?"):
        return "bu coinde %s'nun işlemini taşıyorum" % held["trader"]
    if held and key in st["closing"]:
        return "önceki pozisyonu kapatmaya çalışıyorum, daha kapanmadı"
    if p["kind"] == "open" and held:
        return "bu işlemi zaten açtım"
    if p["kind"] == "add":
        if not held:
            return "ilk girişi ben açmamıştım"
        if held["entries"] >= MAX_ENTRIES:
            return "bu coinde %d giriş sınırı doldu" % MAX_ENTRIES
    if p["kind"] == "open" and p.get("their_entry") and abs(p["price"] / p["their_entry"] - 1) > SLIPPAGE:
        return "fiyat onların girişinden %%%.1f uzaklaşmış" % (abs(p["price"] / p["their_entry"] - 1) * 100)
    if eq is None:
        return "bakiyeni okuyamadım"
    if eq <= 0:
        return "bakiye 0"
    return None


def _want(p, eq, held):
    """USDT to add now. A known size is the whole position they hold, so what he already has is taken off."""
    have = held.get("notional", 0.0) if held else 0.0
    want = eq * p["weight"] - (have if p["total"] else 0.0)
    return min(want, eq * p["cap"] - have)


def _open_risk(st):
    """USDT that all copies still open would lose at their stops. One that was stopped out no longer counts; an empty
    answer from BingX is not believed (it happens for a moment), then all of them count."""
    live = {p.get("symbol") for p in bingx._positions()}
    return sum(h.get("risk", 0.0) for k, h in st["held"].items() if not live or k.split("|")[0] in live)


def _open_size(st):
    """USDT value of every open cross position in the account; for an empty answer, what Jarvis remembers having opened.
    An isolated one (BingX's position vouchers are isolated too) can lose only its own margin, never the balance the
    copies stand on, so it takes none of their room (he asked, 25 Dec)."""
    ps = bingx._positions()
    if not ps:
        return sum(h.get("notional", 0.0) for h in st["held"].values())
    return sum(abs(bingx._num(p.get("positionAmt"))) * (bingx._num(p.get("markPrice")) or bingx._num(p.get("avgPrice")))
               for p in ps if str(p.get("isolated", "")).lower() != "true")


def _sized(notional, rule, price):
    qty = _qty(notional, price, rule)
    least_q = bingx._num(rule.get("tradeMinQuantity"))
    least_u = bingx._num(rule.get("tradeMinUSDT"))
    if qty <= 0 or qty < least_q or qty * price < least_u:
        return None, notional, "emir BingX'in en küçük emrinin altında kalıyor (%.2f USDT)" % notional
    if qty * price > notional * SLACK:                            # the last line of defence against a wrong unit
        return None, notional, "hesaplanan miktar fazla büyük çıktı (%s), göndermedim" % qty
    return qty, notional, None


def _entry_order(p, sym, qty, price_px, cid, hedge, rule, market=False):
    o = {"symbol": sym, "side": "SELL" if p["side"] == "short" else "BUY", "positionSide": p["side"].upper() if hedge
         else "BOTH", "type": "MARKET" if market else "LIMIT", "quantity": qty, "clientOrderId": cid,
         "stopLoss": json.dumps({"type": "STOP_MARKET", "stopPrice": float(_px(p["stop"], rule)),
                                 "workingType": "MARK_PRICE"}, separators=(",", ":"))}
    if not market:
        o.update({"price": price_px, "timeInForce": "PostOnly"})
    if p.get("target"):
        o["takeProfit"] = json.dumps({"type": "TAKE_PROFIT_MARKET", "stopPrice": float(_px(p["target"], rule)),
                                      "workingType": "MARK_PRICE"}, separators=(",", ":"))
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


def _place_once(order):
    """(order id, None) or (None, reason). A lost reply is looked up by its clientOrderId, never sent again."""
    try:
        d = _call("POST", "/openApi/swap/v2/trade/order", order)
        d = d.get("order", d) if isinstance(d, dict) else {}
        return str(d.get("orderId") or d.get("orderID") or ""), None
    except BingXError as e:
        return None, str(e)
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
    return None, "BingX'ten cevap gelmedi ve emir orada görünmüyor; tekrar göndermedim" if gone else "UNKNOWN"


def _order(sym, oid):
    d = _call("GET", "/openApi/swap/v2/trade/order", {"symbol": sym, "orderId": oid}) or {}
    return d.get("order", d) if isinstance(d, dict) else {}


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


def _wait_fill(sym, oid):
    """Waits for a post-only order; cancels it when time is up or he stopped everything. Returns the filled coins.
    A failed look (network) does not end the wait: the order must never be left behind unwatched."""
    end = time.time() + WAIT
    while True:
        try:
            o = _order(sym, oid)
        except Exception as e:
            log("autotrade", "order status unreadable:", repr(e)[:120])
            o = {}
        if str(o.get("status", "")).upper() in OVER:
            return bingx._num(o.get("executedQty"))
        if time.time() >= end or mode() == "off":
            return bingx._num(_cancel(sym, oid).get("executedQty"))
        time.sleep(POLL)


def _book(sym):
    d = bingx._first(bingx._get("/openApi/swap/v2/quote/bookTicker", {"symbol": sym}))
    d = d.get("book_ticker", d) if isinstance(d, dict) else {}
    return bingx._num(d.get("bidPrice") or d.get("bid_price")), bingx._num(d.get("askPrice") or d.get("ask_price"))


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


def _cross(sym, dry):
    d = _call("GET", "/openApi/swap/v2/trade/marginType", {"symbol": sym}) or {}
    if str(d.get("marginType", "")).upper() in ("CROSSED", "CROSS") or dry:
        return
    _call("POST", "/openApi/swap/v2/trade/marginType", {"symbol": sym, "marginType": "CROSSED"})
    back = _call("GET", "/openApi/swap/v2/trade/marginType", {"symbol": sym}) or {}
    if str(back.get("marginType", "")).upper() not in ("CROSSED", "CROSS"):
        raise BingXError("cross", "Cross ayarlanamadı")


def _open(p, notify):
    from . import copytrade
    sym, side = p["symbol"], p["side"]
    name = "%s %s" % (sym.replace("-USDT", ""), side.upper())
    st = _load()
    dry = st["mode"] == "dry"
    if st["mode"] == "off" or not _creds()[0]:
        return
    key = "%s|%s" % (sym, side)
    hedge = _hedge()
    ps = side.upper() if hedge else "BOTH"
    amount, _ = _position(sym, side, hedge)
    if p["kind"] == "again":                      # they went in anew: an addition for him only if he is still in
        p = dict(p, kind="add" if st["held"].get(key) and amount else "open")
    for _ in range(3 if st["held"].get(key) else 0):
        if amount:
            break
        time.sleep(2)                             # a copy that is not there: looked at again before it is forgotten
        amount, _m = _position(sym, side, hedge)
    if st["held"].get(key) and not amount:        # the stop or the target closed it: forget it
        # BingX lists no position at all, and yet the stop of this one is there: then it answered badly, and _sync() finds out in some
        # minutes. Forgetting a copy that is still open would be worse than missing an entry: nobody would close it
        if not bingx._positions() and any(map(_is_stop, _guards(sym, side, hedge))):
            notify("🚫 *%s* · girmedim: BingX eski pozisyonu göstermiyor ama stopu duruyor, kapandı mı emin olamadım. BingX'ten bir "
                   "bak; hâlâ girmek istersen birkaç dakika sonra *trade gir %s* yaz." % (name, name.split()[0]))
            return
        _forget(key)                              # with a close that is still waiting to be done: it would hit the new trade
        st = _load()
        if p["kind"] == "add":
            notify("🚫 *%s* · eklemedim, ilk pozisyon kapanmış (stop olmuş olabilir)." % name)
            return
    rule = _rule(sym)
    eq = copytrade._equity()
    why = _gate(p, st, eq, rule)
    if why:
        notify("🚫 *%s* · açmadım, %s." % (name, why))
        return
    held = st["held"].get(key)
    cid = _cid(p, held["entries"] + 1 if held else 1)
    if cid in st["done"]:
        return
    if amount and not held:
        notify("🚫 *%s* · açmadım, bu coinde senin kendi pozisyonun var, ona dokunmam." % name)
        return
    other, _ = _position(sym, "long" if side == "short" else "short", hedge)
    if other and not hedge:
        notify("🚫 *%s* · açmadım, bu coinde ters yönde pozisyonun var." % name)
        return
    lev = _leverage(sym, ps, side, int(p["lev"]), held, dry=True)        # what it will be; nothing changed yet
    bid, ask = _book(sym)
    price = (ask if side == "short" else bid) or p["price"]
    s = -1 if side == "short" else 1
    if s * (price - p["stop"]) <= 0:
        notify("🚫 *%s* · açmadım, fiyat (%s) stopu (%s) geçmiş." % (name, bingx._p(price), bingx._p(p["stop"])))
        return
    want = _want(p, eq, held)
    if want <= 0:
        notify("🚫 *%s* · eklemedim, bu coinde sınırına geldin." % name)
        return
    risk = want * abs(p["stop"] - price) / price
    if not p.get("exact") and _open_risk(st) + risk > eq * OPEN_RISK:
        notify("🚫 *%s* · açmadım, açık işlemlerin stoplarda toplam kaybı bakiyenin %%%g'ini geçerdi." % (name, OPEN_RISK * 100))
        return
    if _open_size(st) + want > eq * OPEN_SIZE:
        notify("🚫 *%s* · açmadım, açık pozisyonların toplamı bakiyenin %g katını geçerdi (likidasyondan uzak durmak için)." % (
            name, OPEN_SIZE))
        return
    qty, notional, why = _sized(want, rule, price)
    if why:
        notify("🚫 *%s* · eklemedim, bu coinde sınırına geldin." % name if held and want < eq * p["weight"] / 2 else
               "🚫 *%s* · açmadım, %s." % (name, why))
        return
    if not dry:                                   # every check passed: only now is the account touched
        if not held:
            _tidy(sym, side, hedge)               # no position here, so a stop still waiting is left over from an older one
            _cross(sym, dry)
        lev = _leverage(sym, ps, side, int(p["lev"]), held, dry)
    order = _entry_order(p, sym, qty, _px(price, rule), cid, hedge, rule)
    plan = "%s · %gx Cross · %s adet (~%.2f USDT, teminat ~%.2f) · limit %s · stop %s%s" % (
        name, lev, _fmt(qty, 12), qty * price, qty * price / lev, _px(price, rule), _px(p["stop"], rule),
        (" · hedef %s" % _px(p["target"], rule)) if p.get("target") else "")
    with storage.lock(STATE):
        s2 = _load()
        s2["done"].append(cid)
        _save(s2)
    if dry:
        try:
            _call("POST", "/openApi/swap/v2/trade/order/test", order)
            notify("🧪 *PROVA · %s*\n%s\n✅ BingX bu emri kabul ederdi. Gerçeğe geçmek için: trade canlı" % (name, plan.split(" · ", 1)[1]))
        except BingXError as e:
            notify("🧪 *PROVA · %s*\n%s\n❌ BingX bunu reddederdi: %s" % (name, plan.split(" · ", 1)[1], str(e)[:120]))
        return
    held = dict(held, coins=amount) if held else None
    log("autotrade", "opening:", plan)                   # he already got the card (copytrade); the next message is the result
    _pending(cid, {"p": p, "qty": qty, "held": held, "name": name, "t": time.time()})
    _begun({key: None})                           # from here on _recover() finishes it
    _enter(p, sym, side, hedge, rule, qty, cid, order, notify, name, held)
    _pending(cid, None)                           # not reached when something failed on the way: _recover() looks at it


def _pending(cid, what):
    with storage.lock(STATE):
        st = _load()
        if what:
            st["pending"][cid] = what
        else:
            st["pending"].pop(cid, None)
        _save(st)


def _enter(p, sym, side, hedge, rule, qty, cid, order, notify, name, held):
    s = -1 if side == "short" else 1
    oid, why = _place(order)
    if not oid:
        if why == "UNKNOWN":
            raise RuntimeError("BingX'ten cevap gelmedi, birazdan tekrar bakacağım")
        notify("⚠️ %s açılamadı: %s." % (name, why))
        return
    filled = _wait_fill(sym, oid)
    for again in (True, False) if not filled else ():
        now_bid, now_ask = _book(sym)
        now = now_ask if side == "short" else now_bid
        if mode() != "live":
            notify("🤖 %s: durdurduğun için emri iptal ettim, girmedim." % name)
            return
        if (p.get("their_entry") and abs(now / p["their_entry"] - 1) > SLIPPAGE) or s * (now - p["stop"]) <= 0:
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
    _after_fill(p, sym, side, hedge, rule, qty, notify, name, held)


def _after_fill(p, sym, side, hedge, rule, qty, notify, name, held):
    """Reads the position back: too big -> the excess is closed; no stop -> one is placed, or the position is closed."""
    key = "%s|%s" % (sym, side)
    for _ in range(5):
        time.sleep(1.5)
        amount, mark = _position(sym, side, hedge)
        if amount:
            break
    else:                                         # stays in "pending": _recover() looks again, so it is never lost from sight
        raise RuntimeError("emir doldu ama pozisyonu henüz göremiyorum, birazdan tekrar bakacağım")
    # in coins, not in USDT: he adds after the price has moved, and what he had is worth more by then (part of it was closed as "too big")
    had = (held.get("coins") or held["notional"] / (mark or p["price"])) if held else 0
    allowed = had + qty * SLACK
    if amount > allowed * 1.03:
        extra = _qty(amount - allowed, 1.0, rule)
        if extra > 0:
            _place(_closing(sym, side, hedge, extra))
            notify("⚠️ %s beklenenden büyük açıldı, fazlası (%s adet) kapatıldı." % (name, _fmt(extra, 12)))
            amount, mark = _position(sym, side, hedge)
    if not _protected(sym, side, hedge, amount):
        stop_order = _closing(sym, side, hedge, _fmt(amount, 12), "STOP_MARKET", p["stop"], rule)
        _place(stop_order)
        time.sleep(1)
        if not _protected(sym, side, hedge, amount):
            _place(_closing(sym, side, hedge, _fmt(amount, 12)))
            notify("🚨 %s: stop konulamadı, pozisyonu kapattım." % name)
            return
    with storage.lock(STATE):
        st = _load()
        h = st["held"].get(key) or {"entries": 0, "notional": 0.0, "trader": p.get("trader", "?")}
        h["entries"] += 1
        h["notional"] = amount * mark
        h["risk"] = h.get("risk", 0.0) + qty * abs(p["stop"] - mark)
        h["stop"] = p["stop"]
        st["held"][key] = h
        _save(st)
    notify("✅ *%s açıldı*\n💵 %.2f USDT · %s adet · %d. giriş\n🛡 Stop %s, BingX'te yerinde" % (
        name, amount * mark, _fmt(amount, 12), h["entries"], _px(p["stop"], rule)))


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
                if str(o.get("status", "")).upper() in ("NEW", "PENDING", "PARTIALLY_FILLED"):
                    o = _cancel(sym, o["orderId"])
                filled += bingx._num(o.get("executedQty"))
            if filled:
                _after_fill(p, sym, side, _hedge(), _rule(sym), w["qty"], notify, w["name"], w["held"])
            else:
                notify("🤖 %s: yarım kalan emir dolmamış, iptal; girmedim." % w["name"])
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
    order = _closing(sym, side, hedge, _fmt(amount, 12), "STOP_MARKET", price, _rule(sym) or {})
    order.pop("reduceOnly", None)
    oid, why = _place(dict(order, closePosition="true"))
    _fitted[key] = (amount, 3 if oid else n + 1)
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
            amount, _ = _position(sym, side, hedge)
            if amount:
                _missing.pop(key, None)
                orders = _guards(sym, side, hedge)
                _bare[key] = 0 if _covers(orders, amount) else _bare.get(key, 0) + 1
                if orders or _bare[key] > 2:                      # one empty answer of BingX is not a missing stop
                    _stops[key] = (next((bingx._num(o.get("stopPrice")) for o in filter(_is_stop, orders)), None), time.time())
                _fit(key, sym, side, hedge, amount, orders)
                if _bare[key] == 3:
                    notify("🚨 *%s*: BingX'te bunun stopu görünmüyor. Sen kaldırdıysan sorun yok, kaldırmadıysan BingX'ten stop koy." %
                           key.replace("-USDT|", " ").upper())
                continue
            _missing[key] = _missing.get(key, 0) + 1
            if _missing[key] < GONE or (_missing[key] < GONE + DOUBT and any(map(_is_stop, _guards(sym, side, hedge)))):
                continue                          # its stop goes with it: a stop still there means BingX answered badly
            log("autotrade", "closed on BingX, forgotten:", key)
            _tidy(sym, side, hedge)
            _forget(key)
        finally:
            lock.release()


def _watch(notify):
    while True:
        for job in (_recover, _reclose, _sync, _cut_off) if not bingx.busy_for() else ():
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
    """Cancels the left-over stop and target of a closed position; his own orders in the coin stay."""
    try:
        for o in _guards(sym, side, hedge):
            _call("DELETE", "/openApi/swap/v2/trade/order", {"symbol": sym, "orderId": o["orderId"]})
    except Exception as e:                        # the position is closed: this must not make it look open
        log("autotrade", "leftover orders:", repr(e)[:120])


def _wish(sym, side, why):
    """Writes down that this copy must be closed, before anything is tried: a restart or an error cannot lose it."""
    key = "%s|%s" % (sym, side)
    with storage.lock(STATE):
        st = _load()
        if key in st["held"]:
            st["closing"].setdefault(key, {"why": why, "t": time.time(), "n": 0, "next": 0, "told": 0})
            _save(st)


def _close(sym, side, notify, why):
    """Closes a copy; when it does not go through, says so once and leaves it to _reclose()."""
    _wish(sym, side, why)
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
    amount, _ = _position(sym, side, hedge)
    if not amount and st["closing"].get(key, {}).get("n", 0) < DOUBT and any(map(_is_stop, _guards(sym, side, hedge))):
        raise Unsure("BingX pozisyonu göstermiyor ama stopu duruyor")       # never cancel a stop on a bad answer
    money = _upnl(sym, side, hedge) if amount else None
    if amount:
        oid, err = _place(_closing(sym, side, hedge, _fmt(amount, 12)))
        if not oid:
            raise RuntimeError("BingX'ten cevap gelmedi" if err == "UNKNOWN" else err)
        for _ in range(5):
            time.sleep(1)
            if not _position(sym, side, hedge)[0]:
                break
        else:
            raise RuntimeError("emir gitti ama pozisyon hâlâ açık görünüyor")
    _tidy(sym, side, hedge)
    _forget(key)
    notify("🏁 *%s kapatıldı*%s\n%s" % (name, "" if money is None else "\n%s yaklaşık %+.2f USDT" % (
        "💰" if money >= 0 else "🔻", money), why[:1].upper() + why[1:]) if amount else
           "ℹ️ *%s* zaten kapalıydı (stop ya da hedef olmuş)." % name)


def _reduce(sym, side, share, notify):
    """They closed part of the position: the same share of his is closed, rounded down to BingX's step."""
    name = "%s %s" % (sym.replace("-USDT", ""), side.upper())
    st = _load()
    if "%s|%s" % (sym, side) not in st["held"]:
        return
    if st["mode"] == "dry":
        notify("🧪 Deneme: %s pozisyonunun %%%g'ini kapatırdım." % (name, round(share * 100, 1)))
        return
    hedge = _hedge()
    amount, _ = _position(sym, side, hedge)
    if not amount:
        return _close(sym, side, notify, "onlar kısmen kapattı")
    rule = _rule(sym) or {}
    part = _qty(amount * share, 1.0, rule)                    # coins, rounded down
    rest = amount - part
    if share >= 0.95 or rest <= 0 or rest < bingx._num(rule.get("tradeMinQuantity")):
        return _close(sym, side, notify, "onlar neredeyse tamamını kapattı")       # no crumbs left behind
    if part <= 0:
        notify("🤖 %s: kapatılacak kısım BingX'in en küçük adımından küçük, dokunmadım." % name)
        return
    oid, err = _place(_closing(sym, side, hedge, _fmt(part, 12)))
    if not oid:
        notify("⚠️ %s kısmen kapatılamadı: %s. %%%g'ini elle kapat." % (
            name, "BingX'ten cevap gelmedi, önce bir bak" if err == "UNKNOWN" else err, round(share * 100, 1)))
        return
    with storage.lock(STATE):
        st = _load()
        h = st["held"].get("%s|%s" % (sym, side))
        if h:
            h["notional"] = h.get("notional", 0) * (1 - share)
            h["risk"] = h.get("risk", 0) * (1 - share)
        _save(st)
    notify("✂️ *%s · %%%g kapatıldı*\n💵 %s adet kapandı, %s adet devam\n🛡 Stop yerinde" % (
        name, round(share * 100, 1), _fmt(part, 12), _fmt(rest, 12)))


# ---------------------------------------------------------------- entry points
def _run(fn, sym, notify, *a):
    _work(fn, sym, notify, *a)
    if fn is not _close:
        _begun({"%s|%s" % ((a[0]["symbol"], a[0]["side"]) if fn is _open else a[:2]): None})


def _work(fn, sym, notify, *a):
    with _lock(sym):                              # one job per coin at a time: an addition waits for the entry
        for left in (2, 1, 0):
            try:
                if _wait_free(notify, sym.replace("-USDT", "")) > 5 and fn is _open:
                    a = (_priced_again(a[0]),) + a[1:]
                return fn(*a)
            except Exception as e:
                if left and bingx.busy_for() and not any(w["p"]["symbol"] == sym for w in _load()["pending"].values()):
                    continue                      # BingX cut the account off before the entry was sent: once more, later
                log("autotrade", "failed:", repr(e)[:200])
                try:
                    notify("⚠️ Otomatik işlemde hata (%s): %s" % (sym.replace("-USDT", ""), str(e)[:120]))
                except Exception as e2:
                    log("autotrade", "not told:", repr(e2)[:100])
                return


def _begun(what):
    """{"SYM|side": [kind, t]} is written down, {"SYM|side": None} taken off. Only for telling him: it must never cost an order."""
    try:
        with storage.lock(STATE):
            st = _load()
            st["begun"].update(what)
            st["begun"] = {k: v for k, v in st["begun"].items() if v}
            _save(st)
    except Exception as e:
        log("autotrade", "not written down:", repr(e)[:100])


def begin(actions):
    """Called before copytrade remembers a post as done. If the process ends between that and the order, the post is not read as news
    again and the order never goes out: 29 Dec he would have seen "Giriyorum" and nothing after it. (A close is safe: _keep_held.)"""
    what = {"%s|%s" % ((a[1]["symbol"], a[1]["side"]) if isinstance(a[1], dict) else a[1:3]): [a[0], time.time()] for a in actions
            if a[0] != "close"}
    if what and mode() != "off" and _creds()[0]:
        _begun(what)


def _cut_off(notify):
    """Tells him what was decided and never sent: cut off by a restart, or lost in this run (no job takes an hour). Two minutes after
    the start: until then the post may be read again."""
    if time.time() - _born[0] < 120:
        return
    for key, (kind, t) in list(_load()["begun"].items()):
        if t >= _born[0] and time.time() - t < 3600:
            continue                                              # of this run: its job is on the way
        _begun({key: None})
        name = key.replace("-USDT|", " ").upper()
        notify("⚠️ *%s*: tam onlar küçültürken yarıda kaldım, sende de küçülttüm mü emin değilim. BingX'ten bir bak." % name
               if kind == "reduce" else "⚠️ *%s*: tam buna girerken yarıda kaldım, girmedim. Hâlâ istersen: *trade gir %s*" % (
                   name, name.split()[0]))


def _priced_again(p):
    """The plan of an entry that had to wait, with the price of now: too far from the trader's entry, and it is not opened."""
    bid, ask = _book(p["symbol"])
    return dict(p, price=(ask if p["side"] == "short" else bid) or p["price"])


def _spawn(fn, sym, notify, *a):
    threading.Thread(target=_run, args=(fn, sym, notify) + a, daemon=True).start()


def submit(actions, notify):
    """actions from copytrade: ("open"|"add"|"again", plan), ("close", symbol, side, trader) or
    ("reduce", symbol, side, share, trader)."""
    if mode() == "off" or not _creds()[0]:
        return
    begin(actions)                                # (again for a post; for "trade gir" the first time)
    for a in actions:
        who = a[-1] if a[0] in ("close", "reduce") else None       # one trader closing his UNI must not close the copy of the other
        if who and _load()["held"].get("%s|%s" % (a[1], a[2]), {}).get("trader", who) not in (who, "?"):
            _begun({"%s|%s" % (a[1], a[2]): None})
            continue
        if a[0] == "reduce":
            _spawn(_reduce, a[1], notify, a[1], a[2], a[3], notify)
        elif a[0] == "close":
            why = "%s kapattı, ben de çıktım" % who
            _wish(a[1], a[2], why)
            _spawn(_close, a[1], notify, a[1], a[2], notify, why)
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


def busy(sym):
    """An entry for this coin is on its way, or one that broke off still has to be looked up."""
    return _lock(sym).locked() or any(w["p"]["symbol"] == sym for w in _load()["pending"].values())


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
    _set("live")
    from . import copytrade
    c = copytrade._load()
    return "🤖 Otomatik işlem AÇIK: %s işlemlerini onların kaldıracıyla açarım; boyut: %s. Durdurmak için 'trade dur'." % (
        " ve ".join(c["follow"]), copytrade._size_rule(c))


def _coin(key):
    from . import copytrade
    return copytrade._short(key.split("|")[0])


def _cmd_close(text, m):
    """"trade kapat" closes every copy, "trade kapat ARC" that one. What he opened by hand is never touched."""
    from . import copytrade
    held, word = _load()["held"], m.group("sym")
    if not held:
        return "Benim açtığım pozisyon yok. Elle açtıklarına dokunmam, onları BingX'ten kapatırsın."
    keys = [k for k in held if not word or copytrade._names(word) & copytrade._names(_coin(k))]
    if not keys:
        return "%s'de benim açtığım pozisyon yok. Açtıklarım: %s" % (
            word.upper(), ", ".join("%s %s" % (_coin(k), k.split("|")[1].upper()) for k in held))
    for key in keys:
        sym, side = key.split("|")
        _wish(sym, side, "sen istedin")
        _spawn(_close, sym, _notify_later[0], sym, side, _notify_later[0], "sen istedin")
    return "Kapatıyorum: " + ", ".join("%s %s" % (_coin(k), k.split("|")[1].upper()) for k in keys)


def _cmd_close_words(text, m):
    """"ARC'ı kapat": closing real money takes the exact command, so that is the answer; no model promises anything."""
    said = re.findall(r"\w+", text.upper())
    keys = [k for k in _load()["held"] if any(                    # "injyi" is INJ, but "hadi" is not the coin H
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
    (re.compile(r"^\W*%s\W+kapat(?:\W+(?P<sym>[A-Za-z0-9]{1,20}))?\W*$" % _T, re.I), _cmd_close),
    (re.compile(r"\bkapat(?:abilirsin|sana|sene|al[ıi]m|[ıi]r m[ıi]s[ıi]n)?\W*$|^\W*(?:please )?close\b", re.I), _cmd_close_words),
    (re.compile(r"^\W*%s\W+(?:gir|onay|kapat|dur|durdur|canl[ıi]|deneme|kontrol|liq|bire\s?bir|pay|kasa|takip)\b(?:\W+\w+){0,4}\W*$"
                % _T, re.I), _cmd_unclear),                       # last: only what no trade command understood
]
