"""Placing the copied trades: sizes, the stop, waiting for the fill, lost replies, closing, the off switch.
A fake BingX keeps orders and positions in memory; nothing here touches the network."""
import hashlib
import hmac
import json
import os
import sys
import types
import urllib.error
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import autotrade as at, bingx, copytrade  # noqa: E402

INJ = {"symbol": "INJ-USDT", "quantityPrecision": 1, "pricePrecision": 3, "tradeMinQuantity": 0.1, "tradeMinUSDT": 2}
CHEAP = {"symbol": "INIT-USDT", "quantityPrecision": 0, "pricePrecision": 5, "tradeMinQuantity": 1, "tradeMinUSDT": 2}
ETH = {"symbol": "ETH-USDT", "quantityPrecision": 2, "pricePrecision": 2, "tradeMinQuantity": 0.01, "tradeMinUSDT": 2}
WRITES = {("POST", "/openApi/swap/v2/trade/order"), ("POST", "/openApi/swap/v2/trade/leverage"),
          ("POST", "/openApi/swap/v2/trade/marginType"), ("DELETE", "/openApi/swap/v2/trade/order"),
          ("DELETE", "/openApi/swap/v2/trade/allOpenOrders")}


class Ex:
    """A small BingX: one-way mode unless hedge=True; limit orders fill unless fill=False."""
    def __init__(self, hedge=False, fill=True, attach_stop=True, lost=0):
        self.hedge, self.fill, self.attach_stop, self.lost = hedge, fill, attach_stop, lost
        self.lev = {"long": 5, "short": 5}
        self.margin = "ISOLATED"
        self.orders, self.pos, self.calls = {}, {}, []
        self.prices = {"INJ-USDT": 20.0, "INIT-USDT": 0.2418, "ETH-USDT": 3000.0}

    def stops(self, sym):
        return [o for o in self.orders.values() if o["symbol"] == sym and o["type"] == "STOP_MARKET" and o["status"] == "NEW"]

    def stopped(self, sym="INJ-USDT", side="short"):
        """The price reached the stops, the nearest first: each closes its own quantity, but one that is larger than the position is
        refused (BingX's codes 101290, 110203); with closePosition it closes whatever is there."""
        key = (sym, side)
        for o in sorted(self.stops(sym), key=lambda o: float(o["stopPrice"]) * (1 if side == "short" else -1)):
            if str(o.get("closePosition")).lower() == "true":
                self.pos[key] = 0
            elif float(o["quantity"]) <= self.pos.get(key, 0) + 1e-9:
                self.pos[key] = round(self.pos[key] - float(o["quantity"]), 8)
            o["status"] = "FILLED"

    def asked_open(self):
        return [s for s in copytrade._load()["signals"] if s["open"]]

    def positions(self):
        out = []
        for (sym, side), amt in self.pos.items():
            if amt:
                out.append({"symbol": sym, "positionAmt": str(amt if side == "long" or self.hedge else -amt),
                            "positionSide": side.upper() if self.hedge else "BOTH", "markPrice": self.prices[sym]})
        return out

    def _fill(self, o):
        if self.hedge:
            side = o["positionSide"].lower()
            closing = (o["side"] == "BUY") == (side == "short")
        else:
            closing = o.get("reduceOnly") == "true"
            side = ("long" if o["side"] == "SELL" else "short") if closing else ("short" if o["side"] == "SELL" else "long")
        key = (o["symbol"], side)
        if closing:
            self.pos[key] = max(0.0, round(self.pos.get(key, 0) - float(o["quantity"]), 8))
        else:
            self.pos[key] = round(self.pos.get(key, 0) + float(o["quantity"]), 8)
            if o.get("stopLoss") and self.attach_stop:
                sl = json.loads(o["stopLoss"])
                assert isinstance(sl["stopPrice"], float)                    # a JSON number, as BingX demands
                self._new({"symbol": o["symbol"], "type": "STOP_MARKET", "stopPrice": sl["stopPrice"],
                           "quantity": o["quantity"], "positionSide": o["positionSide"]})
        o["status"], o["executedQty"] = "FILLED", o["quantity"]

    def _new(self, o):
        oid = str(len(self.orders) + 1000)
        o = dict(o, orderId=oid, status="NEW", executedQty="0", origQty=str(o.get("quantity")))
        self.orders[oid] = o
        return o

    def call(self, method, path, params=None):
        p = dict(params or {})
        self.calls.append((method, path, p))
        if path.endswith("positionSide/dual"):
            return {"dualSidePosition": "true" if self.hedge else "false"}
        if path.endswith("trade/leverage"):
            if method == "POST":
                assert p["side"] == ("SHORT" if self.hedge else "BOTH") or p["side"] == "LONG"
                self.lev["long"] = self.lev["short"] = p["leverage"]
            return {"longLeverage": self.lev["long"], "shortLeverage": self.lev["short"],
                    "maxLongLeverage": 20, "maxShortLeverage": 20}
        if path.endswith("marginType"):
            if method == "POST":
                self.margin = p["marginType"]
            return {"marginType": self.margin}
        if path.endswith("order/test"):
            return {}
        if path.endswith("trade/order") and method == "POST":
            if p.get("clientOrderId") and any(o.get("clientOrderId") == p["clientOrderId"] for o in self.orders.values()):
                raise at.BingXError(101400, "duplicate clientOrderId")
            o = self._new(p)
            if o["type"] == "MARKET" or (o["type"] == "LIMIT" and self.fill):
                self._fill(o)
            elif o["type"] == "STOP_MARKET":
                pass                                                  # a resting stop
            if self.lost:
                self.lost -= 1
                raise urllib.error.URLError("timed out")
            return {"order": {"orderId": o["orderId"]}}
        if path.endswith("trade/order") and method == "GET":
            for o in self.orders.values():
                if o["orderId"] == str(p.get("orderId")) or (p.get("clientOrderId") and o.get("clientOrderId") == p["clientOrderId"]):
                    return {"order": o}
            raise at.BingXError(109404, "order not exist")
        if path.endswith("trade/order") and method == "DELETE":
            self.orders[str(p["orderId"])]["status"] = "CANCELLED"
            return {}
        if path.endswith("openOrders"):
            return {"orders": [o for o in self.orders.values() if o["status"] == "NEW" and o["symbol"] == p["symbol"]]}
        if path.endswith("allOpenOrders"):
            for o in self.orders.values():
                if o["symbol"] == p["symbol"] and o["status"] == "NEW":
                    o["status"] = "CANCELLED"
            return {}
        raise AssertionError("unexpected call %s %s" % (method, path))

    def writes(self):
        return [(m, pa, p) for m, pa, p in self.calls if (m, pa) in WRITES]

    def entries(self):
        return [p for m, pa, p in self.calls if m == "POST" and pa.endswith("trade/order") and "stopLoss" in p]


@pytest.fixture
def ex(monkeypatch):
    e = Ex()
    storage.save(at.STATE, {"mode": "live"})
    storage.save(copytrade.STATE, {"signals": [], "risk": 0.05})
    monkeypatch.setattr(at, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(at, "_call", lambda m, pa, p=None: e.call(m, pa, p))
    monkeypatch.setattr(at, "_book", lambda sym: (e.prices[sym] * 0.999, e.prices[sym]))
    monkeypatch.setattr(at.time, "sleep", lambda s: None)
    monkeypatch.setattr(at, "WAIT", 0)
    monkeypatch.setattr(bingx, "_positions", e.positions)
    monkeypatch.setattr(copytrade, "_equity", lambda: e.equity)
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [INJ, CHEAP, ETH])
    e.equity = 124.0
    return e


def plan(sym="INJ-USDT", side="short", lev=10, stop=21.0, entry=20.0, price=None, kind="open", **kw):
    p = {"kind": kind, "symbol": sym, "side": side, "lev": lev, "stop": stop, "target": kw.get("target"),
         "their_entry": entry, "price": price or entry, "trader": "Alfa", "misread": kw.get("misread", False),
         "post": kw.get("post", "p1"), "weight": kw.get("weight", 1.0), "total": kw.get("total", False),
         "cap": kw.get("cap", 3.0)}
    return p


def run(p):
    said = []
    at._open(p, said.append)
    return said


# ---------------------------------------------------------------- the happy path
def test_a_short_is_opened_with_their_leverage_cross_the_planned_weight_and_the_stop(ex):
    said = run(plan(target=18.0))
    (o,) = ex.entries()
    assert o["type"] == "LIMIT" and o["timeInForce"] == "PostOnly" and o["side"] == "SELL" and o["positionSide"] == "BOTH"
    assert o["price"] == "20" and float(o["quantity"]) == 6.2                 # 124 x weight 1 = 124 USDT / 20
    assert json.loads(o["stopLoss"]) == {"type": "STOP_MARKET", "stopPrice": 21.0, "workingType": "MARK_PRICE"}
    assert json.loads(o["takeProfit"])["stopPrice"] == 18.0
    assert ex.lev["short"] == 10 and ex.margin == "CROSSED"
    assert said == ["✅ *INJ SHORT açıldı*\n💵 124.00 USDT · 6.2 adet · 1. giriş\n🛡 Stop 21, BingX'te yerinde"]
    assert "1. giriş" in said[-1]
    assert storage.load(at.STATE, {})["held"]["INJ-USDT|short"]["entries"] == 1


@pytest.mark.parametrize("rule,price,qty", [(CHEAP, 0.2418, 512.0), (ETH, 3000.0, 0.04), (INJ, 20.0, 6.2)])
def test_the_quantity_is_in_coins_rounded_down_and_never_above_the_plan(ex, rule, price, qty):
    sym = rule["symbol"]
    run(plan(sym, stop=price * 1.05, entry=price))
    (o,) = ex.entries()
    assert float(o["quantity"]) == qty
    assert float(o["quantity"]) * price <= 124.0 * at.SLACK


def test_a_wrong_unit_is_never_sent(ex):
    bad = dict(INJ, quantityPrecision=1)
    assert at._sized(124.0, bad, 20.0)[0] == 6.2
    q, notional, why = at._sized(124.0, bad, 20.0)
    assert q * 20.0 <= notional * at.SLACK and why is None


def test_a_quantity_that_came_out_too_big_is_refused(ex, monkeypatch):
    monkeypatch.setattr(at, "_qty", lambda notional, price, rule: notional / price * 100)    # a broken unit
    said = run(plan())
    assert "fazla büyük" in said[0] and ex.writes() == []


def test_the_same_post_twice_in_trial_mode_is_tested_once(ex):
    storage.save(at.STATE, {"mode": "dry"})
    run(plan())
    assert run(plan()) == []
    assert len([1 for m, pa, p in ex.calls if pa.endswith("order/test")]) == 1


def test_the_leverage_is_capped_at_bingx_maximum_and_read_back(ex):
    run(plan(lev=50))
    assert ex.lev["short"] == 20 and float(ex.entries()[0]["quantity"]) == 6.2      # the size does not depend on it


def test_hedge_mode_uses_the_position_side(ex):
    ex.hedge = True
    run(plan())
    o = ex.entries()[0]
    assert o["positionSide"] == "SHORT" and "reduceOnly" not in o


# ---------------------------------------------------------------- not traded
@pytest.mark.parametrize("p,why", [
    (plan(misread=True), "kartı tam okuyamadım"),
    (dict(plan(), doubt=True), "yönünden (long/short) emin olamadım"),
    (plan(stop=None), "stop yok"),
    (plan(entry=20.0, price=21.0), "uzaklaşmış"),
    (plan(sym="ETH-USDT", stop=3100, entry=3000, price=3000), None),
])
def test_doubtful_plans_are_not_traded(ex, p, why):
    said = run(p)
    if why:
        assert ex.writes() == [] and why in said[0]
    else:
        assert ex.entries()


def test_balance_zero_or_unreadable_or_below_minimum(ex):
    ex.equity = 0.0
    assert "bakiye 0" in run(plan())[0]
    ex.equity = None
    assert "okuyamadım" in run(plan(post="b"))[0]
    ex.equity = 1.0                                       # 1 USDT, BingX's minimum is 2
    assert "en küçük emr" in run(plan(post="c"))[0] and ex.writes() == []


def test_a_coin_he_holds_himself_is_not_touched(ex):
    ex.pos[("INJ-USDT", "short")] = 3.0
    assert "kendi pozisyonun" in run(plan())[0] and ex.entries() == []


def test_a_price_past_the_stop_is_not_traded(ex):
    ex.prices["INJ-USDT"] = 21.5
    said = run(plan(entry=21.0, price=21.0))
    assert "geçmiş" in said[0] and ex.entries() == []


# ---------------------------------------------------------------- the switch
def test_off_places_nothing_and_dry_only_tests(ex):
    storage.save(at.STATE, {"mode": "off"})
    assert run(plan()) == [] and ex.calls == []
    storage.save(at.STATE, {"mode": "dry"})
    said = run(plan(post="d"))
    assert ex.writes() == [] and any(pa.endswith("order/test") for _, pa, _ in ex.calls)
    assert said[0].startswith("🧪 *PROVA · INJ SHORT*\n10x Cross · 6.2 adet") and "kabul ederdi" in said[0]


def test_without_a_trading_key_nothing_happens(ex, monkeypatch):
    monkeypatch.setattr(at, "_creds", lambda: ("", ""))
    assert run(plan()) == [] and ex.calls == []
    assert at.note() == "" and "anahtarı yok" in at.status_line()


def test_commands(ex, monkeypatch):
    def say(t):
        for rx, fn in at.COMMANDS:
            m = rx.match(t)
            if m:
                return fn(t, m)
    assert "AÇIK" in say("trade canlı") and at.mode() == "live"
    assert "Deneme" in say("İşlem deneme") and at.mode() == "dry"
    assert "durdu" in say("trade dur") and at.mode() == "off"
    assert say("trade durum") is None                       # copytrade's status, not "stop"
    monkeypatch.setattr(at, "_creds", lambda: ("", ""))
    assert "anahtar" in say("trade canlı") and at.mode() == "off"
    assert "durdu" in say("trade dur")                      # stopping always works


# ---------------------------------------------------------------- waiting, lost replies, the same post twice
def test_an_unfilled_limit_is_cancelled_then_a_market_order_while_the_price_is_close(ex):
    ex.fill = False
    said = run(plan())
    lim, mkt = ex.entries()
    assert lim["type"] == "LIMIT" and mkt["type"] == "MARKET" and mkt["clientOrderId"] == lim["clientOrderId"] + "m"
    assert ex.orders["1000"]["status"] == "CANCELLED" and "açıldı" in said[-1]


def test_an_unfilled_limit_is_not_chased_when_the_price_ran(ex, monkeypatch):
    ex.fill = False
    calls = []

    def book(sym):
        calls.append(1)
        p = 20.0 if len(calls) == 1 else 19.0                    # ran 5% down after the order
        return p * 0.999, p
    monkeypatch.setattr(at, "_book", book)
    said = run(plan())
    assert len(ex.entries()) == 1 and "girmedim" in said[-1]


def test_stopping_while_it_waits_cancels_the_order(ex, monkeypatch):
    ex.fill = False
    monkeypatch.setattr(at, "WAIT", 999)
    monkeypatch.setattr(at, "mode", lambda: "off")
    said = run(plan())
    assert ex.orders["1000"]["status"] == "CANCELLED" and len(ex.entries()) == 1 and "durdurduğun" in said[-1]


def test_a_lost_reply_is_looked_up_never_sent_twice(ex):
    ex.lost = 1
    said = run(plan())
    assert len(ex.entries()) == 1 and "açıldı" in said[-1]


def test_the_same_post_twice_opens_once(ex):
    run(plan())
    said = run(plan())
    assert len(ex.entries()) == 1 and "zaten açtım" in said[0]


# ---------------------------------------------------------------- after the fill
def test_a_missing_stop_is_placed_again(ex):
    ex.attach_stop = False
    said = run(plan())
    stops = [p for m, pa, p in ex.calls if m == "POST" and p.get("type") == "STOP_MARKET"]
    assert len(stops) == 1 and stops[0]["reduceOnly"] == "true" and stops[0]["stopPrice"] == "21"
    assert "yerinde" in said[-1]


def test_no_stop_at_all_closes_the_position(ex, monkeypatch):
    ex.attach_stop = False
    monkeypatch.setattr(at, "_protected", lambda *a: False)
    said = run(plan())
    assert ex.pos[("INJ-USDT", "short")] == 0 and said[-1].startswith("🚨 INJ SHORT: stop konulamadı, pozisyonu kapattım")


def test_a_position_bigger_than_planned_is_cut_back(ex):
    real = ex._fill

    def double(o):
        real(o)
        if o["type"] == "LIMIT":
            ex.pos[("INJ-USDT", "short")] *= 10                  # BingX opened 10x what was asked
    ex._fill = double
    said = run(plan())
    assert any("fazlası" in s for s in said)
    assert ex.pos[("INJ-USDT", "short")] * 20.0 <= 124.0 * at.SLACK * 1.03


# ---------------------------------------------------------------- their size, his limits
def test_the_weight_decides_the_size_not_the_leverage(ex):
    run(plan(weight=0.25, lev=10))
    run(plan("INIT-USDT", stop=0.3, entry=0.2418, weight=0.05, lev=20, post="q"))
    a, b = ex.entries()
    assert float(a["quantity"]) == 1.5 and float(b["quantity"]) == 25          # 31 USDT and 6.2 USDT


def test_an_addition_brings_him_to_their_new_share_and_stops_at_the_cap(ex):
    run(plan(weight=0.25, total=True, cap=0.6))                                # 1.5 INJ
    run(plan(kind="add", weight=0.5, total=True, cap=0.6, entry=19.0, post="b"))
    assert float(ex.entries()[1]["quantity"]) == 1.6                           # 62 - 30 USDT, not another 62
    run(plan(kind="add", weight=2.0, total=True, cap=0.6, entry=18.0, post="c"))
    assert ex.pos[("INJ-USDT", "short")] * 20 <= 124 * 0.6
    said = run(plan(kind="add", weight=0.3, total=True, cap=0.6, entry=17.0, post="d"))
    assert len(ex.entries()) == 3 and ("sınırı" in said[0] or "sınırına" in said[0])


def test_an_addition_at_the_cap_is_not_made(ex):
    run(plan(weight=0.5, cap=0.5))
    said = run(plan(kind="add", weight=0.5, total=True, cap=0.45, entry=19.0, post="b"))
    assert "sınırına geldin" in said[0] and len(ex.entries()) == 1


def test_all_open_copies_together_are_limited(ex, monkeypatch):
    run(plan(stop=26.0))                                                       # 30% of the balance at its stop
    risk = storage.load(at.STATE, {})["held"]["INJ-USDT|short"]["risk"]
    assert risk == pytest.approx(6.2 * 6)
    said = run(plan("ETH-USDT", stop=3600.0, entry=3000.0, post="b"))          # +20% would make 50%
    assert "toplam kaybı bakiyenin %40'ini geçerdi" in said[0] and len(ex.entries()) == 1
    ex.pos[("INJ-USDT", "short")] = 0                                          # the first one was stopped out
    ex.pos[("INIT-USDT", "short")] = 5
    assert "açıldı" in run(plan("ETH-USDT", stop=3600.0, entry=3000.0, post="c"))[-1]


def test_the_whole_account_stays_far_from_liquidation(ex, monkeypatch):
    """Many trades with close stops risk little each, but together they must not grow to many times the balance."""
    ex.pos[("INIT-USDT", "long")] = 1000                                        # his own 242 USDT count too
    run(plan(stop=20.2))                                                       # +124 = 366 of 372 allowed
    assert len(ex.entries()) == 1
    said = run(plan("ETH-USDT", stop=3030.0, entry=3000.0, post="b"))
    assert "bakiyenin 3 katını geçerdi" in said[0] and len(ex.entries()) == 1
    monkeypatch.setattr(bingx, "_positions", lambda: [])
    assert at._open_size(at._load()) == pytest.approx(124)                     # an empty answer is not believed


def test_a_voucher_takes_no_room_from_the_copies(ex, monkeypatch):
    """25 Dec: a BingX position voucher (isolated, 98 USDT) counted against the limit of the whole account."""
    real = bingx._positions
    voucher = {"symbol": "ANTUS-USDT", "positionAmt": "2", "positionSide": "LONG", "markPrice": "157"}
    for isolated, size in ((True, 0), ("true", 0), (False, 314), (None, 314)):
        monkeypatch.setattr(bingx, "_positions", lambda: real() + [dict(voucher, isolated=isolated)])
        assert at._open_size(at._load()) == pytest.approx(size)


def test_the_model_sees_whose_position_it_is(ex, monkeypatch):
    """25 Dec: "I have an open ANTHROPIC short", said Jarvis about a position he had opened by hand."""
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(bingx, "_balance", lambda: {"equity": "124"})
    monkeypatch.setattr(bingx, "_tpsl", lambda sym: (0, 0))
    ex.pos[("INIT-USDT", "short")] = 5
    run(plan())
    said = bingx.bingx_trade_status()
    assert "INJ-USDT short (opened by you as a copy)" in said
    assert "INIT-USDT short (opened by him by hand, NOT by you)" in said


def test_an_empty_answer_from_bingx_does_not_hide_the_open_risk(ex, monkeypatch):
    run(plan(stop=26.0))
    monkeypatch.setattr(bingx, "_positions", lambda: [])
    assert at._open_risk(at._load()) == pytest.approx(37.2)


def test_a_partial_close_lowers_the_open_risk(ex):
    run(plan(stop=26.0))
    at._reduce("INJ-USDT", "short", 0.5, lambda t: None)
    assert at._open_risk(at._load()) == pytest.approx(18.6)


# ---------------------------------------------------------------- additions and closing
def test_going_in_again_opens_anew_after_a_stop_and_adds_while_he_is_still_in(ex):
    run(plan())
    assert "2. giriş" in run(plan(kind="again", entry=20.5, price=20.5, post="b"))[-1]
    ex.stopped()                                                 # the traders open the coin once more
    assert not ex.pos[("INJ-USDT", "short")]
    said = run(plan(kind="again", entry=20.0, post="c"))
    assert "1. giriş" in said[-1] and len(ex.entries()) == 3
    assert "uzaklaşmış" in run(plan("ETH-USDT", kind="again", entry=3300, price=3000, stop=3600, post="d"))[0]


def test_additions_up_to_three_entries(ex):
    run(plan(post="a1"))
    for n in (2, 3):
        said = run(plan(kind="add", entry=19.0, post="a%d" % n))
        assert "%d. giriş" % n in said[-1]
    assert "3 giriş sınırı" in run(plan(kind="add", entry=18.5, post="a4"))[0]
    assert len(ex.entries()) == 3 and ex.lev["short"] == 10


def test_an_addition_after_the_stop_was_hit_is_not_made(ex):
    run(plan())
    ex.stopped()
    said = run(plan(kind="add", entry=19.0, post="x"))
    assert "kapanmış" in said[0] and len(ex.entries()) == 1


def test_after_its_stop_was_hit_the_next_trade_in_that_coin_is_opened(ex):
    run(plan())
    ex.stopped()
    said = run(plan(post="new trade", entry=19.5))
    assert len(ex.entries()) == 2 and "1. giriş" in said[-1]


def test_a_network_failure_while_waiting_does_not_leave_the_order_behind(ex, monkeypatch):
    ex.fill = False
    real, n = at._order, [0]

    def flaky(sym, oid):
        n[0] += 1
        if n[0] == 1:
            raise urllib.error.URLError("reset")
        return real(sym, oid)
    monkeypatch.setattr(at, "_order", flaky)
    run(plan())
    assert ex.orders["1000"]["status"] == "CANCELLED"


def test_closing_when_they_close(ex):
    run(plan())
    said = []
    at._close("INJ-USDT", "short", said.append, "onlar kapattı")
    assert ex.pos[("INJ-USDT", "short")] == 0 and said[-1] == "🏁 *INJ SHORT kapatıldı*\nOnlar kapattı"
    assert all(o["status"] != "NEW" for o in ex.orders.values())          # the left-over stop is cancelled
    assert storage.load(at.STATE, {})["held"] == {}


def test_a_close_of_a_trade_jarvis_did_not_open_does_nothing(ex):
    said = []
    at._close("INJ-USDT", "short", said.append, "onlar kapattı")
    assert said == [] and ex.calls == []


# ---------------------------------------------------------------- wiring
def test_a_telegram_post_hands_the_plan_over_and_says_so(ex, monkeypatch):
    got = []
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: got.append((fn.__name__, a)))
    monkeypatch.setattr(copytrade, "_read", lambda parts, text, hint="", models=None, known="": [dict(
        name="INJUSDT", side="short", closed=False, trader="Alfa", their_entry=20.0, seen=20.0, stop=21.0,
        stop_pct=None, target=None, leverage=10.0, reason="", new=True, pnl=None, misread=False)])
    monkeypatch.setattr(copytrade, "_resolve", lambda name: "INJ-USDT")
    monkeypatch.setattr(copytrade, "_prices", lambda: {"INJ-USDT": 20.0})
    said = []
    copytrade.auto(["a card"], "INJ short", "alfa", said.append)
    assert said[0] == ("*🆕 Alfa: INJ SHORT*\n💵 Pozisyon 13.78 USDT (teminat 1.38) · 10x Cross\n📍 Giriş 20.0000 · şimdi 20.0000\n"
                       "🛡 Stop 21.0000 → -0.69 USDT (ROI -50%, bakiye -0.6%)\n"
                       "🎯 Hedef vermemiş; lehine her %10 → +1.38 USDT (ROI +100%)\n⚡ Giriyorum…")
    (name, (p, _)), = got
    assert name == "_open" and p["stop"] == 21.0 and p["lev"] == 10.0 and p["kind"] == "open"


def test_an_exact_copy_passes_the_stop_limit_but_not_the_size_limit(ex):
    run(plan(stop=26.0))                                                       # 30% of the balance at its stop
    eth = dict(plan("ETH-USDT", stop=3600.0, entry=3000.0, post="b"), exact=True)
    assert "açıldı" in run(eth)[-1]                                            # +20% more: their share, as it is
    ex.pos[("INIT-USDT", "long")] = 1000
    said = run(dict(plan("ETH-USDT", stop=3600.0, entry=3000.0, kind="add", post="c"), exact=True))
    assert "katını geçerdi" in said[0] and len(ex.entries()) == 2


def test_no_order_when_cross_was_not_really_set(ex, monkeypatch):
    real = ex.call
    monkeypatch.setattr(at, "_call", lambda m, path, p=None: {} if m == "POST" and path.endswith("marginType") else real(m, path, p))
    with pytest.raises(at.BingXError, match="Cross ayarlanamadı"):
        at._open(plan(), print)
    assert ex.entries() == []


# ---------------------------------------------------------------- an entry whose job died on the way
def crash(ex, monkeypatch, where):
    """The entry stops at the named step, as when the server restarts there."""
    real = getattr(at, where)
    monkeypatch.setattr(at, where, lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        at._open(plan(), lambda t: None)
    monkeypatch.setattr(at, where, real)
    assert len(at._load()["pending"]) == 1 and not at._load()["held"]


def test_a_filled_entry_is_followed_again_after_a_crash(ex, monkeypatch):
    crash(ex, monkeypatch, "_wait_fill")
    said = []
    at._recover(said.append)
    assert at._load()["held"]["INJ-USDT|short"]["entries"] == 1 and not at._load()["pending"]
    assert "açıldı" in said[0] and len(ex.entries()) == 1
    at._recover(said.append)
    assert len(said) == 1


def test_a_waiting_entry_is_cancelled_after_a_crash(ex, monkeypatch):
    ex.fill = False
    crash(ex, monkeypatch, "_wait_fill")
    said = []
    at._recover(said.append)
    assert [o["status"] for o in ex.orders.values()] == ["CANCELLED"] and "girmedim" in said[0]
    assert not at._load()["pending"] and not at._load()["held"]


def test_a_running_entry_is_left_alone_and_a_busy_bingx_is_asked_again(ex, monkeypatch):
    crash(ex, monkeypatch, "_wait_fill")
    said = []
    with at._lock("INJ-USDT"):
        at._recover(said.append)
    real = ex.call
    ex.call = lambda m, pa, p=None: (_ for _ in ()).throw(at.BingXError(100410, "Too many requests"))
    at._recover(said.append)
    assert said == [] and len(at._load()["pending"]) == 1
    monkeypatch.setattr(at, "GIVE_UP", -1)
    at._tried.clear()
    for _ in range(9):
        at._recover(said.append)
    assert not said                                              # after a long outage one failed look is no reason to give up
    for _ in range(9):
        at._recover(said.append)
    assert len(said) == 1 and "kendin bak" in said[0]
    ex.call = real                                               # and the open position is not forgotten either
    at._recover(said.append)
    assert "açıldı" in said[1] and at.held() == {"INJ-USDT|short"} and not at._load()["pending"]


def test_an_interrupted_entry_is_let_go_after_a_day(ex, monkeypatch):
    crash(ex, monkeypatch, "_wait_fill")
    at._tried.clear()
    ex.call = lambda m, pa, p=None: (_ for _ in ()).throw(at.BingXError(100500, "System busy"))
    with storage.lock(at.STATE):
        st = at._load()
        for w in st["pending"].values():
            w.update(t=at.time.time() - 25 * 3600, told=True)
        at._save(st)
    said = []
    for _ in range(10):
        assert at._load()["pending"]
        at._recover(said.append)
    assert not at._load()["pending"] and not said


def test_a_finished_entry_leaves_nothing_pending(ex):
    run(plan())
    assert at._load()["pending"] == {} and at._load()["held"]


def test_a_close_tells_what_it_brought(ex, monkeypatch):
    run(plan())
    row = ex.positions
    monkeypatch.setattr(bingx, "_positions", lambda: [dict(p, unrealizedProfit="3.214") for p in row()])
    said = []
    at._reduce("INJ-USDT", "short", 0.5, said.append)
    at._close("INJ-USDT", "short", said.append, "Alfa kapattı, ben de çıktım")
    assert said[-1] == "🏁 *INJ SHORT kapatıldı*\n💰 yaklaşık +3.21 USDT\nAlfa kapattı, ben de çıktım"
    ex.pos[("INJ-USDT", "short")] = 1
    monkeypatch.setattr(bingx, "_positions", lambda: [dict(p, unrealizedProfit="-2") for p in row()])
    assert at._upnl("INJ-USDT", "short", False) == -2 and at._upnl("INJ-USDT", "long", False) is None
    monkeypatch.setattr(bingx, "_positions", lambda: 1 / 0)
    assert at._upnl("INJ-USDT", "short", False) is None


def test_one_traders_posts_do_not_touch_the_copy_of_the_other(ex, monkeypatch):
    got = []
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: got.append(fn.__name__))
    storage.save(at.STATE, {"mode": "live", "held": {"INJ-USDT|short": {"entries": 1, "notional": 50, "trader": "Alfa"}}})
    at.submit([("close", "INJ-USDT", "short", "Beta"), ("reduce", "INJ-USDT", "short", 0.5, "Beta")], print)
    assert got == []
    at.submit([("reduce", "INJ-USDT", "short", 0.5, "Alfa"), ("close", "INJ-USDT", "short", "Alfa")], print)
    assert got == ["_reduce", "_close"]
    ex.pos[("INJ-USDT", "short")] = 2.5
    for kind in ("open", "add", "again"):
        assert "Alfa'nun işlemini taşıyorum" in run(dict(plan(kind=kind), trader="Beta"))[0]
    assert ex.entries() == []


def test_manual_cards_are_never_traded(ex, monkeypatch):
    got = []
    monkeypatch.setattr(at, "_spawn", lambda *a: got.append(a))
    monkeypatch.setattr(copytrade, "_prices", lambda: {"INJ-USDT": 20.0})
    monkeypatch.setattr(copytrade, "_resolve", lambda name: "INJ-USDT")
    m = next(rx.match(t) for rx, fn in copytrade.COMMANDS for t in ["trade INJ short giriş 20 stop 21"] if rx.match(t)
             and fn is copytrade._cmd_text)
    out = copytrade._cmd_text("trade INJ short giriş 20 stop 21", m)
    assert got == [] and "ben açıyorum" not in out


def test_the_model_has_no_way_to_trade():
    from jarvis import registry
    registry.load()
    names = {f.__name__ for f in registry.TOOLS}
    assert not any(n for n in names if "order" in n or "autotrade" in n or n.startswith("place"))
    assert not hasattr(at, "TOOLS")


# ---------------------------------------------------------------- signing
def test_the_signature_is_over_the_raw_parameters_and_the_url_is_encoded():
    p = {"symbol": "INJ-USDT", "stopLoss": '{"stopPrice":21.0}', "timestamp": "1"}
    url = at._signed(p, "secret")
    raw = 'stopLoss={"stopPrice":21.0}&symbol=INJ-USDT&timestamp=1'
    assert url.endswith("&signature=" + hmac.new(b"secret", raw.encode(), hashlib.sha256).hexdigest())
    assert "stopLoss=" + urllib.parse.quote('{"stopPrice":21.0}', safe="") in url and "{" not in url


def test_the_read_key_is_never_used_for_orders(monkeypatch):
    seen = []
    monkeypatch.setattr(at, "_creds", lambda: ("trade-key", "s"))

    class R:
        def read(self):
            return b'{"code":0,"data":{}}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(bingx._OPENER, "open", lambda req, timeout: seen.append(req) or R())
    at._call("POST", "/openApi/swap/v2/trade/order", {"symbol": "INJ-USDT"})
    assert seen[0].get_header("X-bx-apikey") == "trade-key" and seen[0].get_method() == "POST"
    assert "recvWindow=5000" in seen[0].full_url


# ---------------------------------------------------------------- partial closes (his rule, 24 Dec: follow them exactly)
def test_a_partial_close_closes_the_same_share(ex):
    run(plan())                                                    # 6.2 INJ short
    said = []
    at._reduce("INJ-USDT", "short", 0.5, said.append)
    assert ex.pos[("INJ-USDT", "short")] == 3.1 and said[-1].startswith("✂️ *INJ SHORT · %50 kapatıldı*\n💵 3.1 adet kapandı, "
        "3.1 adet devam")
    assert storage.load(at.STATE, {})["held"]["INJ-USDT|short"]["entries"] == 1     # still open, still followed


def test_a_partial_close_rounds_down_and_a_tiny_rest_closes_everything(ex):
    run(plan())
    said = []
    at._reduce("INJ-USDT", "short", 0.333, said.append)            # 2.06 -> 2.0 coins, never more than asked
    assert ex.pos[("INJ-USDT", "short")] == 4.2
    at._reduce("INJ-USDT", "short", 0.99, said.append)             # 0.04 would be left, below the 0.1 minimum
    assert ex.pos[("INJ-USDT", "short")] == 0 and "kapatıldı" in said[-1]


def test_a_partial_close_in_trial_mode_or_of_a_trade_jarvis_did_not_open(ex):
    said = []
    at._reduce("INJ-USDT", "short", 0.5, said.append)
    assert said == [] and ex.calls == []
    storage.save(at.STATE, {"mode": "dry", "held": {"INJ-USDT|short": {"entries": 1, "notional": 124}}})
    at._reduce("INJ-USDT", "short", 0.5, said.append)
    assert said == ["🧪 Deneme: INJ SHORT pozisyonunun %50'ini kapatırdım."] and ex.writes() == []


def test_a_partial_close_post_is_passed_on(ex, monkeypatch):
    got = []
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: got.append((fn.__name__, a[:3])))
    monkeypatch.setattr(copytrade, "_resolve", lambda name: "INJ-USDT")
    monkeypatch.setattr(copytrade, "_prices", lambda: {"INJ-USDT": 18.0})
    storage.save(copytrade.STATE, {"signals": [{"trader": "Alfa", "symbol": "INJ-USDT", "side": "short", "open": True,
                                                "entry": 20.0, "t": 0}], "risk": 0.05})
    items = copytrade._items(json.dumps({"trades": [{"symbol": "INJUSDT", "side": "short", "status": "open",
                                                     "closed_pct": "50", "pnl_pct": "+100"}]}), "alfa")
    said = []
    monkeypatch.setattr(copytrade, "_read", lambda *a, **k: items)
    copytrade.auto(["a card"], "yarısını kapattım", "alfa", said.append)
    assert said == ["✂️ Alfa INJ SHORT pozisyonunun %50'ini kapattı (kart +100%)."]
    assert got == [("_reduce", ("INJ-USDT", "short", 0.5))]
    assert copytrade._load()["signals"][0]["open"]                  # still followed for the final close


def test_closing_orders_get_different_ids_even_in_the_same_millisecond(monkeypatch):
    monkeypatch.setattr(at.time, "time", lambda: 1000.0)
    a, b = at._closing("INJ-USDT", "short", False, "1"), at._closing("INJ-USDT", "short", False, "1")
    assert a["clientOrderId"] != b["clientOrderId"] and len(a["clientOrderId"]) <= 40


# ---------------------------------------------------------------- "trade kontrol": the whole chain once, for real
DOGE = {"symbol": "DOGE-USDT", "quantityPrecision": 0, "pricePrecision": 5, "tradeMinQuantity": 1, "tradeMinUSDT": 2}


@pytest.fixture
def check(ex, monkeypatch):
    ex.prices["DOGE-USDT"] = 0.1
    ex.equity = 223.18
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [INJ, CHEAP, ETH, DOGE])
    monkeypatch.setattr(copytrade, "_prices", lambda: dict(ex.prices))
    monkeypatch.setattr(copytrade, "_equity", lambda: ex.equity)
    monkeypatch.setattr(copytrade, "_expire", lambda: None)
    monkeypatch.setattr(copytrade, "CHECK_WAIT", 0)
    monkeypatch.setattr(copytrade, "CHECK_CLOSE", 0)
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: at._run(fn, sym, notify, *a))
    monkeypatch.setattr(copytrade.threading, "Thread", lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))
    storage.save(copytrade.STATE, {"signals": []})
    said = []
    monkeypatch.setattr(at, "_notify_later", [said.append])
    ex.read = lambda text: {"symbol": "DOGE", "side": "short", "status": "closed" if "kapattım" in text else "open",
                            "entry": "0.1", "leverage": "10", "new": True}

    def model(contents, **kw):
        text = json.dumps(contents, default=str, ensure_ascii=False)
        one = ex.read(text[text.rindex("$DOGE"):])
        return types.SimpleNamespace(text=json.dumps({"trades": [one] if one else []}), candidates=[])
    monkeypatch.setattr(llm, "call", model)
    ex.said = said
    return ex


def go():
    return copytrade._cmd_check("trade kontrol", None)


def test_the_check_opens_and_closes_a_real_trade(check, monkeypatch):
    assert "DOGE" in go()
    entry = check.entries()[0]
    assert entry["symbol"] == "DOGE-USDT" and entry["side"] == "SELL" and check.margin == "CROSSED"
    assert float(entry["quantity"]) * 0.1 == pytest.approx(24.8, abs=0.6)                    # the size of any other trade
    assert check.said[-1].startswith("🟢 *KONTROL TAMAM*") and check.said[-1].count("✅") == 4
    assert not check.pos.get(("DOGE-USDT", "short")) and not at._load()["held"] and not copytrade._load()["signals"]
    assert all("kontrol işlemi" in t for t in check.said[:-1])
    monkeypatch.setattr(copytrade.time, "strftime", lambda *a: "later")
    go()
    assert check.said[-1].startswith("🟢") and len(check.entries()) == 2                       # it can be repeated


def test_the_check_never_leaves_anything_open(check):
    check.read = lambda text: None if "kapattım" in text else {"symbol": "DOGE", "side": "short", "status": "open", "entry": "0.1"}
    go()                                                                                    # the closing post is not understood
    assert check.said[-1].startswith("🚨 *KONTROLDE SORUN*") and "❌ Kapatma" in check.said[-1]
    assert "✅ Geride pozisyon kalmadı" in check.said[-1] and not check.pos.get(("DOGE-USDT", "short"))
    check.read = lambda text: None
    go()
    assert "❌ Gönderiyi okudu" in check.said[-1] and not copytrade._checking.locked()
    check.read = lambda text: 1 / 0
    go()
    assert "❌ Hata" in check.said[-1] and not copytrade._checking.locked()


def test_the_check_says_so_when_bingx_does_not_close(check, monkeypatch):
    real = at._place
    monkeypatch.setattr(at, "_place", lambda o: real(o) if o.get("type") == "LIMIT" or o.get("stopPrice") else (None, "BingX kapalı"))
    go()
    assert check.pos[("DOGE-USDT", "short")] and "❌ Geride pozisyon kalmadı" in check.said[-1]
    assert check.said[-1].startswith("🚨") and "kendin bak" in check.said[-1]


def test_the_check_waits_for_an_entry_still_on_its_way(check, monkeypatch):
    late = []
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: late.append((fn, sym, notify) + a))

    class Lock:
        """The entry's job ends only while the check waits for its lock."""
        def __enter__(self):
            if late:
                fn, sym, notify, *a = late.pop()
                monkeypatch.setattr(at, "_lock", real)
                at._run(fn, sym, notify, *a)

        def __exit__(self, *a):
            pass
    real = at._lock
    monkeypatch.setattr(at, "_lock", lambda sym: Lock())
    go()
    assert len(check.entries()) == 1 and not check.pos.get(("DOGE-USDT", "short")) and "✅ Geride" in check.said[-1]


def test_the_check_wants_live_mode_and_a_free_coin(check, monkeypatch):
    at._set("dry")
    assert "trade canlı" in go() and not check.said
    at._set("live")
    check.pos[("DOGE-USDT", "long")] = 5
    assert "boş coin" in go()
    del check.pos[("DOGE-USDT", "long")]
    copytrade._checking.acquire()
    assert "sürüyor" in go()
    copytrade._checking.release()
    hits = [h.__name__ for rx, h in copytrade.COMMANDS + at.COMMANDS if rx.search("trade kontrol")]
    assert hits[0] == "_cmd_check" and not check.entries()          # the first one that fits answers


# ---------------------------------------------------------------- "trade gir": a reported trade on his word
@pytest.fixture
def word(check, monkeypatch):
    """The second trader's trades are only reported; what Jarvis is told goes through brain.ask like a real message."""
    registry.load()
    check.prices["DOGE-USDT"] = 0.1
    check.reads = {"symbol": "DOGE", "side": "long", "status": "open", "entry": "0.1", "stop": "0.08", "target": "0.13",
                   "leverage": "10", "new": True}
    monkeypatch.setattr(llm, "call", lambda contents, **kw: types.SimpleNamespace(
        text=json.dumps({"trades": [check.reads]}), candidates=[]))
    monkeypatch.setattr(llm, "run", lambda *a, **k: llm.Result("Fine, sir.", [], "m"))
    check.post = lambda text="DOGE long", **kw: (check.reads.update(kw), copytrade.auto(["a card"], text, "trader_Beta", check.said.append))
    check.tell = lambda text: brain.ask(text, store=False)
    yield check
    storage.save(at.STATE, {})


def test_a_reported_trade_is_entered_only_on_his_word(word):
    """28 Dec: he told Jarvis it may enter the second trader's ARC long, and no command could do it."""
    word.post()
    assert not word.entries() and "yaz: *trade gir DOGE*" in word.said[-1]
    card = word.tell("trade gir doge")
    entry = word.entries()[0]
    assert "👍 Beta: DOGE LONG" in card and "0.08" in card
    assert entry["side"] == "BUY" and json.loads(entry["stopLoss"])["stopPrice"] == 0.08 and '"stopPrice":0.13' in entry["takeProfit"]
    assert float(entry["quantity"]) * 0.1 == pytest.approx(24.8, abs=0.6) and word.margin == "CROSSED"
    assert at._load()["held"]["DOGE-USDT|long"]["trader"] == "Beta" and "açıldı" in word.said[-1]
    assert "yok" in word.tell("trade gir doge") and len(word.entries()) == 1                 # said twice: once
    word.post("DOGE kapattım", status="closed")
    assert not word.pos[("DOGE-USDT", "long")] and "Beta kapattı, ben de çıktım" in word.said[-1]


def test_his_own_words_get_the_command_and_open_nothing(word):
    assert word.tell("işleme girebilirsin") == "Fine, sir."                                  # nothing is waiting: an ordinary chat
    word.post()
    for said in ("beta nin tradesine girebilirsin", "Sadece benim onayımla açacaksın işlemi evet açabilirsin", "yes, open the trade"):
        assert "*trade gir DOGE* (Beta LONG" in word.tell(said)
    for said in ("girdin mi işleme", "işleme girme", "how do you open a trade?"):
        assert word.tell(said) == "Fine, sir."
    assert not word.entries()
    assert "reported, not entered" in copytrade.NOW() and "DOGE long (Beta)" in copytrade.NOW()


def test_the_checks_hold_for_his_word_too(word, monkeypatch):
    word.post()
    word.prices["DOGE-USDT"] = 0.105
    word.tell("trade gir DOGE")
    assert not word.entries() and "uzaklaşmış" in word.said[-1]                              # the price ran away
    word.prices["DOGE-USDT"] = 0.1
    word.pos[("DOGE-USDT", "long")] = 100
    word.tell("trade gir DOGE")
    assert not word.entries() and "kendi pozisyonun" in word.said[-1]
    word.pos.clear()
    monkeypatch.setattr(at, "busy", lambda sym: True)
    assert "zaten yolda" in word.tell("trade gir") and not word.entries()
    monkeypatch.undo()


def test_an_old_closed_or_switched_off_one_is_not_entered(word, monkeypatch):
    word.post()
    at._set("off")
    assert "kapalı" in word.tell("trade gir DOGE")
    at._set("live")
    st = copytrade._load()
    st["signals"][0]["t"] -= copytrade.OFFER + 5
    copytrade._save(st)
    assert "24 saatten eski" in word.tell("trade gir DOGE")
    st["signals"][0].update(t=at.time.time(), open=False)
    copytrade._save(st)
    assert "yok" in word.tell("trade gir DOGE") and not word.entries()


def test_a_direction_nobody_confirms_is_not_entered_on_his_word(word, monkeypatch):
    answers = iter(["long", "short"])                                                        # the second model sees the opposite
    monkeypatch.setattr(llm, "call", lambda contents, **kw: types.SimpleNamespace(
        text=json.dumps({"trades": [dict(word.reads, side=next(answers), stop=None, target=None)]}), candidates=[]))
    copytrade.auto(["a card"], "DOGE", "trader_Beta", word.said.append)
    word.tell("trade gir DOGE")
    assert not word.entries() and "emin olamadım" in word.said[-1]


def test_his_word_is_needed_again_for_an_addition(word):
    word.post(position_usdt="1000")
    word.tell("trade gir DOGE")
    word.prices["DOGE-USDT"] = 0.098
    word.post("DOGE ekledim", entry="0.099", position_usdt="2000")
    assert len(word.entries()) == 1 and "Benim de eklememi istersen yaz: *trade gir DOGE*" in word.said[-1]
    word.tell("trade gir DOGE")
    assert len(word.entries()) == 2 and at._load()["held"]["DOGE-USDT|long"]["entries"] == 2
    assert "yok" in word.tell("trade gir DOGE") and len(word.entries()) == 2                 # one word, one addition


def test_a_missed_entry_can_be_tried_again_and_a_running_one_not_doubled(word, monkeypatch):
    word.post()
    with at._lock("DOGE-USDT"):
        assert "zaten yolda" in word.tell("trade gir DOGE")
    real = at._wait_fill
    word.fill = False

    def ran_away(sym, oid):
        word.prices[sym] = 0.11
        return 0
    monkeypatch.setattr(at, "_wait_fill", ran_away)
    word.tell("trade gir DOGE")
    assert "girmedim" in word.said[-1] and not at._load()["held"]
    monkeypatch.setattr(at, "_wait_fill", real)
    word.fill, word.prices["DOGE-USDT"] = True, 0.1
    word.tell("trade gir DOGE")
    assert at._load()["held"]["DOGE-USDT|long"]["entries"] == 1


def test_the_newest_post_about_a_coin_counts(word):
    old = {"trader": "Beta", "symbol": "DOGE-USDT", "side": "long", "open": True, "entry": 0.1, "t": at.time.time() - 60, "stop": 0.05}
    storage.save(copytrade.STATE, {"signals": [old, dict(old, t=at.time.time(), stop=0.08)]})
    word.tell("trade gir DOGE")
    assert json.loads(word.entries()[0]["stopLoss"])["stopPrice"] == 0.08


def test_two_waiting_trades_are_asked_about_and_one_stored_before_the_update_works(word):
    now = at.time.time()
    storage.save(copytrade.STATE, {"signals": [
        {"trader": "Beta", "symbol": "DOGE-USDT", "side": "long", "open": True, "entry": 0.1, "size": None, "t": now, "stop": 0.08},
        {"trader": "Beta", "symbol": "INJ-USDT", "side": "short", "open": True, "entry": 20.0, "size": None, "t": now, "stop": 25.0}]})
    ask = word.tell("trade gir")
    assert ask.startswith("Hangisi?") and "trade gir DOGE" in ask and "trade gir INJ" in ask and not word.entries()
    word.tell("trade gir INJ")
    entry = word.entries()[0]
    assert entry["symbol"] == "INJ-USDT" and entry["side"] == "SELL" and json.loads(entry["stopLoss"])["stopPrice"] == 25.0


def test_a_change_of_rules_that_nobody_made_never_reaches_him(word, monkeypatch):
    lie = "Understood, sir. I have updated my logic: from now on, I will only open positions after you confirm."
    monkeypatch.setattr(llm, "run", lambda *a, **k: llm.Result(lie, ["copy_trades", "recent_alerts"], "m"))
    assert word.tell("tell me something") == brain.HONEST_FAIL
    monkeypatch.setattr(llm, "run", lambda *a, **k: llm.Result("I cannot change my settings from here, sir.", [], "m"))
    assert word.tell("tell me something").startswith("I cannot change")


def test_the_status_says_which_trades_are_his_and_in_his_own_time(word, monkeypatch):
    """28 Dec: a green dot in front of every reported trade looked as if Jarvis had entered them, an hour off."""
    import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(copytrade.config, "TZ", ZoneInfo("Asia/Tokyo"))
    word.post()
    status = word.tell("trade durum")
    assert "🟢 CANLI" in status and "açık*: yok" in status and "*Alfa* (otomatik) + *Beta* (sana sorarım)" in status
    assert status.count("🟢") == 1
    line = next(x for x in status.splitlines() if "Beta DOGE" in x)
    when = datetime.datetime.fromtimestamp(copytrade._load()["signals"][0]["t"], ZoneInfo("Asia/Tokyo")).strftime("%d.%m %H:%M")
    assert line.startswith("📰 " + when) and "*ben girmedim* · şimdi 0.1 (%+0.0) (girmem için: trade gir DOGE)" in line
    word.tell("trade gir DOGE")
    status = word.tell("trade durum")
    assert "🤖" in status and "*ben de içindeyim*" in status and "🤖 DOGE LONG" in status and "ben açtım" in status
    assert "girmedim" not in status
    word.post("DOGE kapattım", status="closed")
    status = word.tell("trade durum")
    assert "⚪" in status and "o kapattı" in status and "açık*: yok" in status and "içindeyim" not in status


def test_a_repost_of_the_copied_traders_trade_is_not_a_new_one(word):
    """28 Dec 05:13: the second trader "had" the first one's short, with the same average to the cent."""
    now = at.time.time()
    first = {"trader": "Alfa", "symbol": "DOGE-USDT", "side": "long", "open": True, "entry": 0.1, "t": now, "stop": 0.08}
    storage.save(copytrade.STATE, {"signals": [first]})
    word.post()
    assert "Alfa ile aynı işlem, yeni değil" in word.said[-1] and len(copytrade._load()["signals"]) == 1
    storage.save(copytrade.STATE, {"signals": [first, dict(first, trader="Beta")]})             # stored before the fix
    status = word.tell("trade durum")
    word.reads.update(status="closed")
    copytrade.auto(["a card"], "DOGE kapattım", "trader_Alfa", word.said.append)
    assert not any(s["open"] for s in copytrade._load()["signals"])                             # both ended, not only the first one's
    storage.save(copytrade.STATE, {"signals": [first, dict(first, trader="Beta")]})
    word.reads.update(status="open")
    assert "Alfa DOGE" in status and "Beta DOGE" not in status and word.tell("trade gir DOGE").startswith("*👍 Alfa")
    storage.save(copytrade.STATE, {"signals": [first]})
    word.post(entry="0.101")
    assert "🆕 Beta" in word.said[-1] and len(copytrade._load()["signals"]) == 2                 # his own trade in the same coin
    storage.save(copytrade.STATE, {"signals": [dict(first, trader="Beta")]})
    word.reads["entry"] = "0.1"
    copytrade.auto(["a card"], "DOGE long 2", "trader_Alfa", word.said.append)
    assert not any("aynı işlem" in x for x in word.said[-2:]) and len(copytrade._load()["signals"]) == 2


def test_the_status_shows_his_own_open_trade_and_who_opened_it(word, monkeypatch):
    """28 Dec: his hand-opened short was open and the status said "open: none"."""
    word.pos[("ETH-USDT", "short")] = 0.05
    real = word.positions
    monkeypatch.setattr(bingx, "_positions", lambda: [dict(p, avgPrice="3100", leverage="31", unrealizedProfit="0.61") for p in real()])
    status = word.tell("trade durum")
    assert "✋ ETH SHORT 31x · giriş 3100.00 · şimdi 3000.00 · +0.61 USDT (ROI +100%) · *sen açtın*" in status
    assert "ben açtım" not in status
    word.post()
    word.tell("trade gir DOGE")
    assert "🤖 DOGE LONG" in word.tell("trade durum") and "*sen açtın*" in word.tell("trade durum")

    def broken():
        raise RuntimeError("timeout")
    monkeypatch.setattr(bingx, "_positions", broken)
    assert "açık*: okunamadı · benim açtığım: DOGE LONG" in word.tell("trade durum")


def test_a_long_whose_price_fell_is_entered_at_todays_price_not_at_his(word):
    """28 Dec, his question: the price is under the trader's entry, does an order at that old entry blow us up?"""
    word.post()
    word.prices["DOGE-USDT"] = 0.098
    assert "şimdi 0.098 (%-2.0) (girmem için" in word.tell("trade durum")
    word.tell("trade gir DOGE")
    entry = word.entries()[0]
    assert float(entry["price"]) <= 0.0981 and json.loads(entry["stopLoss"])["stopPrice"] == 0.08
    at._save(dict(at._load(), held={}))
    word.pos.clear()
    word.prices["DOGE-USDT"] = 0.095
    assert "uzaklaştı, girmem" in word.tell("trade durum")


# ---------------------------------------------------------------- what a trade can bring, and Jarvis's comment on it
@pytest.fixture
def comments(monkeypatch):
    """The comments of the real code, but in this thread: returns the list they are told to."""
    class Now:
        def __init__(self, target, **kw):
            self.start = target
    monkeypatch.setattr(copytrade.threading, "Thread", Now)


def _market(monkeypatch, **ticker):
    real = bingx._get

    def get(path, params=None, signed=False):
        if (params or {}).get("symbol") and path.endswith("quote/ticker"):
            return dict({"lastPrice": "0.1", "lowPrice": "0.09", "highPrice": "0.11", "priceChangePercent": "12"}, **ticker)
        if path.endswith("premiumIndex"):
            return {"lastFundingRate": "0.0001"}
        return real(path, params, signed)
    monkeypatch.setattr(bingx, "_get", get)


def test_the_card_says_what_stop_and_target_bring(word):
    """28 Dec: he wants loss, gain and ROI worked out for each trade, of both traders."""
    word.post()                                                          # long 0.1, stop 0.08, target 0.13, 10x, balance 223.18
    card = word.said[-1]
    assert "Pozisyon 24.80 USDT (teminat 2.48) · 10x Cross" in card
    assert "🛡 Stop 0.08 → -4.96 USDT (ROI -200%, bakiye -2.2%)" in card
    assert "🎯 Hedef 0.13 → +7.44 USDT (ROI +300%, bakiye +3.3%)" in card and "Kazanç kaybın 1.5 katı" in card
    assert "Giriyorum" not in card and card.endswith("yaz: *trade gir DOGE*")        # only reported: he decides
    storage.save(copytrade.STATE, {"signals": []})
    word.post(side="short", stop=None, target=None)
    card = word.said[-1]
    assert "uzağa koydum) → -24.80 USDT (ROI -1000%" in card and "lehine her %10 → +2.48 USDT (ROI +100%)" in card
    storage.save(copytrade.STATE, {"signals": []})
    word.post(side="long", stop="0.08", target="0.09")                   # a target the price has already passed
    assert "🎯 Hedef 0.09\n" in word.said[-1] and "katı" not in word.said[-1]


def _say(word, monkeypatch, text):
    """The reader reads the post, the comment model says text."""
    asked = []

    def call(contents, **kw):
        if isinstance(contents, str) and contents.startswith("You are Jarvis. A trader"):
            asked.append(contents)
            if isinstance(text, Exception):
                raise text
            return types.SimpleNamespace(text=text, candidates=[])
        return types.SimpleNamespace(text=json.dumps({"trades": [word.reads]}), candidates=[])
    monkeypatch.setattr(llm, "call", call)
    return asked


def test_a_short_comment_follows_each_new_trade(word, comments, monkeypatch):
    _market(monkeypatch)
    asked = _say(word, monkeypatch, "Hedef stoptan uzak, bu güzel. Ama Beta biraz geç kalmış olabilir, DOGE dün çok koştu.")
    word.post()
    assert word.said[-1] == "🧠 *DOGE LONG yorumum:* Hedef stoptan uzak, bu güzel. Ama Beta biraz geç kalmış olabilir, DOGE dün çok koştu."
    assert "🆕 Beta" in word.said[-2] and "+12.0%" in asked[0] and "+0.0100%" in asked[0] and ": 50." in asked[0]
    word.post()                                                          # the same card again: no second comment
    assert len(asked) == 1
    word.post("kapattım", status="closed")
    assert len(asked) == 1


@pytest.mark.parametrize("said", ["Hedefe %30 var, güzel.", "Hemen açtım, hayırlısı.", "Kesinlikle kazanırız.", "", "x" * 400,
                                  llm.LLMUnavailable("busy")])
def test_a_comment_with_made_up_numbers_or_claims_is_replaced(word, comments, monkeypatch, said):
    _market(monkeypatch)
    _say(word, monkeypatch, said)
    word.post()
    assert word.said[-1] == ("🧠 *DOGE LONG yorumum:* Kazanç ve kayıp birbirine yakın, oran olarak ortalama bir işlem. "
                             "Fiyat son bir günde zaten bu yöne gitmiş, biraz geç kalmış olabiliriz.")


def test_the_copied_traders_order_does_not_wait_for_the_comment(word, monkeypatch):
    """Opening stays automatic: the comment comes after the order was handed over, and its failure changes nothing."""
    order = []
    monkeypatch.setattr(at, "submit", lambda actions, notify: order.append([a[0] for a in actions]))
    monkeypatch.setattr(copytrade, "_talk", lambda fresh, notify: order.append(len(fresh)))
    copytrade.auto(["a card"], "DOGE long", "trader_Alfa", word.said.append)
    assert order == [["open"], 1]
    copytrade.auto(["a card"], "DOGE long", "trader_Alfa", word.said.append, talk=False)
    assert len(order) == 3


def test_a_broken_comment_never_reaches_the_order(word, comments, monkeypatch):
    def broken(*a):
        raise ValueError("bug")
    monkeypatch.setattr(copytrade, "_comment", broken)
    copytrade.auto(["a card"], "DOGE long", "trader_Alfa", word.said.append)
    assert len(word.entries()) == 1 and "DOGE-USDT|long" in at.held() and "açıldı" in word.said[-1]


@pytest.mark.parametrize("facts, words", [
    ({"ratio": 0.5}, "sık tutması"), ({"ratio": 3.0}, "Oran güzel"), ({"ratio": None}, "Hedef vermediği"),
    ({"ratio": None, "own_stop": False}, "Ne stop ne hedef"), ({"ratio": 0.2, "own_stop": False}, "Kendi stopu yok"),
    ({"ratio": 3.0, "day": -9.0}, "yönüne karşı"), ({"ratio": 3.0, "day": 9.0}, "geç kalmış")])
def test_the_plain_comment_fits_the_trade(facts, words):
    f = dict({"away": 0, "stop": 10, "own_stop": True, "target": None, "day": None, "place": None, "funding": None}, **facts)
    assert words in copytrade._plain_comment({"side": "long"}, f)


def test_the_status_knows_that_he_entered_by_hand(word):
    """28 Dec: he holds the first trader's short by hand, and the list said "I did not enter"."""
    word.post()
    word.pos[("DOGE-USDT", "long")] = 100
    status = word.tell("trade durum")
    assert "*sen elle girdin*" in status and "ben girmedim" not in status and "✋ DOGE LONG" in status


# ---------------------------------------------------------------- 28 Dec, the look at everything: a close is never lost
def _rounds(said, n=1):
    for _ in range(n):
        for job in (at._recover, at._reclose, at._sync):
            job(said.append)


@pytest.fixture
def inside(word):
    """He let Jarvis into the second trader's DOGE long."""
    at._missing.clear()
    at._bare.clear()
    word.post()
    word.tell("trade gir DOGE")
    assert at.held() == {"DOGE-USDT|long"}
    word.said.clear()
    return word


def _fails(monkeypatch, wrong, times):
    """BingX answers `wrong` calls with a network error, `times` times."""
    real, left = at._call, [times]

    def call(method, path, params=None):
        if left[0] and wrong(method, path, params or {}):
            left[0] -= 1
            raise urllib.error.URLError("down")
        return real(method, path, params)
    monkeypatch.setattr(at, "_call", call)


def test_a_close_that_bingx_did_not_take_is_done_later(inside, monkeypatch):
    """Until 28 Dec one failed look (network, BingX busy) left the copy open for good."""
    _fails(monkeypatch, lambda m, p, q: p.endswith("positionSide/dual"), 2)
    inside.post("DOGE kapattım", status="closed")
    assert inside.pos[("DOGE-USDT", "long")] and "tekrar deniyorum" in inside.said[-1] and at._load()["closing"]
    _rounds(inside.said)
    assert inside.pos[("DOGE-USDT", "long")] and len(inside.said) == 2                       # he is told once, not every round
    _rounds(inside.said)
    assert not inside.pos[("DOGE-USDT", "long")] and "Beta kapattı, ben de çıktım" in inside.said[-1]
    assert not at.held() and not at._load()["closing"]


def test_a_restart_does_not_lose_a_close(inside, monkeypatch):
    monkeypatch.setattr(at, "_spawn", lambda *a: None)                                       # the job never got to run
    inside.post("DOGE kapattım", status="closed")
    assert inside.pos[("DOGE-USDT", "long")] and not inside.asked_open()
    _rounds(inside.said)
    assert not inside.pos[("DOGE-USDT", "long")] and not at.held()


def test_a_market_that_is_shut_is_waited_for(inside, monkeypatch):
    now = [at.time.time()]
    monkeypatch.setattr(at.time, "time", lambda: now[0])
    real = at._place
    monkeypatch.setattr(at, "_place", lambda o: (None, "market closed") if o["side"] == "SELL" and o["type"] == "MARKET" else real(o))
    inside.post("DOGE kapattım", status="closed")
    for _ in range(2 * 60 * 10):                                                              # ten hours
        now[0] += 30
        _rounds(inside.said)
    assert 2 <= sum("kapatılamadı" in x for x in inside.said) <= 6 and at.held()
    monkeypatch.setattr(at, "_place", real)
    now[0] += 400
    _rounds(inside.said)
    assert not at.held() and "kapatıldı" in inside.said[-1]


def test_an_empty_answer_never_costs_the_stop(inside, monkeypatch):
    """BingX now and then lists no positions for a moment; the stop was cancelled and the open copy forgotten."""
    real = bingx._positions
    monkeypatch.setattr(bingx, "_positions", lambda: [])
    inside.post("DOGE kapattım", status="closed")
    _rounds(inside.said, 3)
    assert at.held() and inside.stops("DOGE-USDT") and not any("zaten kapalı" in x or "kapatılamadı" in x for x in inside.said)
    monkeypatch.setattr(bingx, "_positions", real)
    _rounds(inside.said)
    assert not inside.pos[("DOGE-USDT", "long")] and not at.held() and not inside.stops("DOGE-USDT")


def test_a_copy_closed_on_bingx_is_forgotten_and_his_own_next_one_is_his(inside):
    inside.pos[("DOGE-USDT", "long")] = 0                                                    # its stop or target was hit
    for o in inside.orders.values():
        o["status"] = "CANCELLED" if o["status"] == "NEW" else o["status"]
    _rounds(inside.said, at.GONE - 1)
    assert at.held()
    _rounds(inside.said)
    assert not at.held() and not inside.said
    inside.pos[("DOGE-USDT", "long")] = 77                                                   # now one of his own
    inside.post("DOGE kapattım", status="closed")
    assert inside.pos[("DOGE-USDT", "long")] == 77
    assert "Beta DOGE LONG işlemini kapattı" in inside.said[-1] and "sende elle açık" in inside.said[-1]


def test_a_stop_that_vanished_is_reported_once(inside):
    _rounds(inside.said, 2)
    for o in inside.orders.values():
        o["status"] = "CANCELLED" if o["status"] == "NEW" else o["status"]
    _rounds(inside.said, 8)
    assert len(inside.said) == 1 and "stopu görünmüyor" in inside.said[0] and at.held()


def test_his_own_orders_and_the_other_direction_keep_their_stops(inside):
    """allOpenOrders cancelled everything in the coin."""
    inside.hedge = True
    for o in inside.orders.values():
        o["positionSide"] = "LONG"
    mine = inside._new({"symbol": "DOGE-USDT", "type": "STOP_MARKET", "stopPrice": 0.12, "quantity": 5, "positionSide": "SHORT"})
    entry = inside._new({"symbol": "DOGE-USDT", "type": "LIMIT", "price": 0.05, "quantity": 5, "positionSide": "LONG"})
    inside.post("DOGE kapattım", status="closed")
    assert not at.held() and mine["status"] == "NEW" and entry["status"] == "NEW" and len(inside.stops("DOGE-USDT")) == 1


def test_a_close_finds_a_copy_whose_trade_left_the_list(inside, monkeypatch):
    """The price touched the trader's stop but not BingX's mark price: his later "kapattım" found nothing."""
    st = copytrade._load()
    st["signals"][0]["open"] = False
    copytrade._save(st)
    inside.post("DOGE kapattım", status="closed")
    assert not inside.pos[("DOGE-USDT", "long")] and not at.held()


def test_a_copy_older_than_the_list_is_still_closed(inside):
    storage.save(copytrade.STATE, {"signals": []})
    inside.post("DOGE kapattım", status="closed")
    assert not inside.pos[("DOGE-USDT", "long")] and not copytrade._load()["signals"][0]["open"]


def test_the_price_touching_the_stop_does_not_end_a_copy_he_holds(word, monkeypatch):
    monkeypatch.undo()
    storage.save(at.STATE, {"mode": "live", "held": {"DOGE-USDT|long": {"trader": "Beta", "entries": 1, "notional": 25}}})
    old = {"open": True, "entry": 0.1, "t": at.time.time() - 7200, "stop": 0.08, "side": "long", "trader": "Beta"}
    storage.save(copytrade.STATE, {"signals": [dict(old, symbol="DOGE-USDT"), dict(old, symbol="INJ-USDT")]})
    monkeypatch.setattr(bingx, "_get", lambda *a, **k: [{"low": 0.07, "high": 0.1, "time": at.time.time() * 1000}])
    copytrade._expire()
    assert [s["open"] for s in copytrade._load()["signals"]] == [True, False]
    storage.save(at.STATE, {})


def test_he_is_told_to_close_what_he_opened_by_hand(word):
    """28 Dec: he holds the first trader's short by hand and waits for his close; the message said nothing about it."""
    storage.save(copytrade.STATE, {"signals": [{"trader": "Alfa", "symbol": "DOGE-USDT", "side": "long", "open": True, "entry": 0.1,
                                                "size": None, "t": at.time.time(), "stop": None}]})
    word.pos[("DOGE-USDT", "long")] = 50
    word.reads.update(status="open", closed_pct=50)
    copytrade.auto(["a card"], "DOGE yarısını kapattım", "trader_Alfa", word.said.append)
    assert "yarısı" not in word.said[-1] and "%50" in word.said[-1] and "sende elle açık" in word.said[-1]
    word.reads.update(status="closed", closed_pct=None)
    copytrade.auto(["a card"], "DOGE kapattım", "trader_Alfa", word.said.append)
    assert "Alfa DOGE LONG işlemini kapattı" in word.said[-1] and "🚨" in word.said[-1] and "sen kapat" in word.said[-1]
    assert word.pos[("DOGE-USDT", "long")] == 50 and not word.entries()


def test_with_the_automatic_part_off_he_is_told_the_copy_stays(inside):
    inside.tell("trade dur")
    inside.post("DOGE kapattım", status="closed")
    assert inside.pos[("DOGE-USDT", "long")] and "trade kapat DOGE" in inside.said[-1]
    assert "Kapatıyorum: DOGE LONG" == inside.tell("trade kapat DOGE") and not inside.pos[("DOGE-USDT", "long")]


def test_one_copy_can_be_closed_alone(inside):
    storage.save(copytrade.STATE, {"signals": []})
    inside.post(symbol="INJ", side="short", entry="20", stop="22", target=None)
    inside.tell("trade gir INJ")
    assert len(at.held()) == 2
    assert "ETH'de benim açtığım pozisyon yok" in inside.tell("trade kapat ETH") and len(at.held()) == 2
    for said in ("inj'yi kapat", "INJ short kapat", "injyi kapatabilirsin", "close the inj trade"):
        assert inside.tell(said).endswith("👉 *trade kapat INJ*") and len(at.held()) == 2
    for said in ("spotify kapat", "inj'yi kapatma", "injective kapandı mı"):
        assert inside.tell(said) == "Fine, sir."
    assert inside.tell("trade kapat inj") == "Kapatıyorum: INJ SHORT"
    assert at.held() == {"DOGE-USDT|long"} and not inside.pos[("INJ-USDT", "short")] and inside.pos[("DOGE-USDT", "long")]
    assert inside.tell("işlem kapat") == "Kapatıyorum: DOGE LONG" and not at.held()
    assert "dokunmam" in inside.tell("trade kapat")


def test_a_filled_order_whose_position_shows_late_is_not_lost(word, monkeypatch):
    real, looks = bingx._positions, []
    monkeypatch.setattr(at, "_position", lambda sym, side, hedge: (0.0, 0.0))
    word.post()
    word.tell("trade gir DOGE")
    assert not at.held() and at._load()["pending"] and "tekrar bakacağım" in word.said[-1]
    monkeypatch.setattr(at, "_position", lambda sym, side, hedge: looks.append(1) or (word.pos[(sym, side)], word.prices[sym]))
    _rounds(word.said)
    assert at.held() == {"DOGE-USDT|long"} and not at._load()["pending"] and "açıldı" in word.said[-1] and real


def test_reading_is_tried_again_and_orders_are_not(monkeypatch):
    tried = []

    def once(method, path, params):
        tried.append(method)
        raise urllib.error.URLError("down")
    monkeypatch.setattr(at, "_call_once", once)
    monkeypatch.setattr(at.time, "sleep", lambda s: None)
    for method, n in (("GET", 3), ("POST", 1), ("DELETE", 1)):
        tried.clear()
        with pytest.raises(urllib.error.URLError):
            at._call(method, "/x")
        assert len(tried) == n


def test_a_target_on_the_wrong_side_does_not_stop_the_order(word):
    word.post(target="0.09")                                                                 # a long above its target
    word.tell("trade gir DOGE")
    assert len(word.entries()) == 1 and "takeProfit" not in word.entries()[0]


def test_a_message_that_fails_does_not_cost_the_order(word):
    def broken(text):
        raise OSError("bridge")
    copytrade.auto(["a card"], "DOGE long", "trader_Alfa", broken)
    assert len(word.entries()) == 1


def test_an_order_that_closed_nothing_is_not_called_closed(inside, monkeypatch):
    real = at._place
    monkeypatch.setattr(at, "_place", lambda o: ("77", None))                                # accepted, but the position stays
    inside.post("DOGE kapattım", status="closed")
    assert at.held() and at._load()["closing"] and "hâlâ açık görünüyor" in inside.said[-1] and inside.stops("DOGE-USDT")
    monkeypatch.setattr(at, "_place", real)
    _rounds(inside.said)
    assert not at.held() and not inside.pos[("DOGE-USDT", "long")]


def test_a_trade_being_closed_is_not_put_back_on_the_list(inside, monkeypatch):
    monkeypatch.setattr(at, "_spawn", lambda *a: None)
    inside.post("DOGE kapattım", status="closed")
    copytrade._keep_held()
    assert not inside.asked_open()


def test_the_watcher_does_all_its_jobs_even_when_one_breaks(monkeypatch):
    done = []

    class Stop(BaseException):
        pass

    def job(name, error=None):
        def run(notify):
            done.append(name)
            if error:
                raise error
        run.__name__ = name
        return run
    monkeypatch.setattr(at, "_recover", job("recover", OSError("x")))
    monkeypatch.setattr(at, "_reclose", job("reclose", ValueError("x")))
    monkeypatch.setattr(at, "_sync", job("sync"))
    monkeypatch.setattr(at, "_cut_off", job("cut off"))
    monkeypatch.setattr(at.time, "sleep", lambda s: (_ for _ in ()).throw(Stop()))
    with pytest.raises(Stop):
        at._watch(print)
    assert done == ["recover", "reclose", "sync", "cut off"]


# ---------------------------------------------------------------- 28 Dec: the coin called just "H"
@pytest.fixture
def letter(word, monkeypatch):
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [INJ, CHEAP, ETH, DOGE, dict(DOGE, symbol="H-USDT")])
    word.prices["H-USDT"] = 0.1
    return word


def test_a_coin_with_a_one_letter_name_is_entered_and_closed_by_command(letter):
    """"trade gir H" fitted no command, and the model answered that it had decided not to enter."""
    letter.post("H long", symbol="H")
    assert "yaz: *trade gir H*" in letter.said[-1]
    assert "👍 Beta: H LONG" in letter.tell("trade gir H") and at.held() == {"H-USDT|long"}
    assert letter.tell("h'yi kapat").endswith("👉 *trade kapat H*") and len(at.held()) == 1
    assert letter.tell("hadi kapat") == "Fine, sir."                                      # "hadi" is not the coin H
    assert letter.tell("trade kapat h") == "Kapatıyorum: H LONG" and not at.held()


def test_the_trader_closing_a_one_letter_coin_closes_the_copy(letter):
    letter.post("H long", symbol="H")
    letter.tell("trade gir H")
    letter.post("H kapattım", status="closed")
    assert not letter.pos[("H-USDT", "long")] and "ben de çıktım" in letter.said[-1]


def test_a_line_by_hand_takes_a_one_letter_coin(letter):
    assert "H" in letter.tell("trade H long giriş 0.1 stop 0.08") and "Fine" not in letter.tell("trade H long giriş 0.1 stop 0.08")
    assert not letter.entries()


@pytest.mark.parametrize("said", ["trade gir ARC LONG", "trade gir BTC-USDT", "trade kapat arc hemen", "trade dur bakalım",
                                  "işlem kapat onu lütfen", "trade canlı yap"])
def test_a_trade_command_that_is_not_exact_never_reaches_the_model(word, said):
    word.post()
    before = at.mode()
    assert word.tell(said).startswith("Bu komutu anlamadım, hiçbir şey açmadım")
    assert not word.entries() and at.mode() == before


def test_questions_about_the_commands_still_reach_the_model(word):
    for said in ("trade kapat ne yapıyor?", "trade gir komutunu ne zaman yazmam gerekiyor bana biraz anlat", "bugün hangi trade iyi"):
        assert word.tell(said) == "Fine, sir."


def test_a_one_letter_name_hides_nothing_in_a_comment(letter, comments, monkeypatch):
    """The coin's own name is taken out before the check for claims; the coin A must not be taken out of "açtım"."""
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [dict(DOGE, symbol="A-USDT")])
    letter.prices["A-USDT"] = 0.1
    _market(monkeypatch)
    _say(letter, monkeypatch, "Güzel duruyor, hemen açtım.")
    letter.post("A long", symbol="A")
    assert "açtım" not in letter.said[-1] and "A LONG yorumum:" in letter.said[-1]


# ---------------------------------------------------------------- the same trade told in two chats (28 Dec: his own channel)
@pytest.fixture
def two(word, monkeypatch):
    word.reads = {"symbol": "DOGE", "side": "short", "status": "open", "entry": "0.1", "stop": None, "target": None, "leverage": "10",
                  "new": True}
    clock = [0.0]
    real = copytrade.time.time
    monkeypatch.setattr(copytrade.time, "time", lambda: real() + clock[0])

    def post(src, text="DOGE short", after=0, **kw):
        clock[0] += after
        word.reads.update(kw)
        copytrade.auto(["a card"], text, "trader_Alfa", word.said.append, src=src)
    word.where = post
    word.later = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    word.size = lambda: word.pos.get(("DOGE-USDT", "short"), 0)
    return word


def test_one_card_in_two_chats_is_one_trade(two):
    two.where("group")
    two.where("channel", after=3600)
    assert len(two.entries()) == 1 and at._load()["held"]["DOGE-USDT|short"]["entries"] == 1


@pytest.mark.parametrize("second, after", [("channel", 3 * 3600), ("group", 600)])
def test_told_in_words_first_and_then_with_its_card(two, second, after):
    """Without an entry in the words, a card 2% away looked like a second entry, and the position was doubled."""
    two.where("group", "DOGE short girdim", entry=None)
    two.where(second, after=after, entry="0.102")
    assert len(two.entries()) == 1
    assert [s["entry"] for s in copytrade._load()["signals"] if s["symbol"] == "DOGE-USDT"] == [0.102]


def test_words_first_and_a_new_card_much_later_is_a_new_entry(two):
    two.where("group", "DOGE short girdim", entry=None)
    two.where("group", after=3600, entry="0.102")
    assert len(two.entries()) == 2                                  # the same chat, an hour later: he went in again


def test_a_card_of_another_account_right_after_is_the_same_trade(two):
    two.where("group", size="1000")
    two.where("channel", after=300, entry="0.102")
    assert len(two.entries()) == 1 and "başka yerde farklı rakamla" in two.said[-1]
    two.where("channel", after=3600, entry="0.1025")
    assert len(two.entries()) == 1                                  # its own entry of before, a little better read
    two.prices["DOGE-USDT"] = 0.107
    two.where("channel", after=60, entry="0.107")
    assert len(two.entries()) == 2                                  # a real new entry, also when only told there


def test_sizes_of_two_accounts_are_not_compared(two):
    raw = {"size_value": "1000", "size_unit": "USDT"}
    old = {"entry": 0.1, "size": 1000.0}
    assert copytrade._change(old, {"their_entry": 0.1, "size": 400.0}) == ("cut", 0.6)      # what it would be in the same chat
    two.where("group", **raw)
    with storage.lock(copytrade.STATE):
        st = copytrade._load()
        st["signals"][-1]["size"] = 1000.0
        copytrade._save(st)
    whole = two.size()
    two.later(3600)
    it = {"name": "DOGE", "side": "short", "closed": False, "trader": "Alfa", "their_entry": 0.1, "size": 400.0, "new": None, "stop": None,
          "stop_pct": None, "target": None, "leverage": 10, "misread": False, "reason": ""}
    actions = []
    copytrade._handle([dict(it)], two.prices, 200.0, True, actions, src="channel")
    assert not actions and two.size() == whole and copytrade._load()["signals"][-1]["size"] == 1000.0
    copytrade._handle([dict(it)], two.prices, 200.0, True, actions, src="group")
    assert actions[0][0] == "reduce" and actions[0][3] == pytest.approx(0.6)


def test_the_size_of_the_other_account_is_not_kept(two):
    """No size on the first card: the one of the other chat must not become the measure for the next card here."""
    two.where("group")
    two.later(3600)
    it = {"name": "DOGE", "side": "short", "closed": False, "trader": "Alfa", "their_entry": 0.1, "size": 1000.0, "new": None, "stop": None,
          "stop_pct": None, "target": None, "leverage": 10, "misread": False, "reason": ""}
    actions = []
    copytrade._handle([dict(it)], two.prices, 200.0, True, actions, src="channel")
    copytrade._handle([dict(it, size=400.0)], two.prices, 200.0, True, actions, src="group")
    assert not actions and copytrade._load()["signals"][-1]["size"] == 400.0


def test_a_half_closed_in_two_chats_is_one_half(two):
    two.where("group")
    whole = two.size()
    two.where("group", "yarısını kapattım", closed_pct=50, new=None)
    half = two.size()
    two.where("channel", "yarısını kapattım", after=3 * 3600)
    assert half == pytest.approx(whole / 2, rel=0.02) and two.size() == half
    two.where("channel", "yarısını kapattım", after=7 * 3600)
    assert two.size() < half                                        # much later it is another one


def test_a_late_card_of_a_closed_trade_opens_nothing(two):
    two.where("group")
    two.where("group", "kapattım", status="closed")
    assert not two.size()
    two.where("channel", after=1800, status="open")
    assert len(two.entries()) == 1 and "kapattığı işlemin kartını" in two.said[-1]
    two.where("channel", after=60, entry="0.1015")
    assert len(two.entries()) == 2                                  # another entry: really a new trade


def test_the_same_chat_may_open_the_same_trade_again(two):
    two.where("group")
    two.where("group", "kapattım", status="closed")
    two.where("group", "yeniden DOGE short", after=1800, status="open")
    assert len(two.entries()) == 2


def test_a_close_told_only_in_the_other_chat_closes(two):
    two.where("group")
    two.where("channel", "DOGE kapattım", after=600, status="closed")
    assert not two.size() and "ben de çıktım" in two.said[-1]


# ---------------------------------------------------------------- a coin BingX closes to bots, a trade that has ended
@pytest.fixture
def shut(word, monkeypatch):
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [INJ, dict(DOGE, apiStateOpen="false")])
    return word


def test_a_coin_closed_to_bots_is_said_at_once_with_the_quantity_for_doing_it_by_hand(shut):
    """28 Dec: the card said "write trade gir", he wrote it, and only then came out that BingX lets no bot in."""
    shut.post()
    card = shut.said[0]
    assert "🔒 BingX bu coini botlara kapatmış" in card and "trade gir" not in card and "Giriyorum" not in card
    assert "*247 adet DOGE*" in card and "Beta kapatınca sana yazarım" in card and "uzaklaşmış" not in card
    status = shut.tell("trade durum")
    assert "*ben girmedim* · BingX bota kapatmış" in status and "trade gir DOGE" not in status
    now = copytrade.NOW()                      # 29 Dec: asked on the laptop, it offered to prepare a coin BingX lets no bot into
    assert "BingX lets no bot trade these" in now and now.count("DOGE long (Beta)") == 1 and "he can let you in" not in now
    shut.prices["DOGE-USDT"] = 0.11
    card = shut.tell("trade gir DOGE")
    assert "🔒" in card and "%10.0 uzaklaşmış" in card and "*225 adet DOGE*" in card and "👍" not in card
    assert not shut.entries()


def test_the_copied_traders_trade_in_such_a_coin_is_told_and_not_opened(shut):
    shut.reads.update(side="short", stop=None, target=None)
    copytrade.auto(["a card"], "DOGE short", "trader_Alfa", shut.said.append)
    assert "🔒" in shut.said[0] and "Alfa kapatınca" in shut.said[0] and "Giriyorum" not in shut.said[0]
    assert "açmadım, BingX bu kontratta" in shut.said[-1] and not shut.entries()


def test_a_contract_list_that_cannot_be_read_blocks_nothing(word, monkeypatch):
    def broken():
        raise RuntimeError("down")
    monkeypatch.setattr(copytrade, "_contract_rows", broken)
    assert not at.blocked("DOGE-USDT")
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [])
    assert not at.blocked("DOGE-USDT")
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [dict(DOGE, status=0)])
    assert at.blocked("DOGE-USDT")


@pytest.mark.parametrize("how, words", [("stop loss", "stop oldu"), ("take profit", "hedefe değdi"), ("liquidated", "likit oldu"),
                                        ("", "kapandı")])
def test_a_trade_that_ended_is_not_shown_as_never_entered(word, how, words):
    """28 Dec: FRAX had hit its stop, and the status said "ben girmedim" and offered to go in again."""
    word.post()
    word.tell("trade gir DOGE")
    word.pos.clear()
    storage.save(at.STATE, dict(at._load(), held={}))

    def closed(side, ago):
        storage.save(bingx.STATE, {"last_closed": [{"symbol": "DOGE-USDT", "side": side, "how": how, "net": -3.24,
                                                    "ts": (copytrade.time.time() - ago) * 1000}]})
    closed("long", 3600)                                             # an older trade in the coin says nothing about this one
    assert "*ben girmedim*" in word.tell("trade durum") and "DOGE" in copytrade.NOW()
    closed("short", -60)
    assert "*ben girmedim*" in word.tell("trade durum")
    closed("long", -60)
    status = word.tell("trade durum")
    assert "*içindeydik, %s* (" % words in status and "-3.24 USDT)" in status and "girmedim" not in status and "trade gir" not in status
    assert "DOGE" not in copytrade.NOW()
    storage.save(bingx.STATE, {})


def test_the_status_lists_what_closed_with_the_sum(word):
    now = copytrade.time.time() * 1000

    def row(sym, side, how, net, days):
        return {"symbol": sym + "-USDT", "side": side, "how": how, "net": net, "ts": now - days * 86400000}
    storage.save(bingx.STATE, {"last_closed": [row("OLD", "long", "", 50.0, 8), row("INJ", "long", "take profit", 5.0, 2),
                                               row("FRAX", "short", "stop loss", -3.24, 0.1)]})
    lines = word.tell("trade durum").splitlines()
    i = next(n for n, x in enumerate(lines) if x.startswith("🏁"))
    assert lines[i] == "🏁 *Son 7 günde kapananlar*: 2 işlem, toplam *+1.76 USDT*"
    assert lines[i + 1].startswith("❌ FRAX SHORT · stop oldu · ") and lines[i + 1].endswith(" · -3.24 USDT")
    assert lines[i + 2].startswith("✅ INJ LONG · hedefe değdi · ") and "OLD" not in "".join(lines)
    storage.save(bingx.STATE, {"last_closed": [row("C%d" % n, "long", "", -1.0, 0.1) for n in range(9)]})
    status = word.tell("trade durum")
    assert "9 işlem, toplam *-9.00 USDT*" in status and status.count("❌") == 6 and "(+3 işlem daha)" in status
    storage.save(bingx.STATE, {})
    assert "🏁" not in word.tell("trade durum")
    storage.save(bingx.STATE, {"last_closed": [dict(row("FRAX", "short", "", -2.39, 0.1), known=False)]})
    assert "-2.39 USDT tahmini" in word.tell("trade durum")                                    # not booked by BingX yet
    storage.save(bingx.STATE, {})


@pytest.mark.parametrize("first, second", [("group", "channel"), ("channel", "group")])
def test_an_addition_minutes_after_the_entry_is_copied_once_whoever_tells_it_first(two, first, second):
    """29 Dec: with both chats read, an addition within half an hour of the entry was taken for the entry told again."""
    two.where(first)
    two.where(second, after=20)
    whole = two.size()
    two.prices["DOGE-USDT"] = 0.11
    two.where(second, "DOGE ekledim", after=600, entry="0.105", new=None)
    more = two.size()
    assert more > whole and at._load()["held"]["DOGE-USDT|short"]["entries"] == 2
    two.where(first, "DOGE eklendi", after=60)
    two.where(first, "DOGE hala", after=7200)
    assert two.size() == more and len(two.entries()) == 2


def test_the_whole_chain_from_two_telegram_chats_to_the_exchange(word, monkeypatch):
    """Message -> reading -> card -> order -> addition -> part close -> close, each told in both chats."""
    import asyncio
    import datetime
    from jarvis.skills import telegram_watch as tw

    async def direct(f, *a, **k):
        return f(*a, **k)
    monkeypatch.setattr(tw.asyncio, "to_thread", direct)
    group = {"id": -100, "title": "Grup", "topics": [40]}
    channel = {"id": -200, "title": "Gunluk", "topics": [], "trader": "Alfa"}
    storage.save(tw.STATE, {"-100": 0, "-200": 0})
    tw._tries.clear()
    posts = {-100: [], -200: []}

    class Client:
        async def iter_messages(self, entity, min_id, limit):
            for x in reversed(posts[entity]):
                if x.id > min_id:
                    yield x

    def say(chat, text, who, **reads):
        word.reads = dict({"symbol": "DOGE", "side": "short", "status": "open", "entry": None, "stop": None, "target": None,
                           "leverage": "10", "new": True, "closed_pct": None}, **reads)
        posts[chat["id"]].append(types.SimpleNamespace(
            id=len(posts[chat["id"]]) + 1, message=text, photo=None, document=None, file=None, grouped_id=None, sender_id=7,
            chat_id=chat["id"], post_author=None, sender=types.SimpleNamespace(username=who, first_name=""), is_reply=False,
            reply_to=types.SimpleNamespace(forum_topic=True, reply_to_top_id=None, reply_to_msg_id=40) if chat is group else None,
            date=datetime.datetime.now(datetime.timezone.utc)))
        asyncio.run(tw._check(Client(), chat, chat["id"], None if chat is channel else set(), word.said.append))
        return word.pos.get(("DOGE-USDT", "short"), 0)

    opened = say(channel, "$DOGE short", "gunluk", entry="0.1")
    assert opened and at.held() == {"DOGE-USDT|short"} and at._load()["held"]["DOGE-USDT|short"]["trader"] == "Alfa"
    assert say(group, "$DOGE short", "trader_Alfa", entry="0.1") == opened
    word.prices["DOGE-USDT"] = 0.11
    more = say(group, "$DOGE ekledim, ortalamam 0.105$", "trader_Alfa", entry="0.105", new=None)
    assert more > opened and say(channel, "$DOGE ekledim, ortalamam 0,105", "gunluk", entry="0.105", new=None) == more
    half = say(channel, "$DOGE yarısını kapattım", "gunluk", closed_pct=50, new=None)
    assert half == pytest.approx(more / 2, rel=0.02)
    assert say(group, "$DOGE yarısını kapattım", "trader_Alfa", closed_pct=50, new=None) == half
    assert not say(group, "$DOGE kapattım", "trader_Alfa", status="closed") and not at.held()
    said = len(word.said)
    assert not say(channel, "$DOGE kapattım", "gunluk", status="closed") and len(word.said) == said
    entries = len(word.entries())
    say(group, "$INJ short", "trader_Beta", symbol="INJ", entry="20")
    assert len(word.entries()) == entries and "trade gir INJ" in word.said[-1]


def test_the_model_is_told_whether_the_stop_really_is_on_the_exchange(word, monkeypatch):
    """29 Dec: "HOME has no stop loss set on the exchange" was said before he went to sleep, and it was not true."""
    monkeypatch.setattr(at, "_stops", {})
    monkeypatch.setattr(at, "_bare", {})
    word.post()
    word.tell("trade gir DOGE")
    assert "DOGE long (stop not looked at lately" in copytrade.NOW()
    at._sync(word.said.append)
    assert "DOGE long (its stop 0.08 is a real order on BingX, seen there 0 s ago)" in copytrade.NOW()
    monkeypatch.setattr(at, "_guards", lambda *a: [])
    said = len(word.said)
    for n in range(2):
        at._sync(word.said.append)
        assert "is a real order" in copytrade.NOW()                 # one or two empty answers are not a missing stop
    at._sync(word.said.append)
    assert "NO STOP seen on BingX" in copytrade.NOW() and "stopu görünmüyor" in word.said[-1] and len(word.said) == said + 1
    now = at.time.time()
    at._stops["DOGE-USDT|long"] = (0.08, now)
    monkeypatch.setattr(at.time, "time", lambda: now + 400)
    assert "seen there 400 s ago" in copytrade.NOW()                 # BingX answered nothing for 5 minutes: still a real order
    monkeypatch.setattr(at.time, "time", lambda: now + 1000)
    assert "stop not looked at lately (that does not mean there is none)" in copytrade.NOW()


def test_a_chat_that_was_silent_for_hours_tells_news(two):
    two.where("group")
    two.prices["DOGE-USDT"] = 0.11
    two.where("channel", after=2 * 3600, entry="0.11")
    assert len(two.entries()) == 2                                  # another entry at the price of now, told only there


def test_an_addition_with_the_numbers_of_his_other_account_is_still_one(two):
    two.where("group")
    two.where("channel", after=20)
    two.prices["DOGE-USDT"] = 0.11
    two.where("channel", "DOGE ekledim", after=600, entry="0.105", new=None)
    more = two.size()
    two.where("group", "DOGE ekledim", after=60, entry="0.107")
    assert two.size() == more and len(two.entries()) == 2 and "başka yerde farklı rakamla" in two.said[-1]


def test_an_addition_shown_hours_later_in_the_other_chat_is_known(two):
    two.where("group")
    two.where("channel", after=20)
    two.prices["DOGE-USDT"] = 0.11
    two.where("channel", "DOGE ekledim", after=600, entry="0.105", new=None)
    more = two.size()
    said = len(two.said)
    two.where("group", "DOGE durum", after=3 * 3600)
    assert two.size() == more and len(two.entries()) == 2 and len(two.said) == said + 1 and "hiçbir şey yapmadım" in two.said[-1]


def _card(two, src, entry, size=None, after=0):
    """A card with a size, as the reader hands it over (sizes are not in the short answers of this file)."""
    two.later(after)
    it = {"name": "DOGE", "side": "short", "closed": False, "trader": "Alfa", "their_entry": entry, "size": size, "new": None, "stop": None,
          "stop_pct": None, "target": None, "leverage": 10, "misread": False, "reason": ""}
    actions = []
    out = copytrade._handle([it], two.prices, 200.0, True, actions, src=src)
    return [a[0] for a in actions], out


@pytest.mark.parametrize("entry", [0.105, None])
def test_a_cut_is_never_taken_for_the_same_trade_told_again(two, entry):
    two.where("group")
    two.where("channel", after=20)
    assert _card(two, "group", 0.1, 1000.0) == ([], [])
    two.prices["DOGE-USDT"] = 0.11
    assert _card(two, "channel", 0.105, after=600)[0] == ["add"]
    assert _card(two, "group", entry, 400.0, after=60)[0] == ["reduce"]      # the group did not tell the addition: a cut still counts


def test_a_slightly_different_reading_of_a_known_entry_is_no_addition(two):
    two.where("group")
    two.where("channel", after=20)
    two.prices["DOGE-USDT"] = 0.11
    assert _card(two, "channel", 0.105, after=600)[0] == ["add"]
    assert _card(two, "group", 0.10489, after=3 * 3600) == ([], [])          # close to the new average
    assert _card(two, "group", 0.1002, after=60)[0] == []                    # an old card of his again
    assert _card(two, "group", 0.105, after=60) == ([], [])                  # and the newest one: still no second addition


def test_trades_stored_before_two_chats_were_read_are_closed_and_cut_as_ever(word):
    """The state on the server tonight: signals without the new fields, a copy held for the second trader."""
    now = at.time.time()
    storage.save(copytrade.STATE, {"signals": [
        {"trader": "Beta", "symbol": "DOGE-USDT", "side": "short", "open": True, "entry": 0.1, "size": None, "t": now - 5 * 3600,
         "stop": None},
        {"trader": "Alfa", "symbol": "INJ-USDT", "side": "short", "open": True, "entry": 20.0, "size": 600000.0, "t": now - 80 * 3600,
         "stop": None}]})
    storage.save(at.STATE, dict(at._load(), held={"DOGE-USDT|short": {"entries": 1, "notional": 24.0, "trader": "Beta", "stop": 0.2}}))
    word.pos[("DOGE-USDT", "short")] = 240.0
    word.reads = {"symbol": "DOGE", "side": "short", "status": "open", "entry": "0.1", "leverage": "10", "new": None}
    copytrade.auto(["a card"], "DOGE hala açık", "trader_Beta", word.said.append, src="-100")
    assert not word.entries() and word.pos[("DOGE-USDT", "short")] == 240.0
    word.reads.update(closed_pct=50, entry=None)
    copytrade.auto(["a card"], "DOGE yarısını kapattım", "trader_Beta", word.said.append, src="-100")
    assert word.pos[("DOGE-USDT", "short")] == 120.0
    word.reads.update(closed_pct=None, status="closed")
    copytrade.auto(["a card"], "DOGE kapattım", "trader_Beta", word.said.append, src="-100")
    assert not word.pos[("DOGE-USDT", "short")] and not at.held() and "ben de çıktım" in word.said[-1]


# ---------------------------------------------------------------- the last look before it runs by itself for weeks (29 Dec)
def test_an_addition_after_the_price_moved_is_not_taken_for_too_big(ex):
    """What he had is worth more in USDT by then, and part of the new position was closed again as "too big"."""
    run(plan(weight=.2, stop=40.0, post="a"))
    ex.prices["INJ-USDT"] = 25.0
    said = run(plan(kind="add", entry=25.0, weight=.2, stop=40.0, post="b"))
    assert ex.pos[("INJ-USDT", "short")] == pytest.approx(2.1) and len(said) == 1 and "2. giriş" in said[0]


def test_an_addition_that_really_came_out_too_big_is_cut_back(ex):
    run(plan(weight=.2, stop=40.0, post="a"))
    real = ex._fill

    def double(o):
        real(o)
        if o["type"] == "LIMIT":
            ex.pos[("INJ-USDT", "short")] += 5
    ex._fill = double
    said = run(plan(kind="add", weight=.2, stop=40.0, post="b"))
    assert "fazlası" in said[0] and ex.pos[("INJ-USDT", "short")] <= 2.4 * at.SLACK * 1.03


def _busy_cancel(ex, times):
    real, left = ex.call, [times]

    def call(m, pa, p=None):
        if m == "DELETE" and left[0]:
            left[0] -= 1
            raise at.BingXError(110500, "Order system busy")
        return real(m, pa, p)
    ex.call = call


def test_a_cancel_that_bingx_refused_is_tried_until_it_is_done(ex):
    """Without that the order was left waiting beside the market order that replaced it: twice the position."""
    ex.fill = False
    _busy_cancel(ex, 2)
    said = run(plan())
    assert ex.orders["1000"]["status"] == "CANCELLED" and "açıldı" in said[-1] and len(ex.entries()) == 2


def test_an_order_that_cannot_be_cancelled_is_not_replaced_but_looked_after(ex):
    ex.fill = False
    _busy_cancel(ex, 7)
    with pytest.raises(RuntimeError, match="iptal edemedim"):
        run(plan())
    assert len(ex.entries()) == 1 and at._load()["pending"]
    said = []
    ex._fill(ex.orders["1000"])                                  # it fills while nobody can cancel it
    at._recover(said.append)
    assert "açıldı" in said[0] and at.held() == {"INJ-USDT|short"} and not at._load()["pending"]


def test_a_waiting_order_found_after_a_crash_is_cancelled_even_when_bingx_is_busy(ex, monkeypatch):
    ex.fill = False
    crash(ex, monkeypatch, "_wait_fill")
    _busy_cancel(ex, 6)
    said = []
    at._recover(said.append)
    assert not said and at._load()["pending"]                    # not "it was not filled" while it can still fill
    at._recover(said.append)
    assert ex.orders["1000"]["status"] == "CANCELLED" and "girmedim" in said[0]


@pytest.mark.parametrize("kind", ["add", "again", "open"])
def test_an_empty_answer_while_entering_never_forgets_an_open_copy(ex, monkeypatch, kind):
    run(plan())
    monkeypatch.setattr(bingx, "_positions", lambda: [])
    said = run(plan(kind=kind, entry=20.0, post="x"))
    assert at.held() == {"INJ-USDT|short"} and ex.stops("INJ-USDT") and len(ex.entries()) == 1 and "emin olamadım" in said[0]


def test_a_position_that_shows_again_is_added_to(ex, monkeypatch):
    run(plan(weight=.2))
    answers = [[], [], [], []]
    monkeypatch.setattr(bingx, "_positions", lambda: answers.pop() if answers else ex.positions())
    assert "2. giriş" in run(plan(kind="add", weight=.2, post="x"))[-1]


def test_the_next_trade_is_not_hit_by_what_is_left_of_the_old_one(ex):
    """Its close was still waiting to be done when the target was hit, and the stop of the old trade was left on BingX."""
    run(plan())
    run(plan("ETH-USDT", entry=3000, stop=3300, weight=.5, post="e"))
    at._wish("INJ-USDT", "short", "Alfa kapattı")
    ex.pos[("INJ-USDT", "short")] = 0
    old = ex.stops("INJ-USDT")[0]
    assert "1. giriş" in run(plan(post="new", stop=22.0))[-1]
    said = []
    at._reclose(said.append)
    assert ex.pos[("INJ-USDT", "short")] and not said and old["status"] == "CANCELLED" and len(ex.stops("INJ-USDT")) == 1


def test_nothing_is_opened_beside_a_position_that_is_being_closed(ex):
    run(plan())
    at._wish("INJ-USDT", "short", "Alfa kapattı")
    for kind in ("add", "again", "open"):
        assert "daha kapanmadı" in run(plan(kind=kind, post=kind))[0]
    assert len(ex.entries()) == 1


@pytest.mark.parametrize("hedge", [False, True])
def test_the_stop_still_works_after_a_partial_close(ex, hedge):
    """The stop of the entry is for the old amount, and BingX refuses closing orders larger than the position."""
    ex.hedge = hedge
    for d in (at._fitted, at._bare, at._missing):
        d.clear()
    run(plan())
    at._sync(lambda t: None)
    assert len(ex.stops("INJ-USDT")) == 1                        # it fits: nothing is added
    at._reduce("INJ-USDT", "short", .5, lambda t: None)
    for _ in range(4):
        at._sync(lambda t: None)
    old, new = ex.stops("INJ-USDT")
    assert new["closePosition"] == "true" and float(new["stopPrice"]) == old["stopPrice"] == 21 and "reduceOnly" not in new
    ex.stopped()
    assert ex.pos[("INJ-USDT", "short")] == 0


def test_a_stop_bingx_does_not_take_leaves_the_old_one_and_is_not_tried_for_ever(ex, monkeypatch):
    at._fitted.clear()
    run(plan())
    at._reduce("INJ-USDT", "short", .5, lambda t: None)
    asked, said = [], []
    monkeypatch.setattr(at, "_place", lambda o: (asked.append(o), (None, "BingX 110406: a stop exists"))[1])
    for _ in range(6):
        at._sync(said.append)
    assert len(asked) == 3 and len(ex.stops("INJ-USDT")) == 1 and not said and at.held()


def test_the_nearest_stop_covers_the_rest(ex):
    at._fitted.clear()
    run(plan(weight=.4, stop=30.0))
    run(plan(kind="add", weight=.4, stop=22.0, post="b"))
    at._reduce("INJ-USDT", "short", .3, lambda t: None)
    at._sync(lambda t: None)
    assert [float(o["stopPrice"]) for o in ex.stops("INJ-USDT") if o.get("closePosition")] == [22.0]


def test_a_fill_that_races_the_cancel_is_not_bought_twice(ex):
    ex.fill = False
    real = ex.call

    def call(m, pa, p=None):
        if m == "DELETE" and ex.orders[str(p["orderId"])]["type"] == "LIMIT":
            ex._fill(ex.orders[str(p["orderId"])])
            raise at.BingXError(109421, "The specified order does not exist")
        return real(m, pa, p)
    ex.call = call
    said = run(plan())
    assert len(ex.entries()) == 1 and ex.pos[("INJ-USDT", "short")] == 6.2 and "açıldı" in said[-1]


def test_a_stop_over_the_whole_position_needs_no_second_one(ex):
    at._fitted.clear()
    run(plan())
    ex._new({"symbol": "INJ-USDT", "type": "STOP_MARKET", "stopPrice": 20.5, "quantity": 1, "positionSide": "BOTH",
             "closePosition": "true"})
    for _ in range(3):
        at._sync(lambda t: None)
    assert len(ex.stops("INJ-USDT")) == 2                        # he put it there in the app


def test_a_stop_that_could_not_be_removed_does_not_close_the_next_trade(ex):
    run(plan())
    _busy_cancel(ex, 1)
    said = []
    at._close("INJ-USDT", "short", said.append, "Alfa kapattı")
    assert "kapatıldı" in said[0] and len(ex.stops("INJ-USDT")) == 1          # BingX was busy: it is still there
    run(plan(post="new", stop=23.0))
    assert [float(o["stopPrice"]) for o in ex.stops("INJ-USDT")] == [23.0]


@pytest.mark.parametrize("far", [6.2, 9.0])
def test_his_own_stop_beside_the_one_of_the_entry_is_left_alone(ex, far):
    at._fitted.clear()
    run(plan())
    ex.stops("INJ-USDT")[0]["origQty"] = str(far)
    ex._new({"symbol": "INJ-USDT", "type": "STOP_MARKET", "stopPrice": 20.5, "quantity": 6.2, "positionSide": "BOTH"})
    for _ in range(3):
        at._sync(lambda t: None)
    assert len(ex.stops("INJ-USDT")) == 2                        # a third one would stay behind when he moves his


@pytest.mark.parametrize("first, second", [(21.0, 22.0), (22.0, 22.0)])
def test_a_smaller_stop_reached_first_leaves_nothing_behind(ex, first, second):
    """The larger one fits the position until the smaller one has closed a part of it."""
    at._fitted.clear()
    run(plan())
    for o in ex.stops("INJ-USDT"):
        o["status"] = "CANCELLED"
    for px, q in ((first, 6.1), (second, 6.2)):
        ex._new({"symbol": "INJ-USDT", "type": "STOP_MARKET", "stopPrice": px, "quantity": q, "positionSide": "BOTH"})
    at._sync(lambda t: None)
    ex.stopped()
    assert ex.pos[("INJ-USDT", "short")] == 0


def test_an_addition_beyond_the_limit_is_called_that(ex):
    run(plan(weight=.2, cap=.205, stop=40.0))
    assert "sınırına geldin" in run(plan(kind="add", weight=.2, cap=.205, stop=40.0, post="b"))[0]


# ---------------------------------------------------------------- cut off by a restart before the order was sent
def _restarted(monkeypatch, later=200):
    now = at.time.time()
    monkeypatch.setattr(at, "_born", [now + 1])
    monkeypatch.setattr(at.time, "time", lambda: now + later)


@pytest.mark.parametrize("action, words", [
    (("open", plan()), "tam buna girerken yarıda kaldım, girmedim. Hâlâ istersen: *trade gir INJ*"),
    (("add", plan(kind="add")), "trade gir INJ"), (("reduce", "INJ-USDT", "short", .5, "Alfa"), "emin değilim")])
def test_what_a_restart_cut_off_is_told_once(ex, monkeypatch, action, words):
    at.begin([action])
    said = []
    at._cut_off(said.append)
    assert not said                                              # this run is still at it
    _restarted(monkeypatch, 60)
    at._cut_off(said.append)
    assert not said                                              # the post may be read again
    _restarted(monkeypatch)
    at._cut_off(said.append)
    at._cut_off(said.append)
    assert len(said) == 1 and words in said[0] and "INJ SHORT" in said[0]


def test_what_was_carried_out_or_can_be_finished_is_not_called_cut_off(ex, monkeypatch):
    at.begin([("open", plan()), ("close", "ETH-USDT", "short", "Alfa")])
    assert list(at._load()["begun"]) == ["INJ-USDT|short"]       # a close is found again by itself
    crash_at = at._enter
    monkeypatch.setattr(at, "_enter", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        at._open(plan(), lambda t: None)
    assert at._load()["pending"] and not at._load()["begun"]     # _recover() looks after it from here
    monkeypatch.setattr(at, "_enter", crash_at)
    at.begin([("reduce", "INJ-USDT", "short", .5, "Alfa")])
    at._run(at._reduce, "INJ-USDT", lambda t: None, "INJ-USDT", "short", .5, lambda t: None)
    assert not at._load()["begun"]
    at.begin([("open", plan())])
    now, said = at.time.time(), []
    monkeypatch.setattr(at, "_born", [now - 5000])
    monkeypatch.setattr(at.time, "time", lambda: now + 900)
    at._cut_off(said.append)
    assert not said and at._load()["begun"]                      # BingX is slow: the job of this run is still at it
    monkeypatch.setattr(at.time, "time", lambda: now + 3700)
    at._cut_off(said.append)
    assert "yarıda kaldım" in said[0] and not at._load()["begun"]
    at.begin([("open", plan())])
    at._run(at._open, "INJ-USDT", lambda t: None, plan(misread=True), lambda t: None)
    assert not at._load()["begun"]                               # refused, and he was told so


def test_writing_it_down_never_costs_an_order(ex, monkeypatch):
    done = []
    monkeypatch.setattr(at, "_spawn", lambda *a: done.append(a[1]))
    monkeypatch.setattr(at, "_save", lambda st: 1 / 0)
    at.submit([("open", plan())], lambda t: None)
    assert done == ["INJ-USDT"]
    at._set
    monkeypatch.undo()


def test_what_is_submitted_is_written_down_and_what_is_not_his_taken_off(ex, monkeypatch):
    monkeypatch.setattr(at, "_spawn", lambda *a: None)           # the process ends before the job runs
    at.submit([("open", plan())], lambda t: None)
    assert list(at._load()["begun"]) == ["INJ-USDT|short"]
    storage.save(at.STATE, {"mode": "live", "held": {"INJ-USDT|short": {"entries": 1, "trader": "Beta"}}})
    at.submit([("reduce", "INJ-USDT", "short", .5, "Alfa")], lambda t: None)
    assert not at._load()["begun"]                               # the copy is of the other trader


def test_with_the_automatic_part_off_nothing_is_written_down(ex):
    storage.save(at.STATE, {"mode": "off"})
    at.begin([("open", plan())])
    assert not at._load()["begun"]


def test_the_same_words_weeks_later_are_a_new_trade(word):
    """"DOGE short" without a card: its order had the same id as the one weeks before and was silently left out."""
    def post(text, uid, **kw):
        word.reads.update(dict(entry=None, stop=None, target=None, leverage=None, new=True, side="short", status="open"), **kw)
        copytrade.auto([], text, "alfa", word.said.append, src="1", uid=uid)
        return bool(word.pos.get(("DOGE-USDT", "short")))
    for n in range(3):
        assert post("DOGE short açtım", "1/%d" % n)
        size = word.pos[("DOGE-USDT", "short")]
        assert post("DOGE short açtım", "1/%d" % n) and word.pos[("DOGE-USDT", "short")] == size       # the same post read twice
        assert not post("DOGE kapattım", "1/x%d" % n, status="closed", new=None)
