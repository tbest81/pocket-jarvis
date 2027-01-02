"""What the boxes of the laptop window show (skills/window.py): a line for each price, the course of his money, his day."""
import json
import time

import pytest

from jarvis import api, registry, storage
from jarvis.skills import activity, bingx, mail, market, weather, window

registry.load()
HOUR = 3600


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setattr(window, "_got", {"lines": {}, "books": None, "outside": (0.0, None), "mail": (0.0, None)})
    monkeypatch.setattr(window.time, "sleep", lambda s: None)
    monkeypatch.setattr(bingx, "_creds", lambda: ("key", "secret"))
    storage.save(window.EQUITY, [])
    return window._got


# ---------------------------------------------------------------- the lines
def test_a_line_for_every_price(box, monkeypatch):
    asked = []

    def klines(path, params=None, signed=False):
        asked.append((path, params, signed))
        if params["symbol"] == "ETH-USDT":
            raise RuntimeError("BingX error 109425: no such market")
        return [{"time": 3000, "close": "30"}, {"time": 1000, "close": "10"}, {"time": 2000, "close": "20"}, {"time": 4000, "close": "15"}]
    monkeypatch.setattr(bingx, "_get", klines)
    monkeypatch.setattr(market, "_get", lambda url, timeout=8: {"chart": {"result": [{"indicators": {"quote": [{"close":
                        [None, 7, None] + [5] * 20 + [None] * 3 + [5] * 10 + [6]}]}}]}})
    window._read_lines()
    assert box["lines"]["BTC"] == [0, 50, 99, 25]                 # in the order of time, whatever BingX's order is
    assert "ETH" not in box["lines"] and "BTC.D" not in box["lines"]
    assert box["lines"]["NASDAQ"] == [0] * 23 + [99]              # the last day of it, without the holes
    assert all(not signed for *_, signed in asked)                # these questions do not count for his account
    assert set(box["lines"]) <= {label for label, *_ in market.HUD}


def test_a_price_that_does_not_move(box):
    assert window._small([5, 5, 5, 5]) == [50] * 4 and window._small(["1", 3, None, 2]) == [0, 99, 50]


# ---------------------------------------------------------------- his money
def money(monkeypatch, balance, *rows):
    """BingX says this balance and has booked these (hours ago, kind, dollars)."""
    asked = []
    booked = [{"time": int((time.time() - ago * HOUR) * 1000), "income": str(v), "incomeType": kind} for ago, kind, v in rows]
    monkeypatch.setattr(bingx, "_recent", lambda name, age, read: {"balance": str(balance), "equity": "999"})
    monkeypatch.setattr(bingx, "_get", lambda path, params=None, signed=False: asked.append((path, params, signed)) or booked)
    window._read_books()
    return asked


def written(*rows):
    storage.save(window.EQUITY, [[time.time() - ago * HOUR, v] for ago, v in rows])


def at(ago):
    return min(window.curve(), key=lambda r: abs(r[0] - (time.time() - ago * HOUR)))[1]


def test_the_course_of_his_money(box, monkeypatch):
    asked = money(monkeypatch, 130, (30, "REALIZED_PNL", 12), (60, "TRADING_FEE", -2), (100, "REALIZED_PNL", 10),
                  (100, "FUNDING_FEE", "-0.5"))
    assert asked[0][1]["limit"] == 1000 and asked[0][2] is True and len(asked) == 1
    rows = window.curve()
    assert len(rows) == window.POINTS and rows[0][1] == 110.5 and rows[-1][1] == 130
    assert [at(x) for x in (150, 80, 45, 10)] == [110.5, 120, 118, 130]
    assert all(a[0] < b[0] for a, b in zip(rows, rows[1:]))


def test_money_he_moves_is_no_gain_and_no_loss(box, monkeypatch):
    money(monkeypatch, 145, (20, "TRANSFER", 50), (50, "REALIZED_PNL", -5))
    assert {v for _, v in window.curve()} == {150, 145} and at(100) == 150 and at(1) == 145
    # 31 Dec: he took everything out. The line fell to zero, as if his trades had lost it all
    money(monkeypatch, 0, (150, "TRANSFER", 230), (90, "REALIZED_PNL", -4), (40, "REALIZED_PNL", -2), (3, "TRANSFER", -224))
    assert [at(x) for x in (160, 60, 1)] == [236, 232, 230]       # the most he had in it, and what the trades made of it
    written((20, 224.5), (10, 224.0), (2, 0.0))                   # the same with what was written down every ten minutes
    assert round(at(160) - at(15), 2) == 6 and round(at(15) - at(5), 2) == .5 and at(5) == at(0) == 230


def test_a_little_that_he_adds(box, monkeypatch):
    money(monkeypatch, 236, (5, "TRANSFER", 10), (5, "REALIZED_PNL", 1))
    written((30, 225.0), (8, 225.0), (4, 236.0))
    assert round(at(1) - at(20), 2) == 1


def test_money_he_moves_although_bingx_does_not_say_so(box, monkeypatch):
    """He takes it out on 31 Dec and puts it back on 2 Jan, and there is no word of it in the books."""
    money(monkeypatch, 225, (90, "REALIZED_PNL", -4), (5, "REALIZED_PNL", 3))
    written((60, 226.0), (50, 225.0), (49, 0.0), (20, 0.0), (19, 222.0), (6, 222.0), (4, 225.0))
    assert [round(at(a) - at(b), 2) for a, b in ((160, 80), (58, 48), (48, 10), (10, 1))] == [4, 1, 0, -3]
    assert at(0) == 226                                           # as high as the most he has had


def test_a_great_loss_is_no_transfer(box, monkeypatch):
    money(monkeypatch, 150, (10, "REALIZED_PNL", -50), (10, "TRADING_FEE", -1))
    written((30, 201.0), (11, 201.0), (9, 150.0))
    assert round(at(20) - at(1), 2) == 51


def test_an_empty_account_of_which_nothing_is_known(box, monkeypatch):
    """Only the trades are in the books and nothing is left: how much he had cannot be told, so nothing is drawn."""
    money(monkeypatch, 0, (90, "REALIZED_PNL", -4), (40, "REALIZED_PNL", -2.08))
    assert window.curve() is None
    written((3, 0.0), (1, 0.0))
    assert window.curve() is None


def test_what_was_written_down_counts_more(box, monkeypatch):
    money(monkeypatch, 130, (100, "REALIZED_PNL", 10))
    now = time.time()
    storage.save(window.EQUITY, [[now - 24 * HOUR, 126.0], [now - 12 * HOUR, 133.5]])          # with what his open trades were worth
    rows = window.curve()
    assert rows[-1][1] == 133.5 and rows[-20][1] == 126.0 and rows[0][1] == 116.0              # 7.5 since yesterday, 10 before that
    box["books"] = None                                           # BingX has not answered yet
    assert window.curve()[0][1] == 126.0 and window.curve()[-1][1] == 133.5


def test_nothing_to_draw_yet(box, monkeypatch):
    assert window.curve() is None
    storage.save(window.EQUITY, [[time.time() - 600, 100.0]])
    assert window.curve() is None                                 # ten minutes are no course
    storage.save(window.EQUITY, [])
    monkeypatch.setattr(bingx, "_creds", lambda: ("", ""))
    window._read_books()                                          # without a key nobody is asked
    assert box["books"] is None
    monkeypatch.setattr(bingx, "_creds", lambda: ("key", "secret"))
    money(monkeypatch, 0)
    assert window.curve() is None                                 # an account that never had anything


def test_the_money_is_written_down(box, monkeypatch):
    read, asked = {"equity": "128.4"}, []
    monkeypatch.setattr(window, "_read_books", lambda: asked.append(1))
    monkeypatch.setattr(bingx, "status", lambda: {"equity": 128.4, "positions": []})
    monkeypatch.setattr(bingx, "busy_for", lambda: 0.0)
    monkeypatch.setitem(bingx._last, "balance", (time.time(), read))
    storage.save(window.EQUITY, [[time.time() - 9 * 86400, 50.0], [time.time() - 700, 128.0]])
    window._write_equity()
    assert [v for _, v in storage.load(window.EQUITY, [])] == [128.0, 128.4] and not asked      # what is older than a week goes
    monkeypatch.setattr(bingx, "status", lambda: {"equity": 0.0, "positions": []})
    window._write_equity()
    assert [v for _, v in storage.load(window.EQUITY, [])] == [128.0, 128.4, 0.0] and asked     # a jump: the books are read at once
    for answer, busy, said in ((None, 0.0, {"equity": 1}), ({"equity": 0.0}, 0.0, {}), ({"equity": 77}, 60.0, {"equity": 77})):
        monkeypatch.setattr(bingx, "status", lambda answer=answer: answer)                      # BingX does not answer: nothing is made up
        monkeypatch.setattr(bingx, "busy_for", lambda busy=busy: busy)
        monkeypatch.setitem(bingx._last, "balance", (time.time(), said))
        window._write_equity()
    assert len(storage.load(window.EQUITY, [])) == 3


# ---------------------------------------------------------------- his day
def test_his_day(box, monkeypatch):
    monkeypatch.setattr(activity, "_load", lambda: {"on": True})
    monkeypatch.setattr(activity, "from_when", lambda *a: ("", False))
    monkeypatch.setattr(activity, "seen", lambda *a: (9600, True))
    monkeypatch.setattr(activity, "spans", lambda *a: [(0, 7500, "study", "x"), (7500, 9000, "video", "y"), (9000, 9600, "game", "z")])
    box["outside"], box["mail"] = (time.time(), (5, "clear sky", 15)), (time.time(), 4)
    assert window._day() == [("Studied", "2 h 05 min"), ("At the laptop", "2 h 40 min"), ("Videos and games", "35 min"),
                             ("Outside", "5°, clear sky"), ("Unread mails", "4")]
    monkeypatch.setattr(activity, "from_when", lambda *a: ("11:05", False))           # he opened the app at five past eleven
    assert window._day()[1] == ("Laptop since 11:05", "2 h 40 min")
    monkeypatch.setattr(activity, "from_when", lambda *a: ("11:05", True))            # and it was closed for a while
    assert window._day()[:2] == [("Studied", "over 2 h 05 min"), ("Laptop since 11:05", "over 2 h 40 min")]
    monkeypatch.setattr(activity, "from_when", lambda *a: ("", False))
    box["mail"] = (time.time(), mail.MOST)
    assert window._day()[-1] == ("Unread mails", "30+")
    box["outside"], box["mail"] = (time.time() - 9000, (5, "clear sky", 15)), (time.time() - 9000, 4)
    assert window._day()[-1] == ("Videos and games", "35 min")                        # and nothing that is two hours old
    monkeypatch.setattr(activity, "seen", lambda *a: (300, False))                    # 1 Jan: the app was open for five minutes of his day
    assert window._day() == []
    monkeypatch.setattr(activity, "seen", lambda *a: (9600, True))
    monkeypatch.setattr(activity, "_load", lambda: {"on": False})                     # he stopped it: nothing of the laptop is shown
    assert window._day() == []


def test_the_weather_is_asked_every_half_hour(box, monkeypatch):
    asked = []
    monkeypatch.setattr(weather, "get_weather", lambda city="": asked.append(1) or
                        "Weather in X now: clear sky, 4.6 C (feels like 2 C), wind 9 km/h. Today: 1 to 6 C, rain chance 15%. Tomorrow: x")
    assert window.outside() == (5, "clear sky", 15) and window.outside() == (5, "clear sky", 15) and len(asked) == 1
    box["outside"] = (time.time() - 1900, (9, "fog", 1))
    monkeypatch.setattr(weather, "get_weather", lambda city="": "WEATHER FAILED: x")
    assert window.outside() is None and box["outside"][1] == (9, "fog", 1)             # no old weather for an update


def test_it_is_part_of_the_status(box, monkeypatch):
    assert all(registry.STATUS[k] is window.STATUS[k] for k in ("today", "curve", "lines"))
    monkeypatch.setattr(registry, "STATUS", dict(window.STATUS, today=window._kept(lambda: [("Studied", "5 min")], 20)))
    box["lines"]["BTC"] = [1, 2, 3]
    monkeypatch.setitem(api._status, "body", None)
    got = json.loads(api._status_body())
    assert got["today"] == [["Studied", "5 min"]] and got["lines"]["BTC"] == [1, 2, 3] and "curve" in got


def test_it_is_not_worked_out_every_second():
    asked = []
    read = window._kept(lambda: asked.append(1) or len(asked), 20)
    assert [read(), read(), read()] == [1, 1, 1] and len(asked) == 1


def test_one_source_that_fails_does_not_stop_the_others(box, monkeypatch):
    done = []

    class Enough(Exception):
        pass

    def sleep(s):
        done.append(s)
        if len(done) > 2:
            raise Enough
    monkeypatch.setattr(window.time, "sleep", sleep)
    monkeypatch.setattr(window, "JOBS", [(lambda: 1 / 0, 600), (lambda: done.append("second"), 600)])
    with pytest.raises(Enough):
        window._loop(None)
    assert "second" in done
