"""What he has to buy, the shop he stands in, and reminders for a place. The shops are an answer as Overpass gives it; the phone and the
clock are those of test_where.py."""
import json
import os
import sys
import time
import urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import phone as calls  # noqa: E402
from jarvis.skills import reminders, shopping, where, window  # noqa: E402
from test_where import HOUSE, SCHOOL, phone  # noqa: E402, F401

M = 1 / 111195                                              # a metre to the north, in degrees
SHOP = (45.013, 7.021)                                      # the supermarket: a building of 60 x 40 m, 340 m from his school
ANSWER = {"version": .6, "elements": [
    {"type": "way", "id": 1, "bounds": {"minlat": SHOP[0], "minlon": SHOP[1], "maxlat": SHOP[0] + 60 * M, "maxlon": SHOP[1] + .0005},
     "nodes": [1, 2], "tags": {"shop": "supermarket", "name": "Spesa Grande", "opening_hours": "Mo-Su 08:00-21:00",
                               "addr:street": "Via Verdi", "addr:housenumber": "5"}},
    {"type": "node", "id": 2, "lat": HOUSE[0] + 100 * M, "lon": HOUSE[1], "tags": {"shop": "convenience", "brand": "Sotto Casa"}},
    {"type": "node", "id": 3, "lat": 45.02, "lon": 7.03, "tags": {"shop": "convenience"}},
    {"type": "node", "id": 4, "lat": SCHOOL[0], "lon": SCHOOL[1], "tags": {"shop": "clothes", "name": "Jeans"}},
    {"type": "relation", "id": 5, "tags": {"shop": "supermarket", "name": "Nowhere"}}]}


@pytest.fixture
def town(phone, monkeypatch):                               # noqa: F811
    """.look() is one round of the shop watch and of the reminders; .sent and .rang are what came of it."""
    class Town:
        sent, rang, asked, answer, down, read = [], [], [], ANSWER, set(), 0.0

        def notify(self, text):
            self.sent.append(text)
            return True

        def look(self, clock=None, day=0):
            if clock:
                phone.clock(clock, day)
            shopping.look(self.notify, phone.now)
            reminders._places()
            reminders._tick(self)
            reminders._follow(phone.now)
            for t in [t for t in __import__("threading").enumerate() if t.name == "ring"]:
                t.join(5)
            out, self.sent = self.sent, []
            return out
    t = Town()
    t.sent, t.rang, t.asked, t.down = [], [], [], set()

    class Answer:
        def __init__(self, d):
            self.d = d

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return json.dumps(self.d).encode()

    def urlopen(req, timeout=0):
        t.asked.append((req.full_url, urllib.parse.unquote_plus(req.data.decode()), req.headers))
        if req.full_url.split("/")[2] in t.down:
            raise OSError("504")
        return Answer(t.answer)
    monkeypatch.setattr(shopping.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(reminders, "_now", lambda: where.datetime.datetime.now(reminders.config.TZ))
    monkeypatch.setattr(calls, "_get", lambda: {"connected": True, "read": t.read})
    monkeypatch.setattr(calls, "ring", lambda say, why: t.rang.append(say) or (True, "", True))
    monkeypatch.setattr(brain, "talk", lambda n=10: [])
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", "we need this")
    for f in (shopping.LIST, shopping.SHOPS, reminders.REM, calls.OFF):
        storage.save(f, {} if f != reminders.REM else []) if f != calls.OFF else storage.write_text(f, "")
    shopping._next_try.clear()
    phone.clock("08:00").fix(HOUSE)
    where.name_this_place("home")
    shopping._learn(where._load()["fix"], phone.now)
    t.read = phone.now
    yield t
    for f in (shopping.LIST, shopping.SHOPS):
        storage.save(f, {})
    storage.save(reminders.REM, [])


def test_the_list(town):
    assert shopping.need_to_buy("milk, 2 kg flour; *bread*\n ") == "On his shopping list now: milk, 2 kg flour, bread."
    assert shopping.need_to_buy("Milk, İncir") == "On his shopping list now: milk, 2 kg flour, bread, İncir."
    assert shopping.bought("flour, incir") == "Crossed off: 2 kg flour, İncir. Still on the list: milk, bread."
    assert "Nothing like that" in shopping.bought("beer") and shopping.shopping_list() == "His shopping list: milk, bread."
    assert shopping.need_to_buy(" , ;") == "Error: name the things." and shopping.rows() == [("To buy", "milk, bread")]
    assert ("To buy", "milk, bread") in window._day()
    assert shopping.bought("all") == "Crossed off: milk, bread. Still on the list: nothing." and shopping.rows() == []
    assert shopping.shopping_list() == "His shopping list is empty."
    for n in range(70):
        shopping.need_to_buy("thing %d %s" % (n, "x" * 200))
    assert len(shopping._names()) == 50 and max(map(len, shopping._names())) == 60 and len(shopping.rows()[0][1]) <= 28


def test_the_map_never_learns_where_he_is(town):
    (url, ask, head), = town.asked
    assert "private.coffee" in url and "(44.994,6.994,45.056,7.056)" in ask and "out bb" in ask and "pocket-jarvis" in head["User-agent"]
    assert [r["name"] for r in storage.load(shopping.SHOPS, {})["900 140"]["rows"]] == ["Spesa Grande", "Sotto Casa", ""]
    shopping._learn({"lat": 45.0499, "lon": 7.0499}, where.time.time())
    assert len(town.asked) == 1                                                            # the same square: known already
    shopping._learn({"lat": 45.0499, "lon": 7.0499}, where.time.time() + 31 * 86400)
    assert len(town.asked) == 2                                                            # a month later it is old


def test_a_map_that_does_not_answer(town, phone):                                          # noqa: F811
    far = {"lat": 44.5, "lon": 7.0}
    town.down = {"overpass.private.coffee"}
    shopping._learn(far, phone.now)
    assert "overpass-api.de" in town.asked[-1][0] and "890 140" in storage.load(shopping.SHOPS, {})
    town.down, town.asked = {"overpass.private.coffee", "overpass-api.de"}, []
    for minute, tries in ((0, 2), (5, 2), (11, 4)):
        try:
            shopping._learn({"lat": 43.0, "lon": 7.0}, phone.now + 60 * minute)
        except OSError:
            pass
        assert len(town.asked) == tries
    town.down, town.answer = set(), {"elements": [], "remark": "runtime error: Query timed out"}
    with pytest.raises(ValueError):                                                        # that is no empty town
        shopping._learn({"lat": 42.0, "lon": 7.0}, phone.now)
    town.answer = {"elements": []}
    shopping._learn({"lat": 41.0, "lon": 7.0}, phone.now)
    shopping._learn({"lat": 41.0, "lon": 7.0}, phone.now + 90000)
    assert storage.load(shopping.SHOPS, {})["820 140"]["t"] == phone.now + 90000           # nothing at all: asked again the next day


def _to_shop(town, phone, clock="18:00"):                                                  # noqa: F811
    h, m = map(int, clock.split(":"))
    phone.clock("%02d:%02d" % (h, m)).fix(SHOP, 30, 20)
    phone.clock("%02d:%02d" % (h, m + 3)).fix(SHOP, 20, 25)


def test_in_the_shop_he_is_told_what_he_needs(town, phone):                                # noqa: F811
    shopping.need_to_buy("milk, bread")
    phone.clock("18:00").fix(SHOP, 30, 20)
    assert town.look() == []
    phone.clock("18:02").fix(SHOP, 30, 20)
    assert town.look() == []                                                               # he may only walk by
    phone.clock("18:03").fix(SHOP, 20, 25)
    assert town.look() == ["🛒 You are at Spesa Grande, sir. You still need: milk, bread."]
    assert "standing in or next to Spesa Grande (supermarket) since 18:00" in shopping.NOW() and "by yourself at 18:03" in shopping.NOW()
    assert town.look("18:04") == [] and not town.rang
    town.look("18:06")
    assert town.rang == ["Sir, you have not seen my message, so I am calling: you are at Spesa Grande and still need milk, bread."]
    assert town.look("18:30") == [] and len(town.rang) == 1


def test_he_has_seen_it_or_has_left(town, phone):                                          # noqa: F811
    shopping.need_to_buy("milk")
    _to_shop(town, phone)
    assert len(town.look()) == 1
    town.read = phone.now + 30
    town.look("18:06")
    assert not town.rang                                                                   # he has read it
    storage.save(shopping.LIST, {"items": [{"text": "milk", "t": 0}]})
    storage.save(reminders.REM, [])
    town.read = phone.now
    _to_shop(town, phone, "20:00")
    assert len(town.look()) == 1
    phone.clock("20:04").fix(SHOP, 600)
    town.look("20:06")
    assert not town.rang                                                                   # a call would come too late: he is out again


def test_afterwards_he_is_asked_once(town, phone):                                         # noqa: F811
    brain.CURRENT["text"] = "sütüm bitmiş, ekmek de lazım"
    shopping.need_to_buy("süt, ekmek")
    _to_shop(town, phone)
    assert town.look() == ["🛒 Markettesiniz efendim (Spesa Grande). Alınacaklar: süt, ekmek."]
    town.read = phone.now + 5
    phone.clock("18:15").fix(SHOP, 500)
    assert town.look() == [] and town.look("18:17") == []
    phone.fix(HOUSE)
    assert town.look("18:19") == ["Hepsini aldınız mı efendim: süt, ekmek?"]
    assert "At 18:19 you asked him whether he got everything" in shopping.NOW() and town.look("18:20") == []
    shopping.bought("all")
    assert shopping.NOW() == ""
    shopping.need_to_buy("çay")
    _to_shop(town, phone, "19:00")
    assert town.look() == []                                                               # not twice within an hour and a half
    _to_shop(town, phone, "19:45")
    assert town.look() == ["🛒 Markettesiniz efendim (Spesa Grande). Alınacaklar: çay."]
    phone.clock("19:48").fix(SHOP, 500)
    shopping.bought("çay")
    assert town.look("19:49") == [] and town.look("19:55") == []                           # he has said it himself
    shopping.need_to_buy("süt, ekmek")
    _to_shop(town, phone, "22:00")
    assert len(town.look()) == 1
    shopping.bought("süt")
    phone.clock("22:20").fix(SHOP, 500)
    assert town.look() == [] and town.look("22:25") == []                                  # and he knows that the bread is missing


def test_he_only_passed_by_or_came_back(town, phone):                                      # noqa: F811
    shopping.need_to_buy("milk")
    _to_shop(town, phone)
    assert len(town.look()) == 1
    phone.clock("18:03").fix(SHOP, 500)
    phone.now += 40
    assert town.look() == [] and town.look("18:10") == []
    storage.save(shopping.LIST, {"items": [{"text": "milk", "t": 0}]})
    _to_shop(town, phone, "20:00")
    town.look()
    phone.clock("20:06").fix(SHOP, 500)
    town.look()
    phone.clock("20:07").fix(SHOP, 30)                                                     # a jump: he is still in there
    town.look()
    phone.clock("20:20").fix(SHOP, 500)
    assert town.look() == [] and len(town.look("20:24")) == 1


@pytest.mark.parametrize("what, told", [("plain", 1), ("rough", 0), ("one fix, then walks on", 0), ("one fix, silent", 1), ("bus", 0),
                                        ("60 m away", 0), ("off", 0), ("nothing to buy", 0), ("clothes", 0)])
def test_when_he_is_in_a_shop_and_when_not(town, phone, what, told):                       # noqa: F811
    if what != "nothing to buy":
        shopping.need_to_buy("milk")
    where_to, off, acc = (SCHOOL if what == "clothes" else SHOP), (-60 if what == "60 m away" else 20), (90 if what == "rough" else 20)
    phone.clock("17:59").says("sensor.phone_detected_activity", "in_vehicle" if what == "bus" else "walking")
    phone.clock("18:00").fix(where_to, off, acc)
    if what.startswith("one"):
        assert town.look("18:04") == []                                                    # he may be far by now
        if "walks" in what:
            phone.fix(SHOP, 300)
    else:
        phone.clock("18:03").fix(where_to, off, acc)
        if what == "off":
            brain.ask("don't follow my phone", store=False)
    assert len(town.look("18:06")) == told


def test_the_shop_next_to_his_home(town, phone):                                           # noqa: F811
    """Until then whatever lies within 120 metres is "home", and the shop he goes to most is the one around the corner."""
    shopping.need_to_buy("milk")
    for clock in ("12:00", "12:04"):
        assert phone.clock(clock).fix(HOUSE, 95, 15)["name"] == "home"
    assert town.look() == []                                                               # his position jumps while he sits at home
    phone.clock("15:00").fix(HOUSE)
    phone.clock("15:02").says("sensor.phone_detected_activity", "walking")
    for clock in ("15:03", "15:06"):
        phone.clock(clock).fix(HOUSE, 95, 15)
    assert town.look() == ["🛒 You are at Sotto Casa, sir. You still need: milk."]
    storage.save(shopping.LIST, {"items": [{"text": "milk", "t": 0}]})
    for clock in ("17:00", "17:04"):
        phone.clock(clock).says("sensor.phone_detected_activity", "walking")
        phone.fix(HOUSE, 40, 15)
    assert town.look() == []                                                               # he walks about in his room


def test_switched_off_nothing_of_it_is_left(town, phone):                                  # noqa: F811
    shopping.need_to_buy("milk")
    _to_shop(town, phone)
    assert len(town.look()) == 1
    brain.ask("don't follow my phone", store=False)
    assert storage.load(shopping.SHOPS, 1) == {} and shopping._load()["told"] is None and shopping.NOW() == "HIS SHOPPING LIST: milk."
    town.look("18:06")
    assert not town.rang and not {"stay", "left", "at", "fix"} & {k for k, v in where._load().items() if v}


def test_which_shop_is_near(town, phone):                                                  # noqa: F811
    phone.clock("18:00").fix(SCHOOL)
    said = shopping.nearest_shops()
    assert said.splitlines()[1:3] == ["Spesa Grande, 340 m, Via Verdi 5, open Mo-Su 08:00-21:00",
                                      "a small shop, 1360 m, opening hours unknown"]
    assert "query=45.01327,7.02125" in said
    town.down = {"overpass.private.coffee", "overpass-api.de"}
    phone.clock("19:00").fix((44.0, 7.0))
    assert "No supermarket is known near him" in shopping.nearest_shops()
    storage.save(where.STATE, {})
    assert "does not tell where he is" in shopping.nearest_shops() and "does not tell where he is" in shopping.need_to_buy("x")


# ---------------------------------------------------------------- a reminder for a place
def test_when_i_get_home(town, phone):                                                     # noqa: F811
    assert "has not named that place" in reminders.remind_at("the gym", "stretch") and "named: home." in reminders.remind_at("gym", "x")
    said = reminders.remind_at("my home", "call mum")
    assert said == "Reminder 1 set for when he gets to home the next time; he is there now."
    assert reminders.list_reminders() == "1: when he gets to home - call mum" and town.look("08:10") == []
    phone.clock("09:00").fix(SCHOOL)
    assert town.look() == []
    phone.clock("18:00").fix(HOUSE, 40)
    assert town.look() == ["Reminder, sir: call mum"] and town.look("18:01") == []
    assert reminders.list_reminders() == "No pending reminders."
    town.look("18:05")
    assert town.rang == ["Sir, you have not seen my message, so I am calling: call mum."]  # followed up as every other one


def test_when_i_leave(town, phone):                                                        # noqa: F811
    brain.CURRENT["text"] = "evden çıkınca beni ara"
    said = reminders.remind_at("ev", "anahtarını unutma", True, True)
    assert said == "Reminder 1 set for when he leaves home. His phone will ring then."
    phone.clock("09:00").fix(HOUSE, 500)
    assert town.look() == [] and not town.rang                                             # one position may be a jump
    phone.clock("09:01").fix(HOUSE, 10)
    assert town.look("09:05") == [] and "at home since 08:00" in where.NOW()               # it was: he has been at home all the time
    phone.clock("10:00").fix(HOUSE, 500)
    phone.clock("10:01").fix(HOUSE, 700)
    assert town.look() == [] and town.rang == ["Efendim, bu saatte aramamı istemiştiniz: anahtarını unutma."]
    brain.CURRENT["text"] = "remind me of the key when I go out"
    reminders.remind_at("home", "the key", leaving=True)                                   # he is out: the next time then
    phone.clock("10:05").fix(HOUSE, 900)
    assert town.look() == []
    phone.clock("10:30").fix(HOUSE)
    phone.clock("11:00").fix(HOUSE, 900)
    assert town.look() == [] and town.look("11:04") == ["Reminder, sir: the key"]          # no second position, and none that says no


def test_a_jump_is_no_homecoming(town, phone):                                             # noqa: F811
    reminders.remind_at("home", "wash the clothes")
    phone.clock("12:00").fix(HOUSE, 900)
    phone.clock("12:03").fix(HOUSE)
    assert town.look() == [] and where.rows()[0] == ("At home since", "08:00")
    phone.clock("13:00").fix(SCHOOL)
    phone.clock("13:30").fix(HOUSE)
    assert town.look() == ["Reminder, sir: wash the clothes"]


def test_without_his_phone_there_is_no_such_reminder(town, phone):                         # noqa: F811
    storage.save(where.STATE, {})
    assert "his phone does not tell where he is" in reminders.remind_at("home", "x")
    assert reminders.list_reminders() == "No pending reminders."


# ---------------------------------------------------------------- his home finds its place
def test_home_moves_to_where_he_really_is(phone):                                          # noqa: F811
    phone.clock("20:00").fix(HOUSE, 90, 80)                                                # 31 Dec: remembered a street off
    assert "only to about 80 m" in where.name_this_place("home")
    assert "80 m hata" in brain.ask("burası ev", store=False) and "about 80 m; I will correct" in brain.ask("this is home", store=False)

    def off():
        return abs(where._load()["places"][0]["lat"] - HOUSE[0]) / M
    phone.clock("20:10").fix(HOUSE, 0, 15)
    assert round(off()) == 90                                                              # ten minutes say nothing yet: he may pass by
    for m in range(5):
        phone.clock("21:%02d" % m).fix(HOUSE, (-1) ** m * 10, 15)
    assert off() < 12
    for h in range(9):
        phone.clock("%02d:00" % h, 1).fix(HOUSE, (-1) ** h * 10, 15)
    assert off() < 4
    phone.clock("10:00", 1).fix(HOUSE, 110, 60)
    phone.clock("10:30", 1).fix(HOUSE, 110, 60)
    assert off() < 5                                                                       # a rough one hardly moves it
    phone.clock("12:00", 1).fix(HOUSE, 3)
    where.name_this_place("home")
    assert len(where._load()["places"]) == 1 and where._load()["places"][0]["n"] == 1 and round(off()) == 3


# ---------------------------------------------------------------- and he knows it everywhere
def test_it_stands_in_every_prompt(town, phone, monkeypatch):                              # noqa: F811
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append((k["system"], contents)) or llm.Result("Yes, sir.", [], "m"))
    shopping.need_to_buy("milk")
    for via in (None, "pc-voice", "call"):
        brain.ask("hello there", store=False, via=via)
        assert "HIS SHOPPING LIST: milk." in seen[-1][0]
    for text, tool in (("what do I need to buy for the cake", "His shopping list: milk"),
                       ("alışveriş listemde süt var mı", "His shopping list: milk"),
                       ("where is the nearest market", "Sotto Casa"), ("en yakın market nerede", "Sotto Casa"),
                       ("is there an open supermarket near me", "Sotto Casa")):
        brain.ask(text, store=False)
        assert any(tool in (p.text or "") for p in seen[-1][1][-1].parts), text
    for text in ("how is the market today", "market nasıl", "near the top of the market", "is the market going down", "open a long"):
        assert not shopping._SHOP.search(text), text


def test_the_word_market(monkeypatch):
    """The shop and the stock market: he waits for the strong model only for the second."""
    for text, money in (("how is the market doing", 1), ("what happened to the market", 1), ("market nasıl", 1), ("marketler düştü mü", 1),
                        ("is the market going to fall", 1), ("i'm at the market", 0), ("marketteyim ne alacaktım", 0),
                        ("markete gidiyorum", 0), ("where is the nearest supermarket", 0), ("I'm at the market, how is bitcoin", 1)):
        assert bool(brain.MARKET.search(brain.GROCERY.sub(" ", text))) == bool(money), text


def test_he_does_not_only_say_it():
    registry.load()
    assert brain._violation("sütüm bitmiş", "Milk is on your shopping list, sir, added.", [])
    assert not brain._violation("sütüm bitmiş", "Milk is on your shopping list, sir, added.", ["need_to_buy"])
    assert time.time() > 0


def test_his_real_supermarket(town, phone):                                                # noqa: F811
    """1 Jan: the nearest one is 190 m from his home. Home is only left at 240 m, so he would have been at home while he shopped."""
    storage.save(shopping.SHOPS, {"900 140": {"t": phone.now + 9e6, "rows": [
        {"name": "Mercato", "kind": "supermarket", "hours": "", "street": "", "box": [HOUSE[0] + 190 * M, HOUSE[1]] * 2}]}})
    reminders.remind_at("home", "put the milk into the fridge")
    shopping.need_to_buy("milk")
    phone.clock("17:55").says("sensor.phone_detected_activity", "walking")
    for clock, off in (("18:00", 185), ("18:02", 195)):
        assert phone.clock(clock).fix(HOUSE, off, 20)["name"] == "home"
    assert town.look("18:03") == ["🛒 You are at Mercato, sir. You still need: milk."]
    assert phone.clock("18:04").fix(HOUSE, 190, 20)["name"] is None and "standing in or next to Mercato" in shopping.NOW()
    assert phone.clock("18:20").fix(HOUSE, 30, 20)["name"] == "home"
    assert "Reminder, sir: put the milk into the fridge" in town.look()


def test_a_position_that_is_wrong_for_long_is_no_walk(phone):                              # noqa: F811
    phone.clock("20:00").fix(HOUSE)
    where.name_this_place("home")
    phone.clock("20:01").says("sensor.phone_detected_activity", "still")
    for minute in range(10):
        assert phone.clock("23:%02d" % (10 + minute)).fix(HOUSE, 170, 30)["name"] == "home"


def test_what_stands_on_the_list_may_be_said(town):
    said = "Listede süt var, sir, geçerken alırsınız."
    assert brain._violation("markete gidiyorum", said, []) and brain._violation("sütüm bitti", "Listeye ekledim, sir.", [])
    shopping.need_to_buy("süt")
    assert not brain._violation("markete gidiyorum", said, []) and brain._violation("ekmek bitti", "Ekmek de listede, sir.", [])
    assert not brain._violation("going to the shop", "Süt is on your list, sir.", [])


def test_whatsapp_comes_back_when_he_has_left_the_shop(town, phone, monkeypatch):           # noqa: F811
    for gone in (False, True):
        storage.save(reminders.REM, [])
        reminders.say_now("you are at the shop", "You are at the shop, sir.", 120, {"lat": 1, "lon": 1})
        monkeypatch.setattr(where, "away_from", lambda spot, metres=80, gone=gone: gone)
        town.sent = []
        reminders._tick(town)
        assert town.sent == ([] if gone else ["You are at the shop, sir."])
        row = storage.load(reminders.REM, [])[0]
        assert row["sent"] and bool(row.get("over")) is gone
        reminders._tick(town)
        assert len(town.sent) == (not gone)
    town.sent = []


def test_the_same_wish_twice_is_one_reminder(town):
    storage.save(reminders.REM, [])
    assert "set for when he leaves home" in reminders.remind_at("home", "take the key", leaving=True)
    assert "stands already" in reminders.remind_at("home", "Take the key!", leaving=True)
    assert "set for" in reminders.remind_at("home", "take the key") and "set for" in reminders.remind_at("home", "call mum", leaving=True)
    assert len(storage.load(reminders.REM, [])) == 3
    storage.save(reminders.REM, [])
