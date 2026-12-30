"""Which trade is a post about? Every rule of copytrade by itself, with its limits. test_two_chats.py tries them all together on a made-up
trader; there a rule that is only a little wrong can stay unnoticed."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import storage  # noqa: E402
from jarvis.skills import autotrade, bingx, copytrade as ct  # noqa: E402

NOW, MIN, HOUR = 1.8e9, 60, 3600
SYM = "ZEC-USDT"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = [NOW]
    monkeypatch.setattr(ct.time, "time", lambda: now[0])
    return now


def trade(**kw):
    """A trade of Alfa told in the group."""
    return dict({"trader": "Alfa", "symbol": SYM, "side": "short", "open": True, "entry": 100.0, "t": NOW - 2 * HOUR, "stop": None,
                 "src": "group", "in": ["group"], "told": ["group"]}, **kw)


def ended(ago=HOUR, **kw):
    return trade(**dict({"open": False, "over": NOW - ago, "ended": ["group"]}, **kw))


def post(**kw):
    return dict({"side": "short", "trader": "Alfa", "closed": False, "part": None, "their_entry": None, "seen": None}, **kw)


# ---------------------------------------------------------------- one cut told twice
@pytest.mark.parametrize("ago,share,src,same", [
    (29 * MIN, .5, "group", True), (31 * MIN, .5, "group", False),             # in one chat only a repeat within half an hour
    (23 * HOUR, .5, "channel", True), (25 * HOUR, .5, "channel", False),       # the other chat may tell it a day later
    (29 * MIN, .5, "", True), (31 * MIN, .5, "", False),
    (MIN, .59, "group", True), (MIN, .61, "group", False)])
def test_a_cut_told_twice(ago, share, src, same):
    old = trade(cuts=[[NOW - ago, .5, "group"]])
    assert ct._same_cut(old, share, src) is same
    assert (src in old["cuts"][0]) == (same and bool(src) or src == "group")


def test_the_other_chat_tells_each_cut_once(clock):
    old = trade()
    ct._cut(old, .5, "group")
    clock[0] += HOUR
    ct._cut(old, .5, "group")
    clock[0] += HOUR
    assert ct._same_cut(old, .5, "channel") and [c[2:] for c in old["cuts"]] == [["group", "channel"], ["group"]]       # the older one
    clock[0] += HOUR
    assert ct._same_cut(old, .5, "channel") and old["cuts"][1][2:] == ["group", "channel"]
    clock[0] += HOUR
    assert not ct._same_cut(old, .5, "channel")                                # now it is ahead: a new cut
    older = trade(cut=[NOW, .5])
    clock[0] = NOW + MIN
    assert ct._same_cut(older, .5, "group")                                    # as it was stored before 29 Dec
    ct._cut(older, .2, "group")
    assert "cut" not in older


# ---------------------------------------------------------------- a chat that is behind
@pytest.mark.parametrize("ago,off,src,told,behind", [
    (10 * MIN, .0, "channel", ["group"], True), (10 * MIN, .0, "group", ["group"], False), (10 * MIN, .0, "", ["group"], False),
    (10 * MIN, .0, "channel", [""], False), (10 * MIN, .2, "channel", ["group"], True),
    (2 * HOUR, .0, "channel", ["group"], True), (2 * HOUR, .04, "channel", ["group"], False),
    (25 * HOUR, .04, "channel", ["group"], False)])
def test_a_chat_is_only_catching_up(ago, off, src, told, behind):
    assert ct._catching_up(trade(told=told, moved=NOW - ago), src, NOW, off) is behind


@pytest.mark.parametrize("seen", [False, True])
def test_the_first_card_of_a_chat_may_come_days_later(seen):
    """With the numbers of another account it looks like an addition. A chat that has shown this trade before is not only catching up."""
    old = trade(told=["group"], moved=NOW - 60 * HOUR, at={"channel": 100.0} if seen else {"group": 100.0})
    assert ct._catching_up(old, "channel", NOW, .013) is not seen


@pytest.mark.parametrize("kw,entry,price,src,late", [
    ({}, None, 100, "channel", True), ({}, None, 100, "group", False), ({"t": NOW - 7 * HOUR}, None, 100, "channel", False),
    ({"side": "long"}, None, 100, "channel", False), ({"trader": "Beta"}, None, 100, "channel", False),
    ({"symbol": "BTC-USDT"}, None, 100, "channel", False), ({"over": None}, None, 100, "channel", False),
    ({"in": ["group", "channel"]}, None, 100, "channel", False),
    ({}, 100.05, 100, "channel", True), ({}, 100.05, 100, "group", False),
    ({}, 100.4, 100, "channel", True), ({}, 100.6, 100, "channel", False),
    ({"over": NOW - 7 * HOUR}, 100.4, 100, "channel", False), ({"over": NOW - 7 * HOUR}, 100.05, 100, "channel", True),
    ({"over": NOW - 25 * HOUR}, 100, 100, "channel", False),
    ({"guess": True}, 100.8, 100, "channel", True), ({"guess": True}, 101.2, 101, "channel", False),
    ({}, 102, 107, "channel", True), ({}, 102, 102, "channel", False), ({}, 104, 109, "channel", False),       # another account's entry
    ({"open": True}, 100, 100, "channel", False), ({"side": "long"}, 100, 100, "channel", False),
    ({"trader": "Beta"}, 100, 100, "channel", False), ({"symbol": "BTC-USDT"}, 100, 100, "channel", False),
    ({"in": ["group", "channel"]}, 100, 100, "channel", False)])
def test_the_late_card_of_a_trade_that_is_over(kw, entry, price, src, late):
    s = ended(**kw)
    assert (ct._over({"signals": [s]}, post(their_entry=entry), SYM, src, price) is s) is late


@pytest.mark.parametrize("prev,new,what,src,older", [
    ({}, {}, {"closed": True}, "channel", True), ({}, {}, {"part": .5}, "channel", True), ({}, {}, {}, "channel", False),
    ({}, {}, {"closed": True}, "group", False), ({}, {}, {"closed": True}, "", False),
    ({}, {}, {"their_entry": 100.5}, "channel", True), ({}, {}, {"their_entry": 109.9}, "channel", False),
    ({}, {}, {"their_entry": 104}, "channel", False), ({"over": NOW - 20 * MIN}, {}, {"closed": True}, "channel", False),
    ({"over": NOW - 25 * HOUR}, {}, {"closed": True}, "channel", False),
    ({"ended": ["group", "channel"]}, {}, {"closed": True}, "channel", False),
    ({"trader": "Beta"}, {}, {"closed": True}, "channel", False), ({"symbol": "BTC-USDT"}, {}, {"closed": True}, "channel", False),
    ({}, {"in": ["group", "channel"]}, {"closed": True}, "channel", False)])
def test_what_belongs_to_the_trade_before_this_one(prev, new, what, src, older):
    before, old = ended(**prev), trade(**dict({"t": NOW - 30 * MIN, "entry": 110.0}, **new))
    st = {"signals": [ended(5 * HOUR, entry=90.0, ended=["group", "channel"]), before, old]}
    assert (ct._older_one(st, post(**what), SYM, old, src) is before) is older
    assert ct._older_one({"signals": [before]}, post(**what), SYM, None, src) is None


# ---------------------------------------------------------------- a close that was read with the wrong direction
@pytest.mark.parametrize("ago,src,turned", [
    (None, "group", True), (10 * MIN, "group", False), (2 * HOUR, "group", True), (2 * HOUR, "channel", False),
    (25 * HOUR, "channel", True)])
def test_a_close_in_the_other_direction(ago, src, turned):
    """He holds a short; a card says a long is closed. ago: when he closed a long of the same coin, told in the group."""
    short = trade()
    st = {"signals": ([ended(ago, side="long")] if ago else []) + [ended(MIN, side="long", trader="Beta"), short]}
    it = post(side="long", closed=True)
    assert (ct._closed_match(st, SYM, it, src) is short) is turned and it["side"] == ("short" if turned else "long")
    held = trade(side="long")
    it = post(side="short", closed=True)
    assert ct._closed_match({"signals": [held]}, SYM, it, src) is held and it["side"] == "long"


# ---------------------------------------------------------------- news of an older trade
@pytest.mark.parametrize("last,what,about", [
    ({}, {"talk": True}, True), ({}, {"new": True}, False), ({}, {}, False),
    ({}, {"side": "long"}, True), ({}, {"side": "long", "signs": [True]}, False),
    ({}, {"their_entry": 100.5, "seen": 103}, True), ({}, {"their_entry": 102, "seen": 105}, False),
    ({}, {"their_entry": 100.5, "seen": 100.6}, False), ({}, {"carries": True}, True),
    ({"over": NOW - HOUR}, {"carries": True}, False), ({"t": NOW - 31 * 24 * HOUR}, {"carries": True}, False),
    ({"trader": "Beta"}, {"carries": True}, False), ({"symbol": "BTC-USDT"}, {"carries": True}, False)])
def test_what_is_about_an_older_trade(last, what, about):
    s = trade(open=False, **last)
    assert (ct._about({"signals": [s]}, post(**what), SYM) is s) is about
    assert ct._about({"signals": []}, post(talk=True), SYM) == {}


# ---------------------------------------------------------------- numbers of a post
@pytest.mark.parametrize("it,stop", [
    ({"stop": 120.0}, 120.0), ({"stop_pct": 20.0}, 120.0), ({"stop_pct": 20.0, "side": "long"}, 80.0), ({}, None),
    ({"stop": 1200.0}, None), ({"stop": 10.0}, None), ({"stop": 1200.0, "stop_pct": 20.0}, 120.0),                    # a typo is no stop
    ({"stop": 30.0, "their_entry": None, "seen": 100.0}, 30.0), ({"stop": 3.0, "their_entry": None, "seen": 100.0}, None),
    ({"stop": 3.0, "their_entry": None}, 3.0), ({"stop_pct": 20.0, "their_entry": None}, None)])
def test_the_stop_he_gives(it, stop):
    assert ct._their_stop(dict({"side": "short", "their_entry": 100.0}, **it)) == (stop and pytest.approx(stop))


@pytest.mark.parametrize("card,size", [
    ({"pnl_usdt": "-50", "pnl_pct": "-10", "leverage": 20}, 10000), ({"pnl_usdt": "50", "pnl_pct": "10"}, None),
    ({"pnl_usdt": "50", "pnl_pct": "-10", "leverage": 20, "entry": 100, "price": 95}, 1000),          # signs that do not fit
    ({"pnl_usdt": "5", "pnl_pct": "0.4", "leverage": 20, "entry": 100, "price": 95}, 100),            # too small a percentage
    ({"pnl_usdt": "5", "entry": 100, "price": 100.1}, None), ({"pnl_usdt": "5", "price": 95}, None), ({"size_usd": 90000}, 90000)])
def test_the_size_on_a_card(card, size):
    assert ct._size(card) == (size and pytest.approx(size))


# ---------------------------------------------------------------- the list of open trades
def test_a_trade_whose_stop_was_reached_leaves_the_list(monkeypatch):
    rows = [{"time": (NOW - 5 * HOUR) * 1000, "high": "200", "low": "1"},                      # before the trades
            {"time": (NOW - HOUR) * 1000, "high": "111", "low": "90"}, {"time": (NOW - HOUR) * 1000, "high": "111", "low": "0"}]
    monkeypatch.setattr(bingx, "_get", lambda path, params: rows)
    kept = [trade(stop=112.0), trade(side="long", stop=89.0), trade(stop=None), ended(stop=110.0), trade(stop=110.0)]
    gone = [trade(stop=110.0), trade(side="long", stop=91.0)]
    for i, s in enumerate(kept + gone):
        s["t"] = NOW - 2 * HOUR - i
    kept[-1]["t"] = NOW - 30 * MIN                                             # not looked at in its first hour
    storage.save(ct.STATE, {"signals": kept + gone})
    ct._expire()
    after = ct._load()["signals"]
    assert [s["open"] for s in after] == [True, True, True, False, True, False, False]
    assert [bool(s.get("touched")) for s in after] == [False] * 5 + [True] * 2
    storage.save(ct.STATE, {"signals": gone})
    storage.save(autotrade.STATE, {"mode": "live", "held": {SYM + "|short": {"trader": "Alfa"}}})
    ct._expire()                                                               # a copy that is held: BingX says when it is over
    assert [s["open"] for s in ct._load()["signals"]] == [True, False]


def test_a_copy_that_is_held_is_always_on_the_list():
    def listed(held, signals, **state):
        storage.save(autotrade.STATE, dict({"mode": "live", "held": {SYM + "|short": held}}, **state))
        storage.save(ct.STATE, {"signals": signals})
        ct._keep_held()
        return [(s["trader"], s["open"], s["entry"]) for s in ct._load()["signals"]]
    assert listed({"trader": "Alfa", "stop": 120}, []) == [("Alfa", True, None)]
    assert listed({"trader": "Alfa"}, [ended(), ended(entry=105.0)]) == [("Alfa", False, 100.0), ("Alfa", True, 105.0)]    # the newest
    assert listed({"trader": "Alfa"}, [trade()]) == [("Alfa", True, 100.0)]
    assert listed({"trader": "Alfa"}, [trade(trader="Beta")]) == [("Beta", True, 100.0), ("Alfa", True, None)]
    assert listed({"trader": "?"}, []) == [] == listed({"trader": "Alfa"}, [], mode="off")
    assert listed({"trader": "Alfa"}, [], closing={SYM + "|short": {"why": "x"}}) == []


# ---------------------------------------------------------------- a second pair of eyes
def test_a_cut_seen_on_a_card_needs_a_second_reading(monkeypatch):
    storage.save(ct.STATE, {"signals": [trade(size=1000.0)]})
    monkeypatch.setattr(ct, "_resolve", lambda name, near=True: SYM if "ZEC" in name else name + "-USDT")
    asked = []

    def confirmed(again, **kw):
        monkeypatch.setattr(ct, "_read", lambda *a, **k: asked.append(k["models"]) or [dict({"name": "ZEC", "side": "short", "size": 500.0},
                                                                                            **again)])
        it = post(name="ZECUSDT", size=500.0, their_entry=100.0, **kw)
        ct._confirm_cuts([it], [], "")
        return it["size"] == 500.0
    assert confirmed({}) and confirmed({"size": 508.0}) and not confirmed({"size": 520.0}) and not confirmed({"size": None})
    assert len(asked) == 4 and ct.config.STRONG_MODELS[0] not in asked[0]      # never the one that read it first
    assert confirmed({"size": 1.0}, closed=True) and confirmed({"size": 1.0}, part=.5) and len(asked) == 4       # he says it himself
    monkeypatch.setattr(ct, "_read", lambda *a, **k: 1 / 0)
    it = post(name="ZECUSDT", size=500.0, their_entry=100.0)
    ct._confirm_cuts([it], [], "")
    assert it["size"] is None
    others = [{"name": "BTC", "side": "short", "size": 500.0}, {"name": "ZEC", "side": "long", "size": 500.0}]
    monkeypatch.setattr(ct, "_read", lambda *a, **k: others)
    it = post(name="ZECUSDT", size=500.0, their_entry=100.0)
    ct._confirm_cuts([it], [], "")
    assert it["size"] is None


@pytest.mark.parametrize("again,doubt", [
    ([("ZEC", "short", False)], False), ([("ZEC", "long", False)], True), ([], True), ([("BTC", "short", False)], True),
    ([("ZEC", "short", False), ("ZEC", "long", False)], True), ([("ZEC", "short", False), ("ZEC", "long", True)], False)])
def test_a_side_that_nothing_shows_needs_a_second_reading(monkeypatch, again, doubt):
    monkeypatch.setattr(ct, "_resolve", lambda name, near=True: SYM if "ZEC" in name else name + "-USDT")
    monkeypatch.setattr(ct, "_read", lambda *a, **k: [{"name": n, "side": s, "closed": c} for n, s, c in again])
    it = post(name="ZECUSDT", new=True, pnl=None)
    ct._confirm_sides([it], ["card"], "yeni işlem")
    assert it["doubt"] is doubt


def test_nobody_is_asked_about_a_side_the_post_itself_shows(monkeypatch):
    monkeypatch.setattr(ct, "_resolve", lambda name, near=True: SYM if "ZEC" in name else name + "-USDT")
    monkeypatch.setattr(ct, "_read", lambda *a, **k: 1 / 0)
    sure, talk, closed = post(name="ZEC", new=True, pnl=None), post(name="ZEC", pnl=None), post(name="ZEC", closed=True, pnl=None)
    ct._confirm_sides([sure], ["card"], "ZEC short")
    ct._confirm_sides([talk, closed], [], "ZEC'te sabır")
    assert not any(it.get("doubt") for it in (sure, talk, closed)) and talk["talk"] and sure["signs"] == [True]


def test_a_trade_whose_side_was_not_confirmed_is_held_back(monkeypatch):
    p = {"kind": "open", "symbol": SYM, "side": "short", "price": 100.0, "their_entry": 100.0, "stop": 120.0, "weight": .1, "cap": .2,
         "total": False, "trader": "Alfa", "misread": False, "doubt": True}
    rule = {"symbol": SYM, "quantityPrecision": 3, "tradeMinQuantity": .001, "tradeMinUSDT": 2}
    gate = types.SimpleNamespace(go=lambda **kw: autotrade._gate(dict(p, **kw), autotrade._load(), 200.0, rule, [], False))
    assert "emin olamadım" in gate.go()[1] and gate.go(doubt=False) == (.2, None)
