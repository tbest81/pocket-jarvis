"""What the boxes of the laptop window show (skills/window.py): a line for each price, the course of his money, his day."""
import datetime
import json
import time

import pytest

from jarvis import api, brain, config, registry, storage
from jarvis.skills import activity, bingx, mail, market, weather, window

registry.load()
HOUR = 3600


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setattr(window, "_got", {"lines": {}, "money": [], "moved": [], "outside": (0.0, None), "mail": (0.0, None)})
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
def booked(*rows):
    return [{"time": int((time.time() - ago * HOUR) * 1000), "income": str(v), "incomeType": kind} for ago, kind, v in rows]


def money(monkeypatch, balance, *rows):
    asked = []
    monkeypatch.setattr(bingx, "_recent", lambda name, age, read: {"balance": str(balance), "equity": "999"})
    monkeypatch.setattr(bingx, "_get", lambda path, params=None, signed=False: asked.append((path, params, signed)) or booked(*rows))
    window._read_money()
    return asked


def test_the_course_of_his_money(box, monkeypatch):
    asked = money(monkeypatch, 130, (30, "REALIZED_PNL", 12), (60, "TRADING_FEE", -2), (100, "REALIZED_PNL", 10),
                  (100, "FUNDING_FEE", "-0.5"))
    assert asked[0][1]["limit"] == 1000 and asked[0][2] is True and len(asked) == 1
    rows = window.curve()
    assert len(rows) == window.POINTS and rows[0][1] == 110.5 and rows[-1][1] == 130
    at = lambda ago: min(rows, key=lambda r: abs(r[0] - (time.time() - ago * HOUR)))[1]                          # noqa: E731
    assert [at(x) for x in (150, 80, 45, 10)] == [110.5, 120, 118, 130]
    assert all(a[0] < b[0] for a, b in zip(rows, rows[1:]))


def test_what_he_pays_in_is_no_gain(box, monkeypatch):
    """He put 50 dollars in and lost 5: the line goes down by 5, it does not jump up."""
    money(monkeypatch, 145, (20, "TRANSFER", 50), (50, "REALIZED_PNL", -5), (55, "TRIAL_FUND", 3))
    values = [v for _, v in window.curve()]
    assert values[0] == 150 and values[-1] == 145 and set(values) == {150, 145}
    now = time.time()                                             # the same for what was written down every ten minutes
    storage.save(window.EQUITY, [[now - (144 - i) * HOUR, 94 if i < 89 else 97 if i < 124 else 147] for i in range(144)])
    values = [v for t, v in window.curve() if t > now - 5.5 * 86400]
    assert set(values) == {147}


def test_what_was_written_down_counts_more(box, monkeypatch):
    money(monkeypatch, 130, (100, "REALIZED_PNL", 10))
    now = time.time()
    storage.save(window.EQUITY, [[now - 24 * HOUR, 126.0], [now - 12 * HOUR, 133.5]])
    rows = window.curve()
    assert rows[0][1] == 120 and rows[-1][1] == 133.5 and 126.0 in [v for _, v in rows]


def test_nothing_to_draw_yet(box, monkeypatch):
    assert window.curve() is None
    storage.save(window.EQUITY, [[time.time() - 600, 100.0]])
    assert window.curve() is None                                 # ten minutes are no course
    monkeypatch.setattr(bingx, "_creds", lambda: ("", ""))
    window._read_money()                                          # without a key nobody is asked
    assert box["money"] == []


def test_the_money_is_written_down(box, monkeypatch):
    monkeypatch.setattr(bingx, "status", lambda: {"equity": 128.4, "positions": []})
    monkeypatch.setattr(bingx, "busy_for", lambda: 0.0)
    storage.save(window.EQUITY, [[time.time() - 9 * 86400, 50.0], [time.time() - 700, 128.0]])
    window._write_equity()
    assert [v for _, v in storage.load(window.EQUITY, [])] == [128.0, 128.4]          # and what is older than a week goes
    for answer, busy in ((None, 0.0), ({"equity": 0}, 0.0), ({"equity": 77}, 60.0)):   # BingX does not answer: no number is made up
        monkeypatch.setattr(bingx, "status", lambda answer=answer: answer)
        monkeypatch.setattr(bingx, "busy_for", lambda busy=busy: busy)
        window._write_equity()
    assert len(storage.load(window.EQUITY, [])) == 2


# ---------------------------------------------------------------- his day
def test_his_day(box, monkeypatch):
    monkeypatch.setattr(activity, "_load", lambda: {"on": True})
    monkeypatch.setattr(activity, "spans", lambda *a: [(0, 7500, "study", "x"), (7500, 9000, "video", "y"), (9000, 9600, "game", "z")])
    monkeypatch.setattr(brain, "ARCHIVE", "archive of this test.jsonl")
    now = datetime.datetime.now(config.TZ)
    lines = [{"t": (now - datetime.timedelta(days=1)).isoformat(), "u": "a", "a": "b"}] + [{"t": now.isoformat(), "u": "a", "a": "b"}] * 3
    storage.write_text(brain.ARCHIVE, 'cut in the middle"}\n' + "\n".join(json.dumps(x) for x in lines))
    box["outside"], box["mail"] = (time.time(), (5, "clear sky", 15)), (time.time(), 4)
    assert window._day() == [("Studied", "2 h 05 min"), ("At the laptop", "2 h 40 min"), ("Videos and games", "35 min"),
                             ("Questions to Jarvis", "3"), ("Outside", "5°, clear sky"), ("Unread mails", "4")]
    box["mail"] = (time.time(), mail.MOST)
    assert window._day()[-1] == ("Unread mails", "30+")
    box["outside"], box["mail"] = (time.time() - 9000, (5, "clear sky", 15)), (time.time() - 9000, 4)
    monkeypatch.setattr(activity, "_load", lambda: {"on": False})                     # he stopped it: nothing of the laptop is shown
    assert window._day() == [("Questions to Jarvis", "3")]                            # and nothing that is two hours old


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
