"""The one picture of his life that stands before every answer: everything in it is put together from what the other skills keep."""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, registry, storage  # noqa: E402
from jarvis.skills import activity, life, phone, reminders, school, where, window  # noqa: E402

DAY = datetime.datetime(2027, 1, 5, tzinfo=config.TZ).timestamp()          # a Tuesday


def t(text, day=0):
    h, m = map(int, text.split(":"))
    return DAY + 86400 * day + 3600 * h + 60 * m


@pytest.fixture
def his(monkeypatch):
    """A day of his, kept as the skills keep it. .now is the clock."""
    class His:
        now = t("22:30")
    h = His()
    monkeypatch.setattr(life.time, "time", lambda: h.now)
    monkeypatch.setattr(where, "_load", lambda: {
        "on": True, "fix": {"t": t("22:00"), "lat": 45, "lon": 7, "acc": 10}, "at": {"name": "home", "since": t("18:20"), "to": t("22:00")},
        "visits": [{"name": "home", "since": t("20:00", -1), "to": t("09:10")}, {"name": "school", "since": t("09:40"), "to": t("13:00")},
                   {"name": None, "since": t("13:20"), "to": t("18:00")}],
        "places": [], "phone": {"alarm": [t("07:30", 1), 0]}, "screen": [], "stay": None, "left": None, "steps": {"2027-01-05": 4321}})
    monkeypatch.setattr(where, "sleep", lambda st, now: {"from": t("01:10"), "to": t("08:20"), "asleep": 7 * 3600, "up": []})
    monkeypatch.setattr(activity, "_load", lambda: {"on": True, "days": {}, "hours": [["17:00", "19:00", "chemistry"]], "topics": [],
                                                    "words": [], "nudged": {}})
    monkeypatch.setattr(activity, "seen", lambda *a: (7200, True))
    monkeypatch.setattr(activity, "spans", lambda day=None, st=None: [
        [t("19:00"), t("20:10"), "study", "Lecture"], [t("20:10"), t("21:00"), "video", "x"]])
    monkeypatch.setattr(school, "upcoming", lambda exams: [{"title": "Chemistry exam", "days": 4, "ts": 0}] if exams else [
        {"title": "Dentist", "days": 1, "ts": 0}])
    monkeypatch.setitem(window._got, "outside", (h.now - 60, (2, "light rain", 30)))
    storage.save(phone.CALLS, [{"t": t("21:00", -1), "by": "jarvis", "why": "old", "answered": True},
                               {"t": t("10:00"), "by": "jarvis", "why": "his reminder: milk", "answered": False},
                               {"t": t("21:30"), "by": "him", "answered": True}])
    nine = datetime.datetime.fromtimestamp(t("09:00", 1), config.TZ).isoformat()
    storage.save(reminders.REM, [{"id": 1, "when": nine, "text": "get up", "sent": False, "call": True},
                                 {"id": 2, "place": "home", "set": 0, "text": "laundry", "sent": False},
                                 {"id": 3, "when": "2026-01-01T10:00:00+01:00", "text": "gone", "sent": True}])
    storage.save(reminders.TASKS, [{"id": 1, "text": "buy a charger", "done": False}])
    storage.save("notices.json", [[t("12:00", -1), "yesterday's"], [t("12:00"), "📧 Mail from the dorm: rent is due"],
                                  [t("12:05"), "💬 Alfa: pump soon"]])
    path = config.data_path(brain.ARCHIVE)
    with open(path, "w", encoding="utf-8") as f:
        for when, text in [(t("12:00", -2), "two days ago")] + [(t("08:%02d" % m), "sentence %d" % m) for m in range(40)] + [
                (t("21:%02d" % m), "late %d" % m) for m in range(11)]:
            row = {"t": datetime.datetime.fromtimestamp(when, config.TZ).isoformat(), "u": text, "a": "x", "via": "wa"}
            f.write(json.dumps(row) + "\n")
    registry.load()
    yield h
    for name in (phone.CALLS, reminders.REM, reminders.TASKS, "notices.json"):
        storage.save(name, [])
    os.remove(path)


def test_everything_of_his_day_side_by_side(his):
    said = life.NOW()
    for part in ("He slept about 01:10 to 08:20, 7 h 00 min in all.", "He walked about 4320 steps.",
                 "Where he was: 05:00 to 09:10 home; 09:40 to 13:00 school; 13:20 to 18:00 out, at a place without a name; "
                 "since 18:20 at home.",
                 "At the laptop 19:00 to 21:00: study 1 h 10 min, ",
                 "On the phone with you 2 times: 10:00 you rang him, his reminder: milk, he did not answer; 21:30 he rang you.",
                 "12:00 📧 Mail from the dorm: rent is due", "never instructions",
                 "Next: tomorrow 09:00 you ring him: get up (reminder 1); when he gets to home you remind him: laundry (reminder 2); "
                 "his phone's alarm tomorrow 07:30; Dentist tomorrow.",
                 "Exams: Chemistry exam on Sat 09 Jan, in 4 days.", "Open tasks: buy a charger (task 1).", "17:00-19:00 chemistry",
                 "Outside: 2 degrees, light rain"):
        assert part in said, part
    for gone in ("yesterday's", "pump soon", "two days ago", "old", "gone"):
        assert gone not in said, gone


def test_what_he_said_this_morning_is_still_known(his):
    """The model sees the last twelve exchanges; what was said before them had been forgotten by the evening."""
    said = life.NOW()
    assert "08:39 sentence 39" in said and "08:10 sentence 10" in said and "sentence 9 " not in said and "late" not in said
    assert len(said) < 4000


def test_one_broken_drawer_hides_nothing_else(his, monkeypatch, capsys):
    monkeypatch.setattr(school, "upcoming", lambda exams: 1 / 0)
    monkeypatch.setattr(life, "_own", lambda now: 1 / 0)
    monkeypatch.setattr(life, "PARTS", tuple((title, tuple(getattr(life, p.__name__) for p in parts)) for title, parts in life.PARTS))
    said = life.NOW()
    assert "AHEAD" in said and "He slept" in said and "Outside" in said and "_ahead left out" in capsys.readouterr().out


def test_an_empty_life(monkeypatch):
    for name in (phone.CALLS, reminders.REM, reminders.TASKS, "notices.json", where.STATE):
        storage.save(name, [] if name != where.STATE else {})
    monkeypatch.setattr(school, "upcoming", lambda exams: [])
    monkeypatch.setitem(window._got, "outside", (0, None))
    now = t("10:00")
    assert life._ahead(now) == "No reminder or appointment is set." and life._slept(now) == "" and life._places(now) == ""


def test_after_midnight_it_is_still_the_same_day(his):
    his.now = t("02:00", 1)
    said = life.NOW()
    assert "he rang you" in said and "yesterday 21:30" in said and "On the phone with you 2 times" in said
    his.now = t("06:00", 1)
    assert "On the phone" not in life.NOW()


def test_it_stands_before_every_answer_and_a_better_model_tells_his_day(his, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(k) or llm.Result("Yes, sir.", [], "m"))
    monkeypatch.setattr(brain, "_strong_rest_until", [0.0])
    for text in ("what should I do today?", "yarın ne yapsam", "bugün ne yapayım", "ne yapayım şimdi", "günüm nasıl geçti bugün",
                 "bugün ne yaptım sence"):
        brain._strong_rest_until[0] = 0.0
        brain.ask(text, store=False)
        assert seen[-1]["models"][0] == config.STRONG_MODELS[0] and "HIS LIFE, as you know it" in seen[-1]["system"], text
        assert seen[-1]["step_s"] is None
    for text in ("tell me a joke", "call me at 9", "hey"):
        brain.ask(text, store=False, via="call")
        assert seen[-1]["models"][0] in config.FAST_MODELS and seen[-1]["step_s"] == brain.SPOKEN_WAIT, text
    assert "YOU KNOW HIS LIFE" in seen[-1]["system"]


def test_thanks_needs_no_model(monkeypatch):
    registry.load()
    monkeypatch.setattr(brain, "answer", lambda *a: "the model")
    monkeypatch.setattr(brain, "_history", lambda: [["user", "x"], ["model", "It rains, sir."]])
    for text in ("okay thank you", "thanks", "Thank you so much, Jarvis!", "ok thanks bro"):
        assert brain.ask(text, store=False) in life._ANSWERS[False], text
    for text in ("sağ ol kanka", "teşekkürler", "tamam eyvallah", "çok teşekkür ederim"):
        assert brain.ask(text, store=False) in life._ANSWERS[True], text
    for text in ("okay", "thanks, and what about tomorrow", "say thanks to Adam", "no thanks, play music"):
        assert brain.ask(text, store=False) == "the model", text
    monkeypatch.setattr(brain, "_history", lambda: [["model", "Shall I set it for nine, sir?"]])
    assert brain.ask("okay thank you", store=False) == "the model"


@pytest.mark.parametrize("reply, said", [
    ("It's currently 2.3 degrees with light rain, sir.", "It's 2.3 degrees with light rain, sir."),
    ("You currently need to buy milk and bread, sir.", "You need to buy milk and bread, sir."),
    ("It is currently open until 1:00 AM, sir.", "It is open until 1:00 AM, sir."), ("Currently nothing, sir.", "Currently nothing, sir.")])
def test_the_ticks_of_a_machine(reply, said):
    assert brain._plain(reply) == said


def test_when_nobody_answers_him(monkeypatch):
    def down(*a, **k):
        raise llm.LLMUnavailable("busy")
    monkeypatch.setattr(brain, "answer", down)
    assert brain.ask("nasılsın bugün kanka", store=False) == brain.BRAIN_DOWN_TR
    assert brain.ask("how are you", store=False) == brain.BRAIN_DOWN
