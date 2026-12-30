"""28 Dec: BingX refused the whole account twice, 5 minutes each, because Jarvis asked too often ("100410 Account rate limit
exceeded. Please retry after ..."). Here a small BingX at the other end of the wire counts the questions and can refuse."""
import json
import os
import sys
import threading
import types
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, registry, storage  # noqa: E402
from jarvis.skills import autotrade as at  # noqa: E402
from jarvis.skills import bingx, copytrade, health, telegram_watch  # noqa: E402
from test_autotrade import DOGE, ETH, INJ, Ex, plan  # noqa: E402

POS = [{"symbol": "INJ-USDT", "positionAmt": "-3", "positionSide": "BOTH", "avgPrice": "20", "markPrice": "20", "leverage": "10",
        "initialMargin": "6", "unrealizedProfit": "1"},
       {"symbol": "DOGE-USDT", "positionAmt": "200", "positionSide": "BOTH", "avgPrice": "0.1", "markPrice": "0.1", "leverage": "10",
        "initialMargin": "2", "unrealizedProfit": "-1"},
       {"symbol": "ETH-USDT", "positionAmt": "-0.01", "positionSide": "BOTH", "avgPrice": "3000", "markPrice": "3000", "leverage": "5",
        "initialMargin": "6", "unrealizedProfit": "0.5"}]


class Wire:
    """BingX behind the real _get and _call: counts the account calls and refuses them all until "shut"."""
    def __init__(self):
        self.now, self.shut, self.asked, self.ex, self.stop, self.sleeps = 1.8e9, 0.0, [], None, "21", []
        self.on_sleep = lambda: None
        self.price = {"INJ-USDT": 20.0, "DOGE-USDT": 0.1, "ETH-USDT": 3000.0}
        self.positions = [dict(p) for p in POS]

    def sleep(self, s):
        self.now += max(s, 0.01)
        self.sleeps.append(s)
        self.on_sleep()

    def open(self, req, timeout=0):
        url = urllib.parse.urlparse(req.full_url)
        q = dict(urllib.parse.parse_qsl(url.query))
        if "signature" not in q:
            sym = q.get("symbol")
            return self.say({"book_ticker": {"bidPrice": self.price[sym] * 0.999, "askPrice": self.price[sym]}})
        self.asked.append((self.now, req.get_method(), url.path.rsplit("/", 1)[-1]))
        if self.now < self.shut:
            return self.say(None, 100410, "Account rate limit exceeded. Please retry after %d" % (self.shut * 1000))
        if url.path.endswith("balance"):
            return self.say({"balance": {"equity": "124", "balance": "124", "availableMargin": "100"}})
        if url.path.endswith("user/positions"):
            return self.say(self.ex.positions() if self.ex else self.positions)
        if self.ex:
            q.update({k: kind(q[k]) for k, kind in (("stopPrice", float), ("price", float), ("leverage", int)) if k in q})
            return self.say(self.ex.call(req.get_method(), url.path, q))
        if url.path.endswith("dual"):
            return self.say({"dualSidePosition": "false"})
        if url.path.endswith("openOrders"):
            stop = {"type": "STOP_MARKET", "stopPrice": self.stop, "origQty": "999", "orderId": "7"}
            return self.say({"orders": [stop] if self.stop else []})
        raise AssertionError(req.full_url)

    def say(self, data, code=0, msg=""):
        return json.dumps({"code": code, "msg": msg, "data": data}).encode()

    def last(self, seconds=300):
        return sum(self.now - t < seconds for t, _, _ in self.asked)


class Answer:
    def __init__(self, body):
        self.read = lambda: body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def wire(monkeypatch):
    w = Wire()
    monkeypatch.setattr(bingx._OPENER, "open", lambda req, timeout=0: Answer(w.open(req, timeout)))
    for mod in (at, bingx, copytrade, health):
        monkeypatch.setattr(mod, "time", types.SimpleNamespace(time=lambda: w.now, sleep=w.sleep, monotonic=lambda: w.now,
                                                               time_ns=lambda: int(w.now * 1e9)))
    monkeypatch.setattr(at, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(copytrade, "_contract_rows", lambda: [INJ, ETH, DOGE])
    monkeypatch.setattr(at, "WAIT", 0)
    storage.save(at.STATE, {"mode": "live"})
    storage.save(copytrade.STATE, {"signals": [], "risk": 0.05})
    storage.save(bingx.STATE, {})
    w.said = []
    yield w
    storage.save(at.STATE, {})
    storage.save(bingx.STATE, {})


@pytest.fixture
def trade(wire):
    wire.ex = Ex()
    wire.ex.prices.update(wire.price)
    wire.price = wire.ex.prices
    wire.run = lambda fn, *a: at._run(fn, "INJ-USDT", wire.said.append, *a)
    return wire


SPAWN = at._spawn


def five_minutes(w, seconds=300):
    """The laptop screen asks every 3 s, the watcher runs, the copies are compared with BingX twice a minute."""
    end, look, screen, sync = w.now + seconds, 0, 0, 0
    while w.now < end:
        if w.now >= look:
            try:
                if not bingx.busy_for():
                    bingx._cycle(w.said.append)
            except RuntimeError:
                pass
            look = w.now + bingx._pace()
        if w.now >= screen:
            bingx.status()
            screen = w.now + 3
        if w.now >= sync:
            if not bingx.busy_for():
                at._sync(w.said.append)
            sync = w.now + 30
        w.now += 0.5


def test_three_open_positions_and_the_screen_cost_few_questions(wire):
    storage.save(at.STATE, {"mode": "live", "held": {"INJ-USDT|short": {"entries": 1, "notional": 60, "trader": "Alfa"},
                                                     "DOGE-USDT|long": {"entries": 1, "notional": 20, "trader": "Alfa"}}})
    five_minutes(wire)
    assert wire.last() < 300 and bingx.asked() == wire.last()                # 739 with the code of that night
    assert bingx.status()["equity"] == 124 and len(bingx.status()["positions"]) == 3


# What BingX allows an account in one second for each address the bot uses (its list, read on 30 Dec 2026). Once more, and it is shut
# for 300 seconds.
ALLOWED = {"/openApi/swap/v2/trade/order": 10, "/openApi/swap/v2/user/positions": 10, "/openApi/swap/v3/user/balance": 5,
           "/openApi/swap/v2/user/balance": 5, "/openApi/swap/v2/user/income": 5, "/openApi/swap/v2/trade/openOrders": 5,
           "/openApi/swap/v2/trade/order/test": 5, "/openApi/swap/v2/trade/leverage": 5, "/openApi/swap/v2/trade/marginType": 2,
           "/openApi/swap/v1/positionSide/dual": 2}


@pytest.mark.parametrize("path", sorted(ALLOWED))
def test_an_address_is_asked_half_as_often_as_bingx_allows(wire, monkeypatch, path):
    """30 Dec, since the fourth position: the watcher and _sync() read all stops in the same second, and BingX shut that address."""
    monkeypatch.setattr(bingx, "_turns", {})
    at_ = []
    monkeypatch.setattr(wire, "open", lambda req, timeout=0: at_.append(wire.now) or wire.say({}))
    for i in range(24):                                                       # by turns from the two modules, which have a door each
        (lambda: bingx._get(path, signed=True), lambda: at._call_once("GET", path, {}))[i % 2]()
    most = max(sum(t <= u < t + 1 for u in at_) for t in at_)
    assert len(at_) == 24 and 1 <= most <= ALLOWED[path] // 2 and at_[-1] - at_[0] < 26


def test_every_address_of_the_account_is_on_that_list():
    import inspect
    import re
    used = set(re.findall(r'"(/openApi/swap/v\d/(?:user|trade|positionSide)/[^"]+)"', inspect.getsource(at) + inspect.getsource(bingx)))
    assert used <= set(ALLOWED) and "/openApi/swap/v2/trade/openOrders" in used


def test_those_who_ask_at_the_same_moment_wait_one_after_the_other(monkeypatch):
    waits = []
    monkeypatch.setattr(bingx, "_turns", {})
    monkeypatch.setattr(bingx, "time", types.SimpleNamespace(time=lambda: 100.0, sleep=waits.append))
    jobs = [threading.Thread(target=bingx.wait_turn, args=("/stops",)) for _ in range(8)]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join(5)
    assert sorted(round(w, 2) for w in waits) == [1.05, 1.05, 2.1, 2.1, 3.15, 3.15]
    bingx.wait_turn("/another")
    monkeypatch.setattr(bingx, "time", types.SimpleNamespace(time=lambda: 40.0, sleep=waits.append))
    bingx.wait_turn("/stops")                                                 # the clock was set back: nobody waits a minute for that
    assert len(waits) == 6


def test_after_a_refusal_nothing_is_asked_until_bingx_answers_again(wire):
    five_minutes(wire, 60)
    before = bingx.status()
    wire.shut, n = wire.now + 300, len(wire.asked)
    five_minutes(wire, 280)
    assert len(wire.asked) == n + 1 and 15 < bingx.busy_for() < 22           # one question was refused, the rest not asked
    assert bingx.status() == before                                           # the screen keeps the last numbers
    assert health._check_bingx() == {}
    five_minutes(wire, 60)
    assert not bingx.busy_for() and len(wire.asked) > n + 10 and bingx._pace() == bingx.SLOW
    wire.now += 6 * 3600
    assert bingx._pace() == bingx.POLL


def test_two_refusals_in_an_hour_are_told(wire):
    for _ in range(2):
        wire.shut = wire.now + 300
        with pytest.raises(RuntimeError, match="100410"):
            bingx._positions()
        wire.now += 301
    bingx.status()
    assert "more than once in the last hour" in health._check_bingx()["bingx"]
    wire.now += 3600
    assert health._check_bingx() == {}


@pytest.mark.parametrize("msg, wait", [("retry after 1800000200000", 200), ("retry after 1800099999999", 600), ("slow down", 30),
                                       ("retry after 1700000000000", 1)])
def test_how_long_it_waits(wire, msg, wait):
    bingx.note_refusal(100410, msg)
    assert round(bingx.busy_for()) == wait
    assert len(bingx._refused) == 1
    bingx.note_refusal(100410, "slow down")                                   # a later, shorter answer does not cut it short
    assert round(bingx.busy_for()) == max(wait, 30) and len(bingx._refused) == 1   # one refusal, met by two questions


def test_other_errors_are_no_refusal(wire):
    bingx.note_refusal(101204, "Insufficient margin")
    assert not bingx.busy_for() and bingx._pace() == bingx.POLL


def test_prices_are_still_read_while_the_account_is_cut_off(wire):
    bingx.note_refusal(100410, "x")
    assert at._book("INJ-USDT")[1] == 20.0
    n = len(wire.asked)
    for look in (at._hedge, bingx._balance, lambda: at._guards("INJ-USDT", "short", False)):
        with pytest.raises(RuntimeError, match="100410"):
            look()
    assert len(wire.asked) == n                                               # the account is left alone, also by the other key


def test_the_watcher_rests_and_keeps_a_recent_balance(wire, monkeypatch):
    class Stop(BaseException):
        pass
    looks = []
    monkeypatch.setattr(bingx, "_cycle", lambda n: looks.append(wire.now))

    def slept():
        if len(wire.sleeps) == 400:
            raise Stop
    wire.on_sleep = slept
    start = wire.now
    bingx.note_refusal(100410, "retry after %d" % ((wire.now + 60) * 1000))
    with pytest.raises(Stop):
        bingx._loop(types.SimpleNamespace(notify=wire.said.append))
    assert looks[0] >= start + 60 and len(looks) > 300
    assert wire.now - bingx._last["balance"][0] < 310 and sum(what == "balance" for _, _, what in wire.asked) == 7


def test_an_entry_told_while_cut_off_waits_and_goes_in(trade):
    copytrade._equity()
    trade.shut = trade.now + 300
    with pytest.raises(RuntimeError):
        bingx._positions()
    assert copytrade._equity() == 124                                         # the balance of just before is good enough
    trade.ex.prices["INJ-USDT"] = 20.2
    trade.run(at._open, plan(), trade.said.append)
    assert "cevap vermiyor" in trade.said[0] and "5 dk sonra" in trade.said[0] and "açıldı" in trade.said[-1]
    assert len(trade.said) == 2 and trade.ex.pos[("INJ-USDT", "short")] > 0 and trade.now >= trade.shut
    assert len(trade.ex.stops("INJ-USDT")) == 1


def test_an_entry_that_waited_is_measured_at_the_price_of_then(trade):
    copytrade._equity()
    bingx.note_refusal(100410, "retry after %d" % ((trade.now + 300) * 1000))
    trade.ex.prices["INJ-USDT"] = 19.0                                        # 5% away from where they went in
    trade.run(at._open, plan(), trade.said.append)
    assert not trade.ex.entries() and "açmadım" in trade.said[-1]


def test_the_balance_of_long_ago_opens_nothing(trade):
    copytrade._equity()
    trade.now += 1000
    bingx.note_refusal(100410, "x")
    assert copytrade._equity() is None


def cut_at(trade, method, path, seconds=300):
    """BingX starts to refuse at the first such call."""
    real, done = trade.open, []

    def call(req, timeout=0):
        if not done and req.get_method() == method and path in req.full_url and "signature" in req.full_url:
            done.append(1)
            trade.shut = trade.now + seconds
        return real(req, timeout)
    bingx._OPENER.open = lambda req, timeout=0: Answer(call(req, timeout))
    return done


def test_an_entry_refused_before_the_order_is_tried_again(trade):
    done = cut_at(trade, "GET", "trade/leverage")
    trade.run(at._open, plan(), trade.said.append)
    assert done and len(trade.ex.entries()) == 1 and "açıldı" in trade.said[-1] and not any("hata" in t for t in trade.said)


def test_a_refused_limit_order_is_sent_once_more(trade):
    done = cut_at(trade, "POST", "swap/v2/trade/order")
    trade.run(at._open, plan(), trade.said.append)
    assert done and len(trade.ex.entries()) == 1 and "açıldı" in trade.said[-1]


@pytest.mark.parametrize("price, inside", [(20.0, 1), (18.0, 0)])
def test_a_refused_market_entry_looks_at_the_price_again(trade, price, inside):
    trade.ex.fill = False                                                     # the limit order is not filled: market is next
    real = at._place_once

    def place(order):
        if order["type"] == "MARKET" and not trade.shut:
            trade.shut = trade.now + 300
            trade.ex.prices["INJ-USDT"] = price
        return real(order)
    at._place_once = place
    try:
        trade.run(at._open, plan(), trade.said.append)
    finally:
        at._place_once = real
    filled = [o for o in trade.ex.orders.values() if o["type"] == "MARKET" and o["status"] == "FILLED"]
    assert trade.shut and len(filled) == inside and ("açıldı" in trade.said[-1]) == bool(inside)
    assert not at._load()["pending"] and not [o for o in trade.ex.orders.values() if o["type"] == "LIMIT" and o["status"] == "NEW"]


def test_an_entry_cut_off_after_the_order_is_never_sent_twice(trade):
    done = []
    real = at._after_fill

    def after(*a):
        if not done:
            done.append(1)
            trade.shut = trade.now + 300
            trade.ex.prices["INJ-USDT"] = 18.0                                # by then it would not go in any more
        return real(*a)
    at._after_fill = after
    try:
        trade.run(at._open, plan(), trade.said.append)
        assert at._load()["pending"] and len(trade.ex.entries()) == 1
        trade.now = trade.shut + 1
        at._recover(trade.said.append)
    finally:
        at._after_fill = real
    assert len(trade.ex.entries()) == 1 and "açıldı" in trade.said[-1] and not at._load()["pending"]
    assert not any("açmadım" in t for t in trade.said)


def test_an_interrupted_entry_is_not_given_up_while_bingx_does_not_answer(trade, monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr(at, "_after_fill", lambda *a: 1 / 0)
        trade.run(at._open, plan(), trade.said.append)
    assert at._load()["pending"]
    trade.now += at.GIVE_UP + 60
    trade.shut = trade.now + 300
    at._recover(trade.said.append)
    assert bingx.busy_for() and at._load()["pending"] and not any("🚨" in t for t in trade.said)
    trade.now += 301
    at._recover(trade.said.append)
    assert not at._load()["pending"] and "açıldı" in trade.said[-1] and at.held() == {"INJ-USDT|short"}


def test_an_unfilled_order_is_cancelled_when_bingx_answers_again(trade):
    trade.ex.fill = False
    done = cut_at(trade, "GET", "trade/order")
    trade.run(at._open, plan(), trade.said.append)
    assert done and "açıldı" in trade.said[-1] and not any("hata" in t for t in trade.said)
    assert [o["status"] for o in trade.ex.orders.values() if o["type"] == "LIMIT"] == ["CANCELLED"]


def test_a_close_is_written_down_before_it_waits(trade):
    trade.run(at._open, plan(), trade.said.append)
    trade.shut = trade.now + 300
    with pytest.raises(RuntimeError):
        bingx._positions()
    wishes = []
    trade.on_sleep = lambda: wishes.append(dict(at._load()["closing"]))
    at._spawn = lambda fn, sym, notify, *a: at._run(fn, sym, notify, *a)
    try:
        at.submit([("close", "INJ-USDT", "short", "Alfa")], trade.said.append)
    finally:
        at._spawn = SPAWN
    assert "INJ-USDT|short" in wishes[0]                                      # a restart now would not lose it
    assert not trade.ex.pos[("INJ-USDT", "short")] and "kapatıldı" in trade.said[-1] and trade.now >= trade.shut
    assert not any("kapatılamadı" in t or "hata" in t for t in trade.said) and sum("cevap vermiyor" in t for t in trade.said) == 1


def test_a_part_close_refused_by_bingx_is_sent_when_it_answers(trade):
    trade.run(at._open, plan(), trade.said.append)
    size = trade.ex.pos[("INJ-USDT", "short")]
    cut_at(trade, "POST", "swap/v2/trade/order")
    trade.run(at._reduce, "INJ-USDT", "short", 0.5, trade.said.append)
    assert 0.45 * size < trade.ex.pos[("INJ-USDT", "short")] < 0.6 * size and "✂️" in trade.said[-1]


def test_the_watch_rests_while_cut_off(trade, monkeypatch):
    class Stop(BaseException):
        pass
    ran = []
    for job in ("_recover", "_reclose", "_sync"):
        monkeypatch.setattr(at, job, lambda n: ran.append(1))
    bingx.note_refusal(100410, "x")
    rounds = []

    def slept():
        rounds.append(len(ran))
        if len(rounds) == 2:
            raise Stop
    trade.on_sleep = slept
    with pytest.raises(Stop):
        at._watch(trade.said.append)
    assert rounds == [0, 3]                                                   # cut off for 30 seconds: one round is left out


# ---------------------------------------------------------------- the stop of a position
def test_a_stop_that_could_not_be_read_is_not_called_missing(wire, monkeypatch):
    monkeypatch.setattr(bingx, "_tpsl", lambda sym: None)
    p = bingx._snapshot()["INJ-USDT|SHORT"]
    assert "stop loss not read yet" in bingx._open_text(p) and "NO STOP" not in bingx._open_text(p)
    assert "does NOT mean there is no stop" in bingx.bingx_trade_status()


def test_the_stop_is_read_again_when_it_can_have_changed(wire):
    def stop_of():
        return bingx._snapshot()["INJ-USDT|SHORT"]["sl"]
    assert stop_of() == 21
    wire.stop = "22"
    wire.now += 20
    assert stop_of() == 21                                                    # looked at 20 seconds ago
    wire.now += 11
    assert stop_of() == 22
    wire.stop = "23"
    wire.positions[0]["positionAmt"] = "-4"
    assert stop_of() == 23                                                    # another amount: at once
    gone, wire.positions = wire.positions, wire.positions[1:]
    bingx._snapshot()
    wire.positions, wire.stop = gone, ""
    assert stop_of() == 0                                                     # gone and opened again: a new position
    wire.stop = "24"
    wire.now += 11
    assert stop_of() == 24                                                    # without a stop it is looked at more often


def test_a_failed_look_keeps_what_was_known(wire, monkeypatch):
    bingx._snapshot()
    monkeypatch.setattr(bingx, "_tpsl", lambda sym: None)
    wire.now += 100
    assert bingx._snapshot()["INJ-USDT|SHORT"]["sl"] == 21


# ---------------------------------------------------------------- one Jarvis on WhatsApp and the laptop
def test_a_trade_command_from_the_laptop_is_the_same_as_on_whatsapp(wire):
    registry.load()
    assert "KOPYA TRADE" in brain.ask("trade durum", store=False, via="pc")
    bingx.note_refusal(100410, "retry after %d" % ((wire.now + 240) * 1000))
    assert "4 dk sonra açılıyor" in brain.ask("trade durum", store=False, via="pc")
    rule = " ".join(registry.rules())
    assert "WhatsApp and typed into the laptop app" in rule and "asks him yes or no by itself" in rule


def test_what_was_said_on_whatsapp_is_known_on_the_laptop(monkeypatch):
    seen = []
    monkeypatch.setattr(brain.llm, "run", lambda contents, **k: seen.append(contents) or brain.llm.Result("Yes, sir.", [], "m"))
    brain.ask("my new code word is papaya")
    brain.ask("what is the code word", via="pc")
    assert any("papaya" in (p.text or "") for c in seen[-1] for p in c.parts)


def test_the_status_says_whose_trades_a_channel_counts_as():
    line = telegram_watch._owners([({"title": "Alfa futures"}, None, True), ({"title": "The group"}, None, False)])
    assert line == " (kanal: Alfa)"
    assert telegram_watch._owners([({"title": "Something", "trader": "Beta"}, None, True)]) == " (kanal: Beta)"
    assert "kimin kanalı belli değil" in telegram_watch._owners([({"title": "Something"}, None, True)])
    assert telegram_watch._owners([({"title": "The group"}, None, False)]) == ""
