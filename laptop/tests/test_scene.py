"""The stage of the HUD: which figure, card, number and words belong to a sentence, and when they come and go (scene.py)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scene  # noqa: E402

DATA = {"bingx": {"positions": [{"symbol": "DOGE-USDT", "pnl": 3.21, "pnl_pct": 6.4},
                                {"symbol": "SOL-USDT", "pnl": -4.5, "pnl_pct": -2.08}]},
        "market": [{"symbol": "BTC", "change_pct": 1.2}, {"symbol": "ETH", "change_pct": -.6}, {"symbol": "BTC.D", "change_pct": None}],
        "exams": [{"name": "Algebra", "days": 5}, {"name": "Chemistry exam", "days": 19}], "tasks": [{"text": "Buy eggs"}]}


@pytest.mark.parametrize("said, figure, card, number, tone, text", [
    ("Two trades are open, sir.", "candles", "bingx", "-1.29 $", "bad", "down"),
    ("Your DOGE short is doing well.", "candles", "bingx", "+6.4%", "good", ""),
    ("Dogecoin is holding up nicely.", "candles", "bingx", "+6.4%", "good", ""),                    # a coin he has a trade in
    ("SOL is close to your stop.", "candles", "bingx", "-2.1%", "bad", "down"),
    ("İki işleminiz açık.", "candles", "bingx", "-1.29 $", "bad", "down"),
    ("Bitcoin is up today.", "candles", "market", "+1.2%", "good", ""),
    ("ETH fell a little.", "candles", "market", "-0.6%", "bad", "down"),
    ("The market is quiet.", "candles", "market", "", "", ""),
    ("Your next exam is close.", "book", "exam", "", "", "5"), ("The algebra exam is close.", "book", "exam", "", "", "5"),
    ("The chemistry exam is further away.", "book", "exam", "", "", "19"),
    ("What a beautiful exam week.", "book", "exam", "", "", ""),                                    # no word of which one: no number
    ("Kimya sınavına 19 gün var.", "book", "exam", "", "", "19"), ("Sıradaki sınavınız yakın.", "book", "exam", "", "", "5"),
    ("You have studied 2.1 hours at the laptop today.", "book", "today", "2.1 h", "", ""),
    ("Bugün 45 dakika ders çalıştınız.", "book", "today", "45 min", "", ""), ("You studied well.", "book", "today", "", "", ""),
    ("It is 12 degrees and cloudy.", "cloud", "today", "12°", "", "dry"),
    ("Dışarısı -3 derece.", "cloud", "today", "-3°", "", "dry"), ("Kar yağıyor, hava -2 derece.", "cloud", "today", "-2°", "", ""),
    ("Kârda 2 işleminiz var.", "candles", "bingx", "-1.29 $", "bad", "down"),
    ("Karınız iyi.", "candles", "bingx", "-1.29 $", "bad", "down"),
    ("It may rain in the evening.", "cloud", "today", "", "", ""),
    ("There are three new mails.", "mail", "today", "", "", ""),
    ("You slept 6 hours.", "moon", "today", "6 h", "", ""), ("7,5 saat uyudunuz.", "moon", "today", "7.5 h", "", ""),
    ("Might I request five minutes?", "cup", None, "", "", ""),
    ("Shall I remind you tomorrow?", "bell", "tasks", "", "", ""),
    ("Now playing your playlist.", "note", None, "", "", ""),
    ("According to Reuters, not much happened.", "globe", None, "", "", ""),
    ("It is 18:07, sir.", "words", None, "", "", "18:07"), ("Saat 9.30.", "words", None, "", "", "9:30")])
def test_what_belongs_to_a_sentence(said, figure, card, number, tone, text):
    got = scene.about(said, DATA)
    assert (got["figure"], got["card"], got["number"], got["tone"], got["text"]) == (figure, card, number, tone, text)


@pytest.mark.parametrize("said", ["Good evening, sir.", "Tamam efendim.", "Of course.", "I am at your service.", "Bunu yapamam.", ""])
def test_a_sentence_without_a_figure(said):
    assert scene.about(said, DATA) is None


@pytest.mark.parametrize("said, noon, night", [
    ("Outside, it is 5 degrees with a clear sky.", "sun", "moon"), ("Hava açık, 3 derece.", "sun", "moon"),
    ("Tomorrow the sky will be clear.", "sun", "sun"), ("It is sunny.", "sun", "sun"), ("A clear sky, but rain later.", "cloud", "cloud")])
def test_a_clear_sky_is_no_cloud(monkeypatch, said, noon, night):
    for hour, figure in ((12, noon), (22, night), (18, night)):
        monkeypatch.setattr(scene.time, "localtime", lambda *a: type("T", (), {"tm_hour": hour, "tm_mon": 12})())
        assert scene.about(said)["figure"] == figure
    monkeypatch.setattr(scene.time, "localtime", lambda *a: type("T", (), {"tm_hour": 18, "tm_mon": 7})())
    assert scene.about(said)["figure"] == noon                    # in July it is still day at six


def test_without_numbers_from_the_server():
    """The server is off or has nothing: the figure still comes, only without a number."""
    for data in (None, {}, {"bingx": None, "exams": None, "market": None}, {"bingx": {"positions": []}, "exams": [{"name": "X"}]}):
        for said in ("Two trades are open.", "Bitcoin fell.", "The exam is near."):
            got = scene.about(said, data)
            assert got["figure"] in ("candles", "book") and (got["number"], got["text"]) == ("", "")
    empty = {"bingx": {"positions": [{"symbol": "DOGE-USDT", "pnl": None, "pnl_pct": None}]},
             "market": [{"symbol": "XRP", "change_pct": None}]}
    assert scene.about("DOGE is up.", empty)["number"] == "+0.0%" and scene.about("XRP is quiet.", empty)["number"] == ""


def test_an_ordinary_word_is_no_coin():
    held = {"bingx": {"positions": [{"symbol": "ONE-USDT", "pnl": 1, "pnl_pct": 9}, {"symbol": "SOL-USDT", "pnl": 2, "pnl_pct": 8}]}}
    assert scene.about("Only one trade needs you, sir.", held)["number"] == "+3.00 $"
    assert scene.about("Sol tarafta işlemleriniz var.", held)["number"] == "+3.00 $"
    assert scene.about("The ONE trade is fine.", held)["number"] == "+9.0%" and scene.about("SOL işlemi iyi.", held)["number"] == "+8.0%"


def test_the_words_come_in_pieces_that_fit():
    long = ("This is a sentence that goes on for quite a while, with a place to breathe in the middle, and it is not over yet, "
            "not at all, sir.")
    got = scene.pages("Good evening, sir. " + long + " Fine? Yes, 3.5 percent. " + "x" * 300)
    assert got[0] == "Good evening, sir." and all(len(x) <= scene.PAGE for x in got) and "Yes, 3.5 percent." in got
    assert "".join(got).replace(" ", "") == ("Good evening, sir. " + long + " Fine? Yes, 3.5 percent. " + "x" * 300).replace(" ", "")
    assert got[1].endswith(",") and scene.pages("") == [] and scene.pages("  a \n b ") == ["a b"]


def test_the_words_appear_in_time():
    got = scene.lay_out("Your exam is in 19 days, sir.", 100.0, 4.0)
    assert [w for w, *_ in got] == "Your exam is in 19 days, sir.".split() and got[0][1] == 100.0
    assert all(a[1] < b[1] for a, b in zip(got, got[1:])) and got[-1][1] < 104
    assert [w for w, _, marked in got if marked] == ["exam", "19", "days,"]
    assert scene.lay_out("", 1, 1) == []


def play(stage, plan, until, data=DATA, step=.05):
    """Runs the stage; plan = {second: function(state)}. Returns [(time, figure, card, mood, words shown)]."""
    state, out, now, plan = {"ui": "idle", "caption": None, "ack": 0}, [], 1000.0, dict(plan)
    while now < 1000 + until:
        for at in sorted(x for x in plan if 1000 + x <= now + 1e-6):
            plan.pop(at)(state, now)
        stage.tick(now, state, data)
        out.append((round(now - 1000, 2), stage.figure, stage.card, stage.mood, " ".join(w for w, *_ in stage.words)))
        now += step
    return out


def at(seen, second):
    return min(seen, key=lambda x: abs(x[0] - second))


def speak(text, seconds):
    return lambda state, now: state.update(ui="speaking", caption=(text, now, seconds))


def quiet(state, now):
    state.update(ui="idle", caption=None)


def test_a_spoken_answer(monkeypatch):
    monkeypatch.setattr(scene.time, "localtime", lambda now: type("T", (), {"tm_min": 7, "tm_sec": 0, "tm_hour": 1}))
    s = scene.Stage()
    seen = play(s, {.5: lambda st, now: st.update(ui="listening"),
                    2: lambda st, now: (st.update(ui="thinking"), s.note("You: How is my day?", now)),
                    4: lambda st, now: s.note("Jarvis: Good evening, sir. Two trades are open. The exam is in 5 days.", now),
                    5: speak("Good evening, sir. Two trades are open.", 4.0), 9: speak("The exam is in 5 days.", 2.0), 11: quiet}, 16)
    assert at(seen, 1)[1:4] == ("ball", "", "listening")
    assert at(seen, 2.2)[4] == "“How is my day?”" and at(seen, 3)[1] == "mind" and at(seen, 3)[3] == "thinking"
    assert at(seen, 5.5)[1:] == ("ball", "", "speaking", "Good evening, sir.")            # no figure for it: the ball, and no card
    assert at(seen, 7.6)[1:] == ("candles", "bingx", "speaking", "Two trades are open.")
    assert at(seen, 9.5)[1:] == ("book", "exam", "speaking", "The exam is in 5 days.")
    assert at(seen, 12)[1] == "book" and at(seen, 13)[1:3] == ("ball", "") and at(seen, 15) == (15.0, "ball", "", "idle", "")
    assert [x for x in seen if x[1] == "mind" and x[0] > 5] == []                       # nothing of "thinking" comes back while he speaks


def test_a_sentence_without_a_figure_stays_with_the_one_before():
    s = scene.Stage()
    seen = play(s, {0: speak("The exam is in 5 days. You will be fine, sir. Bitcoin is up.", 9.0)}, 9)
    assert [k for i, k in enumerate(x[1:3] for x in seen) if not i or k != seen[i - 1][1:3]] == [("book", "exam"), ("candles", "market")]


def test_an_answer_that_is_not_spoken_is_shown():
    """Written in the window, or the voice is off: the words come by themselves, after a moment in which the voice may begin."""
    s = scene.Stage()
    seen = play(s, {0: lambda st, now: s.note("Jarvis: The exam is in 5 days.", now)}, 8)
    assert at(seen, 1)[1] == "ball" and at(seen, 2)[1:3] == ("book", "exam") and at(seen, 7)[1:3] == ("ball", "")
    s = scene.Stage()                                             # the sign of the app that nothing will be spoken
    seen = play(s, {0: lambda st, now: s.note("Jarvis: The exam is in 5 days.", now), .3: lambda st, now: st.update(ack=1)}, 2)
    assert at(seen, .6)[1] == "book"


def test_what_is_spoken_counts_not_what_was_written():
    """The voice says a shorter text than the one in the list: only the spoken one is on the stage."""
    s = scene.Stage()
    seen = play(s, {0: lambda st, now: s.note("Jarvis: The exam is in 5 days. Bitcoin is up.", now), 1: speak("All is well, sir.", 4.0)}, 5)
    assert {x[4] for x in seen if x[0] > 1.1} == {"All is well, sir."} and {x[1] for x in seen} == {"ball"}


def test_a_word_while_he_thinks():
    """"I am on it, the exam first": it stays for as long as it is said, then the light circles on."""
    s = scene.Stage()
    seen = play(s, {0: lambda st, now: st.update(ui="thinking"),
                    1: lambda st, now: st.update(caption=("The exam first, it is in 5 days.", now, 2.0)),
                    3: lambda st, now: st.update(caption=None)}, 5)
    assert [at(seen, x)[1] for x in (.5, 2, 4)] == ["mind", "book", "mind"]


def test_the_question_tells_what_a_short_answer_is_about():
    s = scene.Stage()
    seen = play(s, {0: lambda st, now: s.note("You: When is my next exam?", now),
                    .5: lambda st, now: s.note("Jarvis: In five days, sir.", now),
                    1: speak("In five days, sir.", 2.0)}, 2)
    assert at(seen, 1.5)[1:3] == ("book", "exam")


def test_what_needs_him_is_amber():
    s = scene.Stage()
    seen = play(s, {1: lambda st, now: s.alert("DOGE is close to its stop. Shall I close it?", now)}, 20)
    assert at(seen, 1.5)[1:] == ("ball", "bingx", "warn", "DOGE is close to its stop.") and at(seen, .5)[3] == "idle"
    assert at(seen, 14)[3] == "warn" and at(seen, 16)[1:] == ("ball", "", "idle", "")
    s = scene.Stage()                                             # as soon as he speaks to Jarvis it is seen
    seen = play(s, {1: lambda st, now: s.alert("DOGE is close to its stop.", now), 3: lambda st, now: st.update(ui="listening")}, 5)
    assert at(seen, 2)[3] == "warn" and at(seen, 4)[1:] == ("ball", "", "listening", "")


def test_a_cup_of_coffee_when_he_should_get_up():
    s = scene.Stage()
    text = "☕ You have been sitting there for 3 h without a pause, sir. Five minutes on your feet and a glass of water."
    seen = play(s, {1: lambda st, now: s.told(text, now)}, 20)
    assert at(seen, 2)[1] == "cup" and at(seen, 2)[3] == "rest" and at(seen, 2)[4].startswith("You have been sitting")
    assert at(seen, 19)[1:] == ("ball", "", "idle", "")
    s = scene.Stage()
    seen = play(s, {1: lambda st, now: s.told("New mail: Shop", now), 2: lambda st, now: s.told("\U0001F6A8 DOGE closed", now)}, 5)
    assert at(seen, 1.5)[1] == "ball" and at(seen, 3)[3] == "warn"
    s = scene.Stage()                                             # while he speaks nothing comes in between
    seen = play(s, {.5: speak("The exam is in 5 days, sir.", 4.0), 1: lambda st, now: s.told(text, now)}, 4)
    assert at(seen, 2)[1] == "book"


def test_every_half_hour_the_light_shows_the_time(monkeypatch):
    clock = {"h": 18, "m": 30, "s": 3}
    monkeypatch.setattr(scene.time, "localtime",
                        lambda now: type("T", (), {"tm_hour": clock["h"], "tm_min": clock["m"], "tm_sec": clock["s"]}))
    s = scene.Stage()
    s.tick(1.0, {"ui": "idle"}, None)
    assert (s.figure, s.text) == ("words", "18:30")
    clock["s"] = 8
    s.tick(2.0, {"ui": "idle"}, None)
    assert s.figure == "ball"
    clock["s"] = 3
    s.tick(3.0, {"ui": "listening"}, None)                        # never while he talks to Jarvis
    assert s.figure == "ball"


def test_a_break_dims_the_light():
    s = scene.Stage()
    seen = play(s, {0: speak("Might I request five minutes, sir?", 3.0)}, 2)
    assert at(seen, 1)[1:4:2] == ("cup", "rest")


def test_every_figure_and_mood_exists():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    figures = open(os.path.join(here, "figures.py"), encoding="utf-8").read()
    hud = open(os.path.join(here, "jarvis_hud.py"), encoding="utf-8").read()
    for _, _, figure, card in scene.TOPICS:
        assert '"%s": ' % figure in figures and (card is None or '"%s": self.' % card in hud)
    assert all('"%s": ((' % mood in hud for mood in scene.MOODS if mood != "starting")
