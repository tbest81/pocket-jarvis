"""When he speaks up by himself, what he keeps in mind, and what he sees coming (1 Jan). A Tuesday with a fixed clock."""
import datetime
import json
import os
import sys
import time
import types
import zoneinfo

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import paid, brain, config, holidays, llm, registry, storage  # noqa: E402
from jarvis.skills import activity, coach, foresight, life, mail, manners, mind, phone, reminders  # noqa: E402
from jarvis.skills import school, shopping, spending, welcome, where, window  # noqa: E402


def at(hhmm, day=5):
    h, m = hhmm.split(":")
    return datetime.datetime(2027, 1, day, int(h), int(m), tzinfo=config.TZ).timestamp()


@pytest.fixture
def him(monkeypatch):
    registry.load()
    for name in (activity.STATE, where.STATE, "notices.json", phone.CALLS, reminders.REM, welcome.EQUITY):
        storage.save(name, {} if name in (activity.STATE, where.STATE) else [])
    h = types.SimpleNamespace(now=at("15:00"), got=[], up=True, calling=False, exams=[], dates=[])
    monkeypatch.setattr(time, "time", lambda: h.now)
    monkeypatch.setattr(phone, "on_the_phone", lambda: h.calling)
    monkeypatch.setattr(school, "upcoming", lambda exams: h.exams if exams else h.dates)
    brain._talk.update(at=None, rows=[])

    def send(text):
        h.got.append(text)
        return h.up

    def says(text, clock=None, answer="Very well, sir.", day=5):
        h.now = at(clock, day) if clock else h.now
        storage.append_line(brain.ARCHIVE, json.dumps({
            "t": datetime.datetime.fromtimestamp(h.now, config.TZ).isoformat(), "u": text, "a": answer, "via": "wa"}))
        storage.save(brain.HIST, brain._history() + [["user", text], ["model", answer]])

    def did(*rows, day=5):
        h.now = at(rows[-1][1], day)
        activity._route_activity({"spans": [[at(a, day), at(b, day), k, n] for a, b, k, n in rows]})
    h.send, h.says, h.did, h.at = send, says, did, lambda c, day=5: setattr(h, "now", at(c, day))
    h.say = lambda kind="how", text="How was it, sir?": manners.say(send, kind, text, h.now)
    yield h
    for name in (activity.STATE, where.STATE):
        storage.save(name, {})


# ---------------------------------------------------------------- is this the moment?
def test_a_few_times_a_day_and_never_in_a_row(him):
    him.says("selam", "10:00")
    told = []
    for minute in range(0, 13 * 60, 5):
        him.now = at("10:05") + minute * 60
        if minute % 120 == 0:
            him.says("tamam")                                            # he is there and answers
        if him.say():
            told.append(him.now)
    assert len(told) == manners.MOST == 4 and all(b - a >= manners.GAP for a, b in zip(told, told[1:]))
    him.says("selam", "10:00", day=6)
    him.at("10:05", 6)
    assert him.say()                                                     # a new day


@pytest.mark.parametrize("clock, ok", [("02:30", False), ("08:59", False), ("23:00", False), ("12:30", True), ("22:55", True)])
def test_not_at_night(him, clock, ok):
    him.at(clock)
    assert him.say() is ok
    him.at("23:30")
    assert not him.say("how") and (him.say("evening", "So that was today.") or ok)


def test_not_before_he_is_up(him):
    him.at("10:30")
    assert not him.say() and "asleep" in manners.why_not("how", now=him.now)
    storage.save(where.STATE, {"on": True, "screen": [[at("10:28"), None]]})
    assert not him.say()                                                 # a look at the clock
    storage.save(where.STATE, {"on": True, "screen": [[at("10:20"), None]]})
    assert him.say()
    storage.save(manners.STATE, {})
    storage.save(where.STATE, {"on": True, "screen": [[at("04:00"), at("04:10")]]})
    for clock, ok in (("12:00", False), ("13:50", False), ("14:00", True)):       # until two he may sleep on
        him.at(clock)
        assert him.say() is ok


def test_who_sits_at_the_laptop_or_talks_is_up(him):
    storage.save(where.STATE, {"on": True, "screen": [[at("01:00"), at("01:10")]]})
    him.did(("10:00", "10:20", "video", "x"))
    him.at("10:45")
    assert not him.say()                                                 # 25 minutes ago
    him.at("10:35")
    assert him.say()
    storage.save(manners.STATE, {})
    him.says("günaydın", "11:00")
    him.at("11:15")
    assert him.say()
    storage.save(manners.STATE, {})
    him.at("11:21")
    assert not him.say()


def test_he_has_just_stopped_studying(him):
    him.did(("14:00", "14:50", "study", "x"), ("14:50", "15:00", "chat", "WhatsApp"))
    assert him.say()                                                     # ten minutes of chat: that is a pause
    storage.save(manners.STATE, {})
    him.did(("15:00", "15:20", "study", "x"), ("15:20", "15:23", "web", "x"))
    assert not him.say()
    him.at("15:31")
    assert him.say()


def test_the_evening_word_not_when_he_is_in_bed(him):
    storage.save(where.STATE, {"on": True, "screen": [[at("20:00"), at("20:30")], [at("22:20"), at("22:40")]]})
    him.at("23:25")
    assert not him.say("evening")
    storage.save(where.STATE, {"on": True, "screen": [[at("22:20"), at("22:40")], [at("23:10"), None]]})
    assert him.say("evening")


def test_not_while_he_studies_or_talks(him):
    him.did(("14:00", "15:00", "study", "x"))
    assert not him.say() and manners.say(him.send, "alarm", "x", him.now, while_he_studies=True)
    storage.save(manners.STATE, {})
    him.at("15:08")
    him.calling = True
    assert manners.why_not("how", now=him.now) == "on the phone"
    him.calling = False
    him.says("what time is it")
    assert "middle of a talk" in manners.why_not("how", now=him.now)
    him.now += 200
    assert him.say()


def test_less_when_he_does_not_answer(him):
    him.at("12:00")
    assert him.say()
    him.at("13:30")
    assert him.say()
    him.at("17:40")                                                      # the first two stand there without a word of his
    assert manners.unanswered(manners._load(), him.now) == 2 and not him.say()
    him.at("12:00", 6)
    assert him.say()
    him.at("14:00", 6)
    assert manners.why_not("how", now=him.now).startswith("too soon")    # three times the distance now
    him.at("15:50", 6)
    assert him.say()
    him.at("20:30", 6)
    assert manners.why_not("how", now=him.now) == "enough for today"
    him.says("sorry, busy day", "20:31", day=6)
    him.at("20:40", 6)
    assert him.say()                                                     # he is there again: as always


def test_what_did_not_go_out_was_not_said(him):
    him.up = False
    assert not him.say() and not manners._load()["sent"]
    him.up = True
    assert him.say()


@pytest.mark.parametrize("about, blocked", [
    ("chemistry", ["How did chemistry go, sir?", "Chemistry mid-term 2: 4 days"]), ("kimyayı", ["Kimya nasıl geçti?"]),
    ("the evening summary", ["evening:x"]), ("mola", ["break:x"]), ("stop asking about the exam", ["exam:x"]),
    ("sınav", ["exam:x"])])
def test_what_he_does_not_want_to_hear(him, about, blocked):
    assert "will not bring that up" in manners.be_quiet(0, about)
    for x in blocked:
        kind, text = x.split(":", 1) if x.split(":")[0] in manners.ABOUT else ("how", x)
        assert manners.unwanted(kind, text), x
    assert not manners.unwanted("how", "How was the cinema, sir?") and him.say("how", "How was the cinema, sir?")
    assert about in manners.NOW()
    manners.speak_again(about)
    assert not manners.NOW() and not any(manners.unwanted("how", x) for x in blocked)


def test_not_today(him):
    assert "until Wed 03:00" in manners.be_quiet(12, "chemistry") and manners.unwanted("how", "chemistry?")
    him.at("04:00", 6)
    assert not manners.unwanted("how", "chemistry?") and not manners.NOW()


def test_not_now(him):
    him.says("sus biraz ya", "15:00")
    assert "until Tue 18:00" in manners.be_quiet(3)
    him.at("17:30")
    assert not him.say() and "quiet" in manners.NOW()
    him.at("18:10")
    assert him.say()
    manners.be_quiet(0)
    him.at("18:10", 25)
    assert not him.say()
    manners.speak_again()
    assert him.say()
    for wrong in ("x", None, -5, float("nan"), float("inf"), 1e12):
        assert "write nothing by yourself" in manners.be_quiet(wrong)


@pytest.mark.parametrize("about", ["trades", "işlem bildirimleri", "price alerts", "banka mailleri"])
def test_about_his_money_he_is_always_told(him, about):
    assert manners.be_quiet(0, about).startswith("FAILED") and not manners._load()["never"]


def test_no_mails_any_more(him, monkeypatch):
    monkeypatch.setattr(mail, "QUIET_UNTIL_HOUR", 0)
    monkeypatch.setattr(mail, "_list", lambda q, n: [{"id": "1", "from": "Shop <a@b.c>", "subject": "Sale", "snippet": ""}])
    storage.save(mail.STATE, {"seen": [], "init": True, "warned": False})
    manners.be_quiet(0, "mails")
    mail._poll(him.send)
    assert not him.got and mail._load_state()["seen"] == ["1"]
    manners.speak_again("mail")
    storage.save(mail.STATE, {"seen": [], "init": True, "warned": False})
    mail._poll(him.send)
    assert him.got == ["New mail:\n- Shop: Sale"]


def test_his_answer_is_understood_as_one(him, monkeypatch):
    him.says("dişçiye gidiyorum", "13:00")
    him.at("15:30")
    assert him.say("how", "Dişçi nasıldı efendim?")
    assert brain._history()[-1] == ["model", "Very well, sir.\n\nDişçi nasıldı efendim?"]
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(contents) or llm.Result("Geçmiş olsun efendim.", [], "m"))
    him.now += 600
    brain.ask("iyiydi ya, bitti", store=False)
    assert "Dişçi nasıldı efendim?" in "".join(p.text for p in seen[-1][-1].parts) and "may be the answer" in seen[-1][-1].parts[-1].text
    him.says("iyiydi ya, bitti")
    him.now += 60
    brain.ask("bugün hangi gündeyiz", store=False)
    assert "may be the answer" not in "".join(p.text or "" for p in seen[-1][-1].parts)


@pytest.mark.parametrize("said, wrong", [
    ("Very well, I'll be quiet, sir.", True), ("Tamam efendim, bir daha sormam.", True), ("I won't ask again, sir.", True),
    ("It will be quiet outside tonight, sir.", False), ("You won't need a coat, sir.", False)])
def test_a_promise_to_be_quiet_needs_the_deed(him, said, wrong):
    assert bool(brain._violation("hm", said, [])) is wrong and not brain._violation("hm", said, ["be_quiet"])


def test_the_language_he_writes_in(him):
    assert manners.in_turkish()
    for text in ("what is the weather", "call me at nine", "and the price of it", "tamam"):
        him.says(text)
    assert not manners.in_turkish()


# ---------------------------------------------------------------- what he says in passing
@pytest.fixture
def reader(him, monkeypatch):
    r = types.SimpleNamespace(asked=[], answer={"new": [], "over": []})

    def call(contents, **k):
        r.asked.append(contents[0])
        if isinstance(r.answer, Exception):
            raise r.answer
        return r.answer
    monkeypatch.setattr(llm, "call", call)
    monkeypatch.setattr(llm, "text_of", lambda x: x if isinstance(x, str) else json.dumps(x))
    return r


DENTIST = {"what": "Çarşamba 15:00'te dişçi", "when": "2027-01-06T15:00", "ask": "2027-01-06T17:00",
           "question": "Dişçi nasıl geçti efendim?"}


def test_it_is_kept_and_asked_about_once(him, reader):
    reader.answer = {"new": [DENTIST], "over": []}
    him.says("yarın 3te dişçiye gidiyorum ya", "20:00")
    assert not mind.read() and not reader.asked                                 # the talk may go on
    him.now += 160
    assert mind.read() and not mind.read() and len(reader.asked) == 1           # once
    assert "yarın 3te dişçiye gidiyorum" in reader.asked[0] and "Tuesday 2027-01-05 20:02" in reader.asked[0]
    assert "Çarşamba 15:00'te dişçi (Wed 06 Jan 15:00; said Tue 05 Jan 20:02)" in mind.in_short(him.now)
    assert not mind.ask(him.send)
    for clock in ("16:59", "17:01", "17:02", "20:00"):
        him.at(clock, 6)
        mind.ask(him.send)
    assert him.got == ["Dişçi nasıl geçti efendim?"] and "you have asked him" in mind.in_short(him.now)
    him.at("12:00", 10)
    mind._tidy(him.now)
    assert not mind.in_short(him.now)


def test_a_long_talk_is_read_while_it_goes_on(him, reader):
    for minute in range(0, 16, 2):
        him.says("bugün kampüste çok kalabalıktı ya", "20:%02d" % minute)
        assert not mind.read()
    him.says("neyse ben çıkıyorum birazdan", "20:16")
    assert mind.read() and len(reader.asked) == 1 and "kalabalıktı" in reader.asked[0]


def test_the_day_of_it_changes_and_the_question_with_it(him, reader):
    reader.answer = {"new": [DENTIST], "over": []}
    him.says("yarın 3te dişçiye gidiyorum", "20:00")
    him.now += 200
    mind.read()
    reader.answer = {"new": [dict(DENTIST, when=None, ask=None, question=None)], "over": []}
    him.says("yarınki dişçi için biraz gerginim", "21:00")
    him.now += 200
    mind.read()
    assert mind._load()["things"][0]["ask"] == at("17:00", 6) and mind._load()["things"][0]["when"] == at("15:00", 6)     # as it was
    reader.answer = {"new": [dict(DENTIST, when="2027-01-08T15:00", ask=None, question=None)], "over": [1]}
    him.says("dişçi cumaya kaldı", "22:00")
    him.now += 200
    mind.read()
    (got,) = mind._load()["things"]
    assert got["when"] == at("15:00", 8) and got["ask"] is None                # the old question would come two days too early
    assert "1: Çarşamba" in reader.asked[-1] and "Known already:\nnothing" in reader.asked[0]


def test_two_visits_to_the_same_man_are_two(him, reader):
    reader.answer = {"new": [DENTIST, dict(DENTIST, when="2027-01-20T15:00", ask="2027-01-20T18:00")], "over": []}
    him.says("yarın dişçi var, iki hafta sonra bir daha", "20:00")
    him.now += 200
    mind.read()
    assert len(mind._load()["things"]) == 2


def test_it_waits_for_a_good_moment_but_not_for_ever(him, reader):
    reader.answer = {"new": [dict(DENTIST, ask="2027-01-06T22:30")], "over": []}
    him.says("yarın akşam dişçi var bana", "20:00")
    him.now += 200
    mind.read()
    him.did(("21:00", "22:40", "study", "x"), day=6)
    assert not mind.ask(him.send)
    him.at("23:20", 6)
    assert not mind.ask(him.send)                                              # at night
    him.at("12:10", 7)
    assert mind.ask(him.send)
    old = {"id": 1, "what": "x y", "when": None, "ask": at("12:00", 6), "question": "?", "t": at("12:00", 5)}
    storage.save(mind.STATE, {"things": [old]})
    him.at("15:10", 7)
    assert not mind.ask(him.send) and not mind._load()["things"][0]["ask"]     # a day too late: nobody asks any more


def test_what_he_told_just_now_is_read_before_he_is_asked(him, reader):
    reader.answer = {"new": [DENTIST], "over": []}
    him.says("yarın 3te dişçiye gidiyorum", "20:00")
    him.now += 200
    mind.read()
    him.says("dişçiden çıktım, çok acıdı ama bitti", "17:05", day=6)
    him.now += 130
    assert not mind.ask(him.send)
    reader.answer = {"new": [], "over": [1]}
    him.now += 60
    assert mind.read() and not mind.ask(him.send) and not mind._load()["things"] and not him.got


def test_said_again_with_another_day(him, reader):
    reader.answer = {"new": [DENTIST], "over": []}
    him.says("yarın 3te dişçiye gidiyorum", "20:00")
    him.now += 200
    mind.read()
    later = dict(DENTIST, what="dişçi 17:00'ye alındı", when="2027-01-06T17:00", ask="2027-01-06T19:00")
    reader.answer = {"new": [later], "over": []}
    him.says("dişçiyi 5e aldılar yarın", "21:00")
    him.now += 200
    mind.read()
    things = mind._load()["things"]
    assert len(things) == 1 and things[0]["id"] == 1 and things[0]["when"] == at("17:00", 6) and things[0]["ask"] == at("19:00", 6)


@pytest.mark.parametrize("answer", [
    "nothing", "[]", "{}", {"new": None}, {"new": ["x"]}, {"new": [{"what": 5}]}, {"new": [{"what": "x" * 500}]}, {"over": ["a", None]},
    {"new": [{"what": "a trip", "when": "2031-01-01T10:00", "ask": "soon", "question": "x"}], "over": [99]},
    {"new": [{"what": "a trip", "when": "2027-01-06T15:00", "ask": "2027-01-06T10:00", "question": "How was it, sir?"}]},
    {"new": [{"what": "a trip", "when": None, "ask": "2027-01-06T10:00", "question": "Tell me"}]}])
def test_a_strange_answer_does_no_harm(him, reader, answer):
    reader.answer = answer
    him.says("hafta sonu bir yere gidiyorum", "20:00")
    him.now += 200
    mind.read()
    assert all(x["ask"] is None for x in mind._load()["things"]) and isinstance(mind.in_short(him.now), str)
    for day in range(6, 20):
        him.at("15:00", day)
        mind.ask(him.send)
        mind._tidy(him.now)
    assert not him.got and not mind._load()["things"]


def test_google_is_away(him, reader):
    reader.answer = llm.LLMUnavailable("x")
    him.says("yarın maça gidiyorum kanka", "20:00")
    for _ in range(60):
        him.now += 60
        mind.read()
    assert len(reader.asked) == 4                                              # then it is given up, and the next talk is read again
    reader.answer = {"new": [dict(DENTIST, what="maç", question="Maç nasıldı?")], "over": []}
    him.says("bilet 30 euroymuş maça", "21:30")
    him.now += 200
    assert mind.read() and len(mind._load()["things"]) == 1


def test_small_talk_costs_nothing(him, reader):
    for text in ("ok", "thanks", "trade durum bak", "usage?", "(document: x.pdf) what is this about"):
        him.says(text, "20:00")
    him.now += 200
    assert not mind.read() and not reader.asked and not mind._due(mind._load(), him.now)


@pytest.mark.parametrize("said, worth", [
    ("hastayım", True), ("maça gidiyorum", True), ("i'm ill", True), ("dişçim var", True), ("akşama gidicem", True),
    ("neredeyim", False), ("teşekkür ederim", False), ("hava nasıl", False), ("ok", False), ("süper", False), ("ne yaptım", False)])
def test_short_but_about_himself(said, worth):
    assert bool(mind._worth([(0, said, "")])) is worth


def test_a_day_has_a_limit(him, reader):
    for n in range(60):
        him.says("bugün biraz yürüdüm dışarıda")
        him.now += 200
        mind.read()
    assert len(reader.asked) == mind.ROUNDS


# ---------------------------------------------------------------- what he sees coming
CHEM = {"title": "Chemistry mid-term 2 exam", "days": 1, "ts": at("09:00", 6), "timed": True}


def test_an_exam_in_the_morning_and_no_alarm(him):
    him.exams = [CHEM]
    him.at("15:00")
    assert not foresight.look(him.send)
    him.at("20:10")
    assert foresight.look(him.send) and not foresight.look(him.send)
    assert him.got == ["Yarın saat 09:00: Chemistry mid-term 2 exam, efendim, ama sizi uyandıracak bir şey görmüyorum. "
                       "Saat 07:30 gibi arayayım mı?"]


@pytest.mark.parametrize("what", ["alarm", "call", "afternoon", "no hour"])
def test_nothing_to_worry_about(him, what):
    him.exams, him.now = [dict(CHEM)], at("20:10")
    if what == "alarm":
        storage.save(where.STATE, {"on": True, "phone": {"alarm": [at("07:00", 6), him.now]}})
    elif what == "call":
        storage.save(reminders.REM, [{"id": 1, "when": "2027-01-06T07:00", "text": "up", "call": True, "sent": False}])
    elif what == "afternoon":
        him.exams[0]["ts"] = at("14:00", 6)
    else:
        him.exams[0]["timed"] = False
    assert not foresight.look(him.send) and not him.got


def test_the_phone_that_is_to_wake_him_is_empty(him):
    him.at("22:00")
    ph = {"alarm": [at("07:00", 6), him.now], "battery": [14, him.now - 300], "charging": [False, him.now - 5000]}
    storage.save(where.STATE, {"on": True, "phone": ph})
    for wrong in ({"battery": [60, him.now]}, {"battery": [14, him.now - 9000]}, {"charging": [True, him.now]}, {"alarm": [0, 0]}):
        storage.save(where.STATE, {"on": True, "phone": {**ph, **wrong}})
        assert not foresight.look(him.send), wrong
    storage.save(where.STATE, {"on": True, "phone": ph})
    assert foresight.look(him.send) and not foresight.look(him.send) and "yüzde 14" in him.got[0] and "07:00" in him.got[0]


def test_how_was_the_exam(him):
    him.exams, him.now = [dict(CHEM, days=0, ts=at("09:00"))], at("09:30")
    foresight.look(him.send)
    him.exams = []                                                             # the next time it is no longer among the dates
    him.at("11:30")
    assert not foresight.look(him.send)
    him.at("12:05")
    assert foresight.look(him.send) and him.got == ["Chemistry mid-term 2 exam nasıl geçti efendim?"]
    him.at("18:00")
    assert not foresight.look(him.send)


# ---------------------------------------------------------------- the coach
def test_what_is_left_is_spread_over_the_days(him):
    him.exams = [dict(CHEM, days=5)]
    said = coach.exam_topics("chemistry", "atoms, bonds, gases, thermodynamics, kinetics, acids, redox, organic")
    assert said == ("Noted for Chemistry mid-term 2 exam. Chemistry mid-term 2 exam is in 5 days. Done 0 of 8. For today: atoms, bonds. "
                    "After that: gases, thermodynamics, kinetics, acids, redox, organic.")
    assert "Done 1 of 8: gases. For today: atoms." in coach.studied("gases")
    assert "Today's share is done. After that" in coach.studied("atoms ve")
    assert "Done 2 of 8" in coach.studied("bonds", again=True) and coach.share(him.exams[0])[1][-1]["name"] == "bonds"
    assert "9" in coach.studied("lab safety")                                  # he names one that was not on the list
    coach.exam_topics("", "redox reactions; atoms")
    assert len(coach._load()[CHEM["title"]]) == 9
    him.at("15:00", 6)
    him.exams[0]["days"] = 1
    assert "too late to begin all of it" in coach.exam_plan()


def test_an_exam_that_does_not_exist(him):
    assert coach.exam_topics("chemistry", "atoms").startswith("There is no exam ahead") and coach.studied("atoms") == coach.LATER
    him.exams = [dict(CHEM, days=5)]
    assert coach.studied("integrals", "calculus").startswith(coach.NONE[:40]) and not coach._load()
    assert "You do not know its topics yet" in coach.exam_plan("chemistry")
    assert "None of his exams is called that. They are: Chem" in coach.exam_plan("calculus")


def test_the_question_in_the_evening(him):
    assert coach.question() == ""
    him.exams = [dict(CHEM, days=6)]
    assert coach.question() == "Chemistry mid-term 2 exam: 6 gün kaldı efendim. Bugün neyi bitirdiniz?"
    coach.exam_topics("", "atoms, bonds")
    assert "Sırada atoms var." in coach.question()
    coach.studied("atoms")
    assert coach.question() == ""
    him.exams[0]["days"] = 1
    assert "yeni konu açmayın" in coach.question()
    for days in (0, 15):
        him.exams[0]["days"] = days
        assert coach.question() == ""
    him.exams[0]["days"] = 6
    him.at("15:00", 6)
    manners.be_quiet(0, "exam")
    assert coach.question() == ""


def test_who_does_not_answer_is_not_asked_every_evening(him):
    him.exams = [dict(CHEM, days=12)]
    asked = []
    for day in range(5, 15):
        him.at("22:30", day)
        him.exams[0]["days"] = 17 - day
        if day == 12:
            coach.studied("atoms")
            him.at("22:30", day + 1)
            continue
        if coach.question():
            asked.append(day)
            coach.has_asked(him.now)
    assert asked == [5, 6, 9, 13, 14]                                          # he told something on the 12th: then as before
    him.exams[0]["days"] = 1
    assert coach.question()                                                    # the evening before is another thing


# ---------------------------------------------------------------- what he spends
def test_what_he_spends(him):
    assert spending.spending().startswith("Nothing is noted for this month") and spending.in_short(him.now) == ""
    assert spending.spent(12, "market").startswith("Noted: 12 EUR for market. So far today 12 EUR, this week 12 EUR, this month 12 EUR.")
    spending.spent("1,50", "kahve", "€")
    spending.spent(300, "berber", "TL", "yesterday")
    spending.spent(20, "sinema", "", "2027-01-02")                              # the week before, the same month
    assert "today 13.50 EUR, this week 13.50 EUR and 300 TRY, this month 33.50 EUR and 300 TRY" in spending.in_short(him.now)
    assert "13.50 EUR in 2 payments. The biggest: market 12 EUR; kahve 1.50 EUR" in spending.spending("today")
    assert ("Spent", "13.50 EUR") in window._day() and spending.today() == "13.50 EUR"
    assert "20 EUR for sinema" in spending.not_spent("sinema") and "no such payment" in spending.not_spent("araba")
    assert "300 TRY for berber" in spending.not_spent("300")
    for amount, day in (("x", "today"), (0, "today"), (-3, "today"), (1e9, "today"), (5, "2020-01-01"), (5, "someday")):
        assert re_failed(spending.spent(amount, "x", "", day))
    assert "in 2 payments" in spending.spending("2027-01") and "Nothing" in spending.spending("2026-12")


def re_failed(text):
    return text.startswith(("FAILED", "Error"))


@pytest.mark.parametrize("mail_text, want", [
    ("Hai effettuato un pagamento di 12,50 EUR presso CARREMAX il 05/01/2027", (12.5, "Carremax")),
    ("Pagamento con carta: € 1.234,00 presso IKEA. Grazie", (1234.0, "Ikea")),
    ("Payment of EUR 7.90 at BAR SPORT on 5 January", (7.9, "Bar Sport")),
    ("Addebito di 9,99 EUR", (9.99, "card payment")),
    ("PRELIEVO SMART DEL 05/01/2027 presso ATM n. 1 - ROMA", None), ("Accredito di 500,00 EUR ricevuto", None),
    ("Pagamento di 12,50 EUR, saldo disponibile 300,00 EUR", None), ("Il pagamento di 12,50 EUR e' stato rifiutato", None),
    ("Pagamento in scadenza: 45,00 EUR", None), ("Offerta: mutuo da 100,00 EUR", None), ("Pagamento di 12 giorni", None)])
def test_only_a_clear_payment_of_a_mail_counts(him, mail_text, want):
    got = spending.from_mail("UniCredit", mail_text, him.now)
    assert (got and (got["amount"], got["what"])) == want and len(spending._rows()) == bool(want)


def test_said_and_mailed_is_one_payment(him):
    spending.spent(12.5, "market")
    spending.from_mail("UniCredit", "pagamento di 12,50 EUR presso CARREMAX", him.now + 600)
    assert [(r["what"], r["amount"]) for r in spending._rows()] == [("market", 12.5)]
    spending.from_mail("UniCredit", "pagamento di 12,50 EUR presso CARREMAX", him.now + 900)
    spending.spent(12.5, "pide")
    assert [r["what"] for r in spending._rows()] == ["market", "pide"]


# ---------------------------------------------------------------- he sits down again
def _notices(*rows):
    storage.save("notices.json", [[at(c), x] for c, x in rows])


def test_what_happened_while_he_was_away(him):
    him.did(("10:00", "12:00", "video", "x"))
    him.says("gidiyorum ben", "12:05")
    _notices(("11:00", "New mail:\n- Old: seen"), ("13:00", "New mail:\n- Shop: Sale\n- Uni: Your room"), ("14:00", "💬 Alfa: hi"),
             ("14:30", "🏁 *ABC SHORT kapatıldı*\n+3.10 USDT"))
    storage.save(phone.CALLS, [{"t": at("13:30"), "by": "jarvis", "why": "his reminder: milk", "answered": False}])
    storage.save(welcome.EQUITY, [[at("11:50"), 100.0], [at("14:50"), 103.1]])
    him.at("15:00")
    said = welcome.while_away()
    assert said.startswith("Since 12:05 (2 h 55 min ago).") and "Shop: Sale; Uni: Your room" in said and "Old" not in said
    assert "ABC SHORT kapatıldı +3.10 USDT" in said and "1 posts" in said and "13:30, his reminder: milk" in said
    assert "stood at 100.00 dollars then and at 103.10 now" in said
    assert welcome.welcome() is None                                           # he is not at the laptop
    him.did(("15:00", "15:02", "web", "a web page"))
    got = welcome.welcome()
    assert got["text"] == ("Hoş geldiniz, sir. Siz yokken (2 sa 57 dk): 2 mail (Shop, Uni); aradım, açmadınız (13:30); "
                           "🏁 ABC SHORT kapatıldı +3.10 USDT.")
    _notices()
    assert welcome.welcome() == got                                            # it stays as it is
    him.did(("15:00", "15:14", "web", "a web page"))
    assert welcome.welcome() is None


def test_nothing_happened(him):
    him.did(("10:00", "12:00", "video", "x"))
    him.did(("15:00", "15:02", "video", "x"))
    assert welcome.welcome() is None and "Nothing happened" in welcome.while_away()
    him.did(("15:20", "15:22", "video", "x"))                                   # he had only got himself a coffee
    _notices(("15:10", "New mail:\n- A: b"))
    assert welcome.welcome() is None


@pytest.mark.parametrize("text, yes", [
    ("i'm back", True), ("ben geldim", True), ("what did i miss", True), ("günaydın", True), ("bi şey oldu mu", True),
    ("good morning jarvis", True), ("morning", True), ("wake me up every morning at 9", False),
    ("what's new in the market", False), ("ne var ne yok", True), ("what is the weather", False), ("call me in the morning please", False)])
def test_when_he_comes_back(text, yes):
    assert welcome._wanted(text) is yes


# ---------------------------------------------------------------- the edges
def test_at_two_in_the_night_it_is_still_today(him):
    him.at("22:00", 4)
    spending.spent(10, "pide")
    him.at("02:00")
    spending.spent(5, "çay")
    assert "today 15 EUR" in spending.in_short(him.now)
    him.at("10:00")
    assert "today nothing, this week 15 EUR" in spending.in_short(him.now)


def test_what_is_not_the_same_payment(him):
    spending.spent(12.5, "market")
    spending.from_mail("UniCredit", "pagamento di 12,90 EUR presso BAR SPORT", him.now)                 # another amount
    spending.spent(7, "taksi", "USD")
    spending.from_mail("UniCredit", "pagamento di 7,00 EUR presso BAR SPORT", him.now)                  # another currency
    spending.spent(5, "a", "", "2027-01-01")
    spending.from_mail("UniCredit", "pagamento di 5,00 EUR presso BAR SPORT", him.now)                  # four days later
    assert len(spending._rows()) == 6 and len({r["id"] for r in spending._rows()}) == 6
    spending.spent(3, "kahve")
    spending.spent(3, "kahve")                                                                          # two coffees, both told
    assert "kahve 6 EUR (2 times)" in spending.spending("today")


def test_the_coach_counts_by_days(him):
    him.exams = [dict(CHEM, days=5), {"title": "Calculus exam", "days": 9, "ts": at("14:30", 14), "timed": True}]
    coach.exam_topics("chemistry", "atoms, bonds, gases, acids, redox, kinetics, salts, buffers")
    coach.studied("atoms, bonds")
    assert coach.share(him.exams[0])[0] == [] and "Calculus" not in coach.in_short(him.now)
    him.at("10:00", 6)
    him.exams = [dict(CHEM, days=4)]
    assert [r["name"] for r in coach.share(him.exams[0])[0]] == ["gases", "acids"] and coach.question().endswith("Bugün neyi bitirdiniz?")
    assert "Done 2 of 8: atoms, bonds" in coach.in_short(him.now) and coach.studied("integrals", "calculus").startswith(coach.NONE[:40])
    him.exams = [dict(CHEM, days=25)]
    assert "Done 2 of 8" in coach.in_short(him.now)
    him.exams = [{"title": "Physics exam", "days": 40, "ts": 0}]
    assert coach.in_short(him.now) == ""


def test_an_exam_of_this_morning_is_over(him):
    him.exams = [dict(CHEM, days=0, ts=at("09:00")), {"title": "Calculus exam", "days": 9, "ts": at("14:30", 14), "timed": True}]
    him.at("10:30")
    assert coach._exams()[0]["title"] == CHEM["title"]
    him.at("11:10")
    assert coach._exams()[0]["title"] == "Calculus exam" == activity._exams()[0]["title"]
    assert "today at 09:00, that is over" in registry.rules()[-1] or "that is over" in "".join(registry.rules())


def test_he_is_greeted_in_english_and_not_told_his_own_questions(him):
    for text in ("what is the weather", "how are you today", "call me at nine"):
        him.says(text, "11:00")
    him.did(("10:00", "12:00", "video", "x"))
    _notices(("13:00", "New mail:\n- Shop: Sale"), ("13:10", "New mail:\n- Uni: a\n- Uni: b\n- Bank: c\n- Gym: d"), ("13:20",
            "Reminder, sir: a"),
             ("13:30", "Price alert"), ("13:40", "ABC closed"), ("14:00", "How was it, sir?"))
    storage.save(manners.STATE, {"sent": [[at("14:00") + 1, "how", "How was it, sir?"]]})
    him.did(("15:00", "15:02", "web", "a web page"))
    assert welcome.welcome()["text"] == ("Welcome back, sir. While you were away (3 h 02 min): 5 mails (Shop, Uni, Bank, …); Price alert; "
                                         "ABC closed; 1 more messages.")


def test_a_call_that_has_been_is_no_alarm(him):
    him.exams, him.now = [CHEM], at("20:10")
    storage.save(reminders.REM, [{"id": 1, "when": "2027-01-06T07:00", "text": "up", "call": True, "sent": True},
                                 {"id": 2, "when": "2027-01-06T07:00", "text": "up", "sent": False},
                                 {"id": 3, "place": "home", "text": "up", "call": True, "sent": False}])
    storage.save(where.STATE, {"on": True, "phone": {"alarm": [at("10:00", 6), him.now]}})                # rings when it is over
    assert foresight.look(him.send)


def test_i_am_studying_is_not_leave_me_alone(him):
    him.exams, him.now = [CHEM], at("20:10")
    manners.be_quiet(5)
    manners.leave_him_to_study(2)                                               # he had said more than that
    assert not foresight.look(him.send) and manners._load()["quiet"] == at("01:10", 6)
    manners.speak_again()
    manners.leave_him_to_study(2)
    assert not him.say() and "until Tue 05 Jan 22:10" in manners.NOW()
    assert foresight.look(him.send)


def test_four_threads_say_one_thing(him):
    import threading
    sending = lambda text: [threading.Event().wait(.03), him.got.append(text)] and True  # noqa: E731
    some = [threading.Thread(target=manners.say, args=(sending, "how", "How was it, sir? %d" % i, him.now)) for i in range(4)]
    for t in some:
        t.start()
    for t in some:
        t.join()
    assert len(him.got) == 1


def test_he_is_offered_a_call_while_he_studies(him):
    him.exams = [CHEM]
    him.did(("19:00", "20:20", "study", "x"))
    assert foresight.look(him.send)


def test_a_bank_mail_is_told_once_even_when_the_note_of_it_breaks(him, monkeypatch):
    monkeypatch.setattr(mail, "QUIET_UNTIL_HOUR", 0)
    monkeypatch.setattr(mail, "_list", lambda q, n: [{"id": "1", "from": "UniCredit <x@unicredit.it>", "subject": "Pagamento",
            "snippet": ""},
                                                     {"id": "2", "from": "Shop <a@b.c>", "subject": "Sale", "snippet": ""}])
    monkeypatch.setattr(spending, "from_mail", lambda *a: 1 / 0)
    monkeypatch.setattr(manners, "unwanted", lambda *a: 1 / 0)
    storage.save(mail.STATE, {"seen": [], "init": True, "warned": False})
    for _ in range(3):
        mail._poll(him.send)
    assert len(him.got) == 2 and "UniCredit" in him.got[0] and "Sale" in him.got[1]


def test_a_broken_part_of_the_day_hides_nothing_else(him, monkeypatch):
    storage.save(shopping.LIST, {}), storage.save(spending.BOOK, [])
    spending.spent(5, "x")
    monkeypatch.setitem(window._got, "outside", (0.0, None))                     # (left by another test)
    monkeypatch.setitem(window._got, "mail", (him.now, 3))
    monkeypatch.setattr(activity, "seen", lambda *a: 1 / 0)
    assert window._day() == [("Spent", "5 EUR"), ("Unread mails", "3")]


@pytest.mark.parametrize("said, reply, called, wrong", [
    ("yarın dişçiye gidiyorum", "Aklımda tutacağım, sir. Geçmiş olsun.", [], False), ("yarın dişçiye gidiyorum", "Not aldım, sir.", [],
            False),
    ("markete 12 euro verdim", "12 euroyu not ettim, sir.", [], True), ("markete 12 euro verdim", "12 euroyu not ettim, sir.", ["spent"],
            False),
    ("coffee was 2 euros", "Noted, 2 euros for coffee, sir.", [], True), ("how much", "You have noted 48 EUR this month, sir.",
            ["spending"], False),
    ("coffee was 2 euros", "Two euros is a fair price, sir.", [], False), ("btc 90k olunca söyle", "Alarmı 90.000 dolara kurdum.",
            ["set_price_alert"], False),
    ("bunu not al: kapı kodu 5", "Not aldım, sir.", [], True), ("bunu hatırla", "Aklımda tutacağım, sir.", ["list_tasks"], True),
    ("remember that i like tea", "I've made a note of it, sir.", [], True), ("bunu hatırla", "Not aldım, sir.", ["save_memory"], False),
    ("redox is done", "I've marked redox as done, sir.", ["exam_plan"], True), ("redox is done", "I've marked redox as done, sir.",
            ["studied"], False),
    ("görevlerime yaz: çamaşır", "Görevlerinize not aldım, sir.", ["list_tasks"], True)])
def test_what_needs_a_tool_and_what_he_just_keeps_in_mind(him, said, reply, called, wrong):
    assert ((brain._violation(said, reply, called) or [""])[0] == "claim") is wrong


@pytest.mark.parametrize("answer", [5, "no json", [1], {"new": 5}, {"new": [5, None]}, {"over": 3}, {"new": None, "over": None}, "", "null",
                                    {"new": [{"what": 5}]}, {"over": [{}, "x", None]}, RuntimeError("?"), AttributeError("x")])
def test_an_odd_answer_is_not_asked_for_all_day(him, reader, answer):
    reader.answer = answer
    him.says("yarın 3te dişçiye gidiyorum ya", "10:00")
    for _ in range(300):
        him.now += 60
        mind.read()
    assert 1 <= len(reader.asked) <= 4 and not mind._load()["things"]


@pytest.mark.parametrize("clock, slept, said, when, day", [
    ("01:30", False, "yarın 9 da beni uyandır", "2027-01-07T09:00", 6), ("01:30", False, "wake me up at nine tomorrow",
            "2027-01-06T09:00", 6),
    ("01:30", False, "çarşamba yarın değil perşembe 9da uyandır", "2027-01-07T09:00", 7), ("01:30", False, "öbür gün 9da",
            "2027-01-07T09:00", 7),
    ("01:30", False, "yarın gece 12 buçukta hatırlat", "2027-01-07T00:30", 7), ("04:30", True, "yarın 9 da beni uyandır",
            "2027-01-07T09:00", 7),
    ("09:30", False, "yarın 9 da beni uyandır", "2027-01-07T09:00", 7), ("01:30", False, "7 ocak 9 da uyandır", "2027-01-07T09:00", 7),
    ("01:30", False, "yarın 9.30 da uyandır", "2027-01-07T09:30", 6),
    ("01:30", False, "sabah 9 da uyandır", "2027-01-07T09:00", 6), ("01:30", False, "akşam 8 de ara beni", "2027-01-07T20:00", 6),
    ("01:30", False, "2 gün sonra akşam ara beni", "2027-01-07T20:00", 7),
    ("23:30", False, "yarın 9 da beni uyandır", "2027-01-07T09:00", 7)])
def test_tomorrow_after_midnight_is_the_morning_that_comes(him, monkeypatch, clock, slept, said, when, day):
    him.at(clock, 6)
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(him.now, config.TZ))
    monkeypatch.setattr(where, "sleep", lambda st=None, now=None: {
        "from": him.now - 7 * 3600, "to": him.now - (600 if slept else 50000), "asleep": 1, "up": []})
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", said)
    reminders.set_reminder(when, "uyan", True)
    row = storage.load(reminders.REM, [])[-1]
    assert row["when"][:13] == "2027-01-%02dT%s" % (day, when[11:13]), row
    storage.save(reminders.REM, [])
    assert ("has not slept" in life.NOW() or "until he has slept" in life.NOW()) is (clock[:2] == "01")


def test_tomorrow_after_midnight_in_what_he_says_in_passing(him, reader):
    him.says("yarın 3te dişçiye gidiyorum ya", "01:30", day=6)
    him.now += 200
    assert mind.read() and "when he says tomorrow he means Wednesday 2027-01-06" in reader.asked[0]
    him.says("yarın 3te dişçiye gidiyorum ya", "14:30", day=6)
    him.now += 200
    assert mind.read() and "he means" not in reader.asked[1]


# ---------------------------------------------------------------- every day
@pytest.fixture
def clockwork(him, monkeypatch):
    """.run(until) goes on minute by minute and gives back what came, with its time."""
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(him.now, config.TZ))
    ctx = types.SimpleNamespace(notify=lambda text: him.up and not got.append((activity._clock(him.now), text)))
    got = []

    def run(until):
        del got[:]
        while him.now < until:
            reminders._tick(ctx)
            him.now += 60
        return list(got)
    him.run = run
    yield him
    storage.save(reminders.REM, [])


@pytest.mark.parametrize("said, repeat, days", [
    ("her gün saat 9 da su içmeyi hatırlat", "", [6, 7, 8, 9, 10, 11]), ("remind me every morning to drink", "day", [6, 7, 8, 9, 10, 11]),
    ("hafta içi her gün 9 da hatırlat", "", [6, 7, 8, 11]), ("remind me on weekdays", "weekdays", [6, 7, 8, 11]),
    ("her çarşamba 9 da çöpü hatırlat", "", [6, 13]), ("yarın 9 da hatırlat", "", [6]), ("yarın 9 da hatırlat", "never", [6])])
def test_it_comes_again(clockwork, monkeypatch, said, repeat, days):
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", said)
    answer = reminders.set_reminder("2027-01-06T09:00", "su", repeat=repeat)
    assert ("and then every" in answer) is (len(days) > 1) is ("and then every" in reminders.list_reminders())
    came = [d for d in range(5, 14) if clockwork.run(at("23:59", d))]
    assert came == [d for d in days + ([12, 13] if days[-1] == 11 else []) if d < 14], came
    gone = [i for i in storage.load(reminders.REM, []) if i["sent"]]
    monkeypatch.setattr(phone, "seen_since", lambda t: False)
    monkeypatch.setattr(storage, "read_text", lambda name, default="": "")
    him.now = gone[0]["sent_at"]
    assert all(phone.next_ring({**i, "call": False}, i["sent_at"] + 1000) == ("over" if len(days) > 1 else "ring") for i in gone[:1])
    assert len(storage.load(reminders.REM, [])) <= 12


def test_every_day_until_he_has_enough(clockwork, monkeypatch):
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", "her gün 9 da hatırlat")
    assert "set for 2027-01-06 09:00" in reminders.set_reminder("2027-01-05T09:00", "su", True)         # it is three: from tomorrow on
    clockwork.up = False
    assert not clockwork.run(at("12:00", 8))                                                # a call is not written
    rows = storage.load(reminders.REM, [])
    assert [r["when"][:16] for r in rows] == ["2027-01-%02dT09:00" % d for d in (6, 7, 8, 9)] and all(r["call"] for r in rows)
    assert [r["sent"] for r in rows] == [True, True, True, False]
    number = int(reminders.list_reminders().split(":")[0])
    reminders.cancel_reminder(number)
    assert reminders.list_reminders() == "No pending reminders." and not clockwork.run(at("12:00", 12))


def test_the_server_was_down_for_three_days(clockwork, monkeypatch):
    monkeypatch.setattr(config, "TZ", zoneinfo.ZoneInfo("Europe/Rome"))
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", "her gün 9 da hatırlat")
    reminders.set_reminder("2027-01-06T09:00", "su")
    clockwork.now = at("11:00", 9)
    assert [t for t, _ in clockwork.run(at("08:00", 10))] == ["11:00"]                      # once, not three times
    assert [t for t, _ in clockwork.run(at("10:00", 10))] == ["09:00"]
    clockwork.now = datetime.datetime(2027, 3, 27, 12, tzinfo=config.TZ).timestamp()        # the night in which the clocks change
    clockwork.run(clockwork.now + 120)
    assert storage.load(reminders.REM, [])[-1]["when"] == "2027-03-28T09:00:00+02:00"


@pytest.mark.parametrize("first, second, left", [
    (("yarın 9 da uyandır", "uyan", True), ("yok 10 olsun", "uyandırma", True), [10]),
    (("yarın 9 da uyandır", "uyan", True), ("9 değil 10 da uyandır", "uyan", True), [10]),
    (("wake me at nine", "wake up", True), ("make it ten actually", "wake up", True), [10]),
    (("yarın 9 da uyandır", "uyan", True), ("10 da da uyandır", "uyan", True), [9, 10]),                   # a second one
    (("yarın 9 da uyandır", "uyan", True), ("bi de 10 da ara garanti olsun", "uyan", True), [9, 10]),
    (("yarın 9 da uyandır", "uyan", True), ("ring me at ten too, please", "wake up", True), [9, 10]),
    (("yarın 9 da uyandır", "uyan", True), ("saat 10 olsun", "uyan", True), [10]),
    (("yarın 9 da toplantımı hatırlat", "toplantı", False), ("toplantı 10 a alındı", "toplantı", False), [10]),
    (("9 da çöpü hatırlat", "çöpü çıkar", False), ("yok 10 da hatırlat çöpü", "çöpü çıkar", False), [10]),
    (("9 da çöpü hatırlat", "çöpü çıkar", False), ("10 da ilaç hatırlat olsun", "ilaç al", False), [9, 10]),
    (("9 da çöpü hatırlat", "çöpü çıkar", False), ("yok 10 da ara çöp için", "çöpü çıkar", True), [9, 10]),
            # asked about rather than lost
    (("yarın 9 da uyandır", "uyan", True), ("yarın 9 da uyandır", "uyan", True), [9])])
def test_he_changes_his_mind(him, monkeypatch, first, second, left):
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(him.now, config.TZ))
    for (said, text, call), hour in ((first, 9), (second, 9 if first == second else 10)):
        monkeypatch.setitem(brain.CURRENT.__dict__, "text", said)
        answer = reminders.set_reminder("2027-01-06T%02d:00" % hour, text, call)
        him.now += 60
    rows = [r for r in storage.load(reminders.REM, []) if not r["sent"]]
    assert [int(r["when"][11:13]) for r in rows] == left and ("was taken out" in answer) is (left == [10])
    assert ("not set twice" in answer) is (first == second)
    him.now += 3600
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", "yok 11 olsun")
    reminders.set_reminder("2027-01-06T11:00", second[1], second[2])                       # an hour later it may be meant otherwise
    assert len([r for r in storage.load(reminders.REM, []) if not r["sent"]]) == len(left) + 1
    storage.save(reminders.REM, [])


@pytest.mark.parametrize("said, amount, what, left", [
    ("yok 12 değil 10 euro", 10, "market", [10]), ("yanlış yazdım 10 euroydu", 10, "market", [10]), ("sorry it was 10", 10, "market", [10]),
    ("no not 12, 10", 10, "groceries", [10]), ("hayır kahveye de 3 euro verdim", 3, "kahve", [12, 3]), ("kahve 3 euro", 3, "kahve", [12,
            3]),
    ("markete 5 euro daha verdim", 5, "market", [12, 5])])
def test_he_corrects_a_sum(him, monkeypatch, said, amount, what, left):
    storage.save(spending.BOOK, [])
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", "markete 12 euro verdim")
    spending.spent(12, "market")
    him.now += 120
    monkeypatch.setitem(brain.CURRENT.__dict__, "text", said)
    answer = spending.spent(amount, what)
    assert [r["amount"] for r in storage.load(spending.BOOK, [])] == left and ("takes the place" in answer) is (len(left) == 1)
    storage.save(spending.BOOK, [])


@pytest.mark.parametrize("said, reply, wrong", [
    ("what's tomorrow", "Your alarm is set for nine, sir, and the chemistry exam is a day closer.", False),
    ("günaydın", "Good morning, sir. Your dentist appointment is set for three.", False),
    ("görevlerim ne", "One task is still open, sir: the laundry.", False), ("add a task: laundry", "The task is set, sir.", True),
    ("remind me at nine", "Your reminder is set, sir.", True), ("remind me at nine", "I'll remind you at nine, sir.", True),
    ("yarın 9 da uyandır", "Tamam, sir, yarın dokuzda arıyorum.", True), ("eve gelince hatırlat", "Eve gelince hatırlatırım, sir.", True),
    ("add a task: laundry", "Added, sir.", True), ("open spotify", "Opened, sir.", True), ("cancel it", "Cancelled, sir.", True),
    ("what's tomorrow", "I have added the exam to your dates, sir.", True), ("market nerede", "Hemen köşede, sir.", False),
    ("is it open", "It opened at eight, sir.", False),
    ("7 olsun", "Yedide arıyorum, sir.", True), ("beni yarın kaçta arayacaksın", "Dokuzda arayacağım, sir.", False),
    ("beni 9 da uyandırır mısın?", "Dokuzda uyandırırım, sir.", True), ("can you remind me at nine?", "Your reminder is set, sir.", True),
            ("yarın erken kalkmam lazım", "İsterseniz yedide ararım, sir.", False),
    ("yarın erken kalkmam lazım", "Yedide uyandırırım, sir.", True), ("i might oversleep", "I'll remind you if you ask me to, sir.",
            False), ("beni neden aradın", "Süt için arıyordum, sir.", False)])
def test_what_he_may_say_without_a_tool(him, said, reply, wrong):
    assert bool(brain._violation(said, reply, [])) is wrong, brain._violation(said, reply, [])


def test_what_he_finished_goes_to_the_right_exam(him):
    storage.save(coach.STATE, {})
    him.exams = [{"title": "Calculus exam", "days": 9, "ts": at("09:00", 14)}, {"title": "Chemistry final", "days": 24, "ts": at("09:00",
            29)}]
    said = coach.studied("redox")
    assert said.startswith("Which exam") and "Calculus exam (in 9 days); Chemistry final (in 24 days)" in said
    assert not storage.load(coach.STATE, {})
    assert coach.studied("redox", "chemistry").startswith("Noted for Chemistry final.")
    assert coach.studied("redox", again=True).startswith("Noted for Chemistry final.")            # it is known by now
    assert coach.exam_topics("", "integrals, limits").startswith("Which exam") and coach.studied("waves",
            "physics").startswith(coach.NONE[:40])
    him.exams = him.exams[:1]
    assert coach.studied("integrals").startswith("Noted for Calculus exam.")                      # there is only one
    him.exams = []
    assert coach.studied("integrals") == coach.LATER
    storage.save(coach.STATE, {})


def test_his_real_january(him):
    """Five dates, two of them in the same subject."""
    storage.save(coach.STATE, {})
    him.exams = [{"title": t, "days": d, "ts": at("08:30", 5) + d * 86400, "timed": True} for t, d in (
        ("Chemistry mid-term 2", 4), ("Mathematical Analysis 1 (test)", 13), ("Mathematical Analysis 1 (written)", 15),
        ("Chemistry final (written)", 21), ("Computer Science final", 23))]
    assert coach.exam_topics("chemistry", "acids and bases, buffers, redox").startswith("Noted for Chemistry mid-term 2. ")
    assert coach.exam_topics("Chemistry final", "everything").startswith("Noted for Chemistry final (written). ")
    assert coach._find("chemistry vize")["days"] == 4 and coach._find("chemistry midterm")["days"] == 4
    assert coach._find("final")["days"] == 21
    assert coach._find("written analysis")["days"] == 15 and coach._find("")["days"] == 4 and coach._find("physics final") is None
    assert coach.exam_topics("mathematical analysis", "limits, derivatives").startswith("Noted for Mathematical Analysis 1 (test). ")
    assert coach.studied("derivatives").startswith("Noted for Mathematical Analysis 1 (test). Mathematical Analysis 1 (test) is in 13 "
                                                   "days. Done 1")
    assert coach.studied("redox").startswith("Noted for Chemistry mid-term 2. ") and coach.studied("loops").startswith("Which exam")
    assert coach.studied("loops", "computer science").startswith("Noted for Computer Science final. ")
    assert coach.question().startswith("Chemistry mid-term 2: 4 gün kaldı efendim. Sırada") or "Bugün" not in coach.question()
    him.exams = him.exams[1:]
    assert coach.studied("limits").count("Done 2 of 2") == 1
    storage.save(coach.STATE, {})


def test_what_a_small_model_writes_for_a_time():
    now = reminders._now().replace(hour=10, minute=0, second=0, microsecond=0)
    for when, minutes in (("+5", 5), ("+ 5 minutes", 5), ("+1h", 60), ("+2 saat", 120), ("+99999999", 400 * 1440), ("10:30", 30), ("9:30",
            1410)):
        assert abs((reminders._time(when, now) - now).total_seconds() / 60 - minutes) in (0, 60 * (minutes > 999)), when
    for when in ("yarın 9", "", "25:00", "5"):
        with pytest.raises(ValueError):
            reminders._time(when, now)


def test_what_a_small_model_writes_for_a_day(him):
    storage.save(spending.BOOK, [])
    for day in ("today", "yesterday"):
        spending.spent(5 if day == "today" else 7, day, "", day)
    for p, sums in (("bugün", "5 EUR in"), ("dün", "7 EUR in"), ("yesterday", "7 EUR in"), ("year", "EUR in"), ("rubbish", "this month")):
        assert sums in spending.spending(p), p
    storage.save(spending.BOOK, [])
    assert activity.pc_activity("") == activity.pc_activity("today") and activity.pc_activity("dün") == activity.pc_activity("yesterday")
    assert activity.pc_activity("last week").startswith("Error")


@pytest.mark.parametrize("said, what", [
    ("sütü", "süt"), ("ekmeği", "ekmek"), ("yumurtaları", "6 yumurta"), ("balı", "bal"), ("balık", ""), ("suyu", "su"), ("the milk",
            "milk"),
    ("egg", "eggs"), ("şarabı", "şarap"), ("çaydanlık", ""), ("tomato", "tomatoes"), ("peynirleri", "peynir"), ("portakal suyu",
            "portakal suyu"),
    ("a bottle of olive oil", "olive oil"), ("oil", "olive oil"), ("2 litre süt", "süt"), ("susam", ""), ("etek", ""), ("whole milk",
            "whole milk")])
def test_what_he_has_bought_with_its_ending(said, what):
    there = [{"text": t} for t in ("süt", "ekmek", "6 yumurta", "bal", "su", "milk", "eggs", "whole milk", "şarap", "et", "çay",
            "tomatoes", "un",
                                   "peynir", "portakal suyu", "olive oil")]
    assert [i["text"] for i in shopping._on_it(there, said)] == [what] * bool(what)


def test_numbers_and_words_for_tasks_and_reminders(him):
    for name in (reminders.REM, reminders.TASKS):
        storage.save(name, [])
    for t in ("çamaşır", "call mum", "call the dentist"):
        reminders.add_task(t)
    assert reminders.complete_task(1) == "Task 1 done (çamaşır)." and reminders.complete_task("mum") == "Task 2 done (call mum)."
    assert reminders.complete_task(1).endswith("On his list now: 3: call the dentist.")                     # a wrong number is seen
    reminders.set_reminder("+30", "water the plants")
    assert "1: " in reminders.cancel_reminder(9) and "water the plants" in reminders.cancel_reminder("the plants")
    assert reminders.cancel_reminder("").endswith("No pending reminders.") and reminders.list_reminders() == "No pending reminders."
    for name in (reminders.REM, reminders.TASKS):
        storage.save(name, [])


@pytest.mark.parametrize("text, answers, told", [
    ("bana bugün bi şey sorma ya", ["Emredersiniz, sir.", "Peki, sir."], "Peki, sir."),
    ("leave me alone", ["Fine, sir."] * 2, "Very well, sir.")])
def test_he_is_left_alone_whatever_the_model_does(him, monkeypatch, text, answers, told):
    """2 Jan: it said "as you wish", called nothing, and would have gone on asking."""
    storage.save(manners.STATE, {})
    left = list(answers)
    monkeypatch.setattr(llm, "run", lambda contents, **k: llm.Result(left.pop(0), [], "m"))
    assert brain.ask(text, store=False) == told and not left
    assert manners._load()["quiet"] > him.now + 2 * 3600
    storage.save(manners.STATE, {})


@pytest.mark.parametrize("wrote, says", [
    ("Sinema iyi gelecektir, sir; umarım film güzeldir.", "Sinema iyi gelecek, sir. Umarım film güzeldir."),
    ("Ben programım, sir—biraz kahve içmiş bir program.", "Ben programım, sir, biraz kahve içmiş bir program."),
    ("Yarın hava açacaktır, sir; ısınacaktır.", "Yarın hava açacak, sir. Isınacak."),
    ("It is open, sir; it closes at nine.", "It is open, sir. It closes at nine."),
    ("Süt; ekmek; yumurta, sir.", "Süt; ekmek; yumurta, sir."), ("10:00 – 12:00 ders, sir.", "10:00 – 12:00 ders, sir.")])
def test_it_is_spoken_not_written(wrote, says):
    from jarvis import words
    assert words.natural(wrote) == says


def test_what_he_has_just_said_about_tomorrow(him, monkeypatch):
    """2 Jan: "we go to the cinema tomorrow evening", and ten minutes later there was nothing on tomorrow."""
    storage.save(mind.STATE, {})
    rows = [(him.now - 600 + i, t, "ok") for i, t in enumerate((
        "yarın akşam arkadaşlarla sinemaya gidiyoruz", "yarın 9 da beni uyandır", "yarın ne var", "redoksu bitirdim bugün",
                "i have a date on friday"))]
    monkeypatch.setattr(mind, "_said", lambda since: [r for r in rows if r[0] > since])
    said = mind.in_short(him.now)
    day = datetime.datetime.fromtimestamp(him.now, config.TZ) + datetime.timedelta(days=1)
    assert "so that is on %s and" % day.strftime("%A %d %B") in said and said.count("so that is") == 1
    assert "sinemaya" in said and "a date on friday" in said and not any(x in said for x in ("uyandır", "ne var", "redoks"))
    mind._change(lambda st: st.update(read=him.now))                    # read by then: it stands there in its own words
    assert mind.in_short(him.now) == ""
    storage.save(mind.STATE, {})


def test_one_exam_in_two_languages(him):
    storage.save(school.FILE, [])
    day = lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()  # noqa: E731
    school.add_date("Chemistry mid-term 2", day(7), "08:30")
    assert school.add_date("Kimya sınavı", day(7)).startswith("Saved: Chemistry mid-term 2")
    assert storage.load(school.FILE, []) == [{"title": "Chemistry mid-term 2", "date": day(7), "note": "08:30"}]
    assert "stands there too and stays" in school.add_date("Chemistry written exam", day(12), "14:00")
    assert "stands there" not in school.add_date("Dentist", day(7)) + school.add_date("Math exam", day(8))
    assert school.remove_date("kimya").startswith("More than one match") and school.remove_date("matematik") == "Removed: Math exam."
    assert school.remove_date("written") == "Removed: Chemistry written exam."
    assert school.remove_date("x") == "FAILED - I found no saved date matching that."
    storage.save(school.FILE, [])


@pytest.mark.parametrize("said, place", [
    ("eve", "home"), ("yurda", "home"), ("my home", "home"), ("at home", "home"), ("my place", "home"), ("Okula varınca", "school"),
    ("üniversiteye", "school"), ("the campus", "school"), ("Alper'e", "alper"), ("alpere", "alper"), ("gym", None), ("evren", None),
            ("event", None),
    ("", None), ("alperen kafe", None)])
def test_places_with_their_endings(him, said, place):
    old = where._load()["places"]
    where._change(lambda st: st.update(places=[{"name": n, "lat": 1.0, "lon": 1.0, "n": 1} for n in ("home", "school", "alper")]))
    assert where.known(said) == place
    where._change(lambda st: st.update(places=old))


def test_a_date_with_the_wrong_year(him):
    storage.save(school.FILE, [])
    assert school.add_date("Dentist", "2020-01-09").startswith("FAILED") and not storage.load(school.FILE, [])
    for t in ("Chemistry", "Chemistry written"):
        school.add_date(t, (datetime.date.today() + datetime.timedelta(days=9)).isoformat())
    assert school.remove_date("chemistry") == "Removed: Chemistry."                       # the one of exactly this name
    storage.save(school.FILE, [])


@pytest.mark.parametrize("said, want", [
    ("markete 5 euro para verdim.", (5, "market", "today")), ("kahveye 2,50 euro verdim", (2.5, "kahve", "today")),
    ("dün yemeğe 12 euro ödedim", (12, "yemek", "yesterday")), ("netflix'e 23.40€ verdim", (23.4, "netflix", "today")),
    ("5 euro markete verdim", (5, "market", "today")), ("markete yirmi beş euro verdim", (25, "market", "today")),
    ("berber 15 euro tuttu", (15, "berber", "today")), ("otobüs biletine 2 euro verdim", (2, "otobüs bileti", "today")),
    ("markete 1.200 tl verdim", (1200, "market", "today")), ("I paid 12.50 euros for lunch yesterday", (12.5, "lunch", "yesterday")),
    ("20 euro harcadım", (20, "", "today")), ("i spent $5 on coffee", (5, "coffee", "today")),
    ("i paid 3 times", None), ("ona 5 euro verdim", None), ("bitcoine 50 dolar verdim", None), ("babam 50 euro verdi", None),
    ("markete 5 euro verdim mi", None), ("markete 5 euro mu verdim?", None), ("bugün çok para harcadım", None), ("kahve 1.50", None)])
def test_a_payment_read_by_the_code(said, want):
    got = paid.read(said)
    assert (got and (got["n"], got["what"], got["day"])) == want


@pytest.mark.parametrize("said, want", [
    ("yok 4 euroydu", (4, True)), ("Yok, dört euroydu.", (4, True)), ("12 değil 10 euroydu", (10, True)), ("no, it was 4 euros", (4, True)),
    ("4 euro, not 5", (4, True)), ("pardon 21 di", (21, False)), ("yok 10 olsun", (10, False)), ("dört buçuk euroydu", (4.5, True)),
    ("5 euro", None), ("saat 10 olsun", None), ("yok", None), ("4 euro mu?", None)])
def test_a_correction_read_by_the_code(said, want):
    got = paid.mends(said)
    assert (got and (got["n"], got["sure"])) == want


@pytest.mark.parametrize("via", [None, "pc-voice", "call"])
def test_payments_need_no_model(him, monkeypatch, via):
    """2 Jan, by voice: "Noted, sir", "Corrected, sir", and then "you have noted nothing this month". On WhatsApp the same day it said
    "corrected, 4 euros in all", and the Today box still showed the 5."""
    storage.save(spending.BOOK, []), storage.save(brain.HIST, [])

    def nobody(contents, **k):
        raise AssertionError("the model was asked")
    monkeypatch.setattr(llm, "run", nobody)
    say, book = lambda t: brain.ask(t, via=via), lambda: [(r["what"], r["amount"]) for r in storage.load(spending.BOOK, [])]  # noqa: E731
    assert "market, 5 euro" in say("markete 5 euro para verdim.") and book() == [("market", 5)]
    assert say("Yok, dört euroydu.") == "Düzelttim, sir: market, 4 euro." and book() == [("market", 4)]
    assert say("Bu ay ne kadar harcadım?") == "Bu ay 4 euro, sir. Hepsi market." and spending.today() == "4 EUR"
    assert say("no it was 6 euros") == "Corrected, sir: market, 6 euros." and "Bugün 8 euro" in say("kahveye 2 euro verdim")
    assert say("yok 3") == "Düzelttim, sir: kahve, 3 euro." and book()[-1] == ("kahve", 3)
    assert say("how much did i spend today") == "9 euros today, sir. Most of it for market, 6 euros."
    assert say("son harcamayı sil").startswith("Sildim, sir: kahve") and book() == [("market", 6)]
    assert "söylemediniz" in say("geçen ay ne kadar harcadım") and "Öyle bir" in say("99 euroyu sil") and book() == [("market", 6)]
    storage.save(spending.BOOK, []), storage.save(brain.HIST, [])


def test_what_only_the_model_understands_is_noted_all_the_same(him, monkeypatch):
    storage.save(spending.BOOK, []), storage.save(brain.HIST, [])
    asked = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: asked.append(contents) or llm.Result("Not ettim, sir.", [], "m"))
    assert "30 euro" in brain.ask("arkadaşlarla yemek yedik, toplam 30 euro ödedim yani") and len(asked) == 2          # it only said so
    assert [r["amount"] for r in storage.load(spending.BOOK, [])] == [30]
    assert brain.ask("redoksu bitirdim sonunda") == "Anladım, sir."          # nothing noted, nothing claimed
    assert brain.ask("yok 10 olsun") == "Anladım, sir." and spending.today() == "30 EUR"                 # an alarm
    monkeypatch.setattr(llm, "run", lambda contents, **k: llm.Result("Düzelttim, sir.", [], "m"))
    assert brain.ask("yok 10 olsun") == brain.HONEST_FAIL_TR
    storage.save(spending.BOOK, []), storage.save(brain.HIST, [])


@pytest.mark.parametrize("said, cur", [
    ("", "EUR"), ("€", "EUR"), ("avroya", "EUR"), ("US dollars", "USD"), ("bucks", "USD"), ("dolara", "USD"), ("TL", "TRY"),
            ("Turkish lira", "TRY"),
    ("türk lirası", "TRY"), ("pounds", "GBP"), ("Swiss francs", "CHF"), ("sek", "SEK"), ("rupees", "")])
def test_what_money_it_was(said, cur):
    assert spending._currency(said) == cur


def test_sums_in_several_currencies(him):
    storage.save(spending.BOOK, [])
    assert spending.spent(5, "x", "rupees").startswith("FAILED") and not storage.load(spending.BOOK, [])
    for n, cur in ((5, ""), (100, "lira"), (20, "bucks")):
        spending.spent(n, "x", cur)
    assert spending._total(storage.load(spending.BOOK, [])) == "5 EUR, 100 TRY and 20 USD" and spending._total([]) == "nothing"
    storage.save(spending.BOOK, [])


def test_what_he_learned_goes_over_to_the_next_exam_of_the_course(him):
    """The written part comes two days after the one at the computer: he does not begin at nothing there."""
    storage.save(coach.STATE, {})
    pc, written, cs = ({"title": t, "days": d, "ts": at("08:30", 5) + d * 86400, "timed": True} for t, d in (
        ("Analysis 1 (PC)", 3), ("Analysis 1 (written)", 5), ("Computer Science", 9)))
    him.exams = [pc, written, cs]
    coach.exam_topics("analysis", "limits, derivatives, integrals")
    coach.studied("limits")
    assert "Done 1 of 3: limits" in coach._plan(written) and "topics of Analysis 1 (PC)" in coach._plan(written)
    assert coach.in_short(him.now).count("limits") == 1                                         # not twice in every talk
    assert "Done 1 of 2: limits" in coach.exam_topics("analysis written", "limits, series")      # a list of its own beside it
    coach.studied("limits", "analysis PC", again=True)
    assert "limits (again)" in coach._plan(written) and "limits (again)" in coach._plan(pc)
    storage.save(coach.STATE, {pc["title"]: storage.load(coach.STATE, {})[pc["title"]]})
    him.exams = [dict(written, days=1), cs]
    assert coach.in_short(him.now).count("derivatives") == 1
    assert "Done 1 of 3: derivatives" in coach.studied("derivatives")                           # no question which exam
    assert set(storage.load(coach.STATE, {})) == {pc["title"], written["title"]}
    him.exams = [cs]
    assert "do not know its topics" in coach.exam_plan() and "None of his" in coach.exam_plan("analysis")
    him.now += 70 * 86400
    coach.studied("loops")
    assert set(storage.load(coach.STATE, {})) == {cs["title"]}
    storage.save(coach.STATE, {})


@pytest.mark.parametrize("title, exam, subject", [
    ("Kimya sınavı", True, "chemistry"), ("Chemistry mid-term 2", True, "chemistry"), ("Matematik finali", True, "math"), ("Final exam",
            True, ""),
    ("kimya vizesi", True, "chemistry"), ("vize randevusu", False, ""), ("Champions League final", False, ""), ("Dentist", False, ""),
    ("example meeting", False, ""), ("material for the library", False, ""), ("Computer Science exam", True, "computer"),
    ("Chemistry", True, "chemistry"), ("Mathematical Analysis 1 - written", True, "math"), ("Kimya ödevi", False, "chemistry"),
    ("Computer repair", False, "computer"), ("Math tutor", False, "math"), ("PC", False, ""),
])
def test_what_is_an_exam(title, exam, subject):
    assert school._is_exam(title) is exam and school.subjects(title) == ({subject} if subject else set())


def test_kimya_is_chemistry(him):
    him.exams = [{"title": "Calculus exam", "days": 9, "ts": at("09:00", 14)}, {"title": "Chemistry mid-term 2", "days": 4,
            "ts": at("09:00", 9)}]
    assert coach._find("kimya")["days"] == 4 and coach._find("matematik sınavı")["days"] == 9 and coach._find("fizik") is None


def test_a_plan_that_is_over_is_not_held_against_him(monkeypatch):
    storage.save(activity.STATE, {"on": True, "hours": [["13:00", "16:00", "matematik"], ["17:00", "19:00", "kimya"]]})
    rows = [{"title": "Chemistry exam", "date": "2027-01-11"}, {"title": "Mathematical Analysis 1 (final)", "date": "2027-01-08"}]
    for day, clock, over in ((5, "14:00", False), (5, "17:30", False), (8, "17:30", True), (9, "14:00", True), (9, "17:30", False),
                             (12, "17:30", True)):
        storage.save(school.FILE, rows)
        monkeypatch.setattr(school, "_today", lambda day=day: datetime.date(2027, 1, day))
        assert activity._plan_is_over(activity._load(), at(clock, day)) is over, (day, clock)
    storage.save(school.FILE, [])
    assert not activity._plan_is_over(activity._load(), at("14:00", 12))                       # he has told no date at all
    storage.save(activity.STATE, {})


def test_the_evening_after_an_exam_is_his(him):
    him.exams = [{"title": "Calculus exam", "days": 9, "ts": at("09:00", 14)}]
    him.at("22:30")
    assert coach.question()
    him.exams = [{"title": "Chemistry mid-term 2", "days": 0, "ts": at("08:30"), "timed": True}] + him.exams
    assert coach.question() == ""
    him.exams[1]["days"] = 1
    assert coach.question().startswith("Yarın Calculus exam")


def test_he_is_not_left_asleep_before_an_exam(him, monkeypatch):
    monkeypatch.setattr(where, "_heard", lambda st: him.now - 600)
    exam = {"title": "Chemistry mid-term 2", "days": 0, "ts": at("08:30"), "timed": True}

    def night(*uses, home="home", moved=0):
        storage.save(where.STATE, {"on": True, "at": {"name": home, "since": 0, "to": 0}, "fix": {"t": 0, "lat": 1, "lon": 1, "acc": 9},
                                   "screen": [[at(a), at(b)] for a, b in uses], "phone": {"moved": [True, at(moved) if moved else 0]}})
    late = (("00:10", "02:50"),)
    for uses, clock, asleep in (
            (late, "07:10", False), (late, "07:16", True), (late, "08:05", True), (late, "08:12", False),              # only in that hour
            ((*late, ("07:00", "07:01")), "07:20", False), ((*late, ("07:00", "07:01")), "07:32", True),
                    # the alarm, and on he sleeps
            ((*late, ("06:40", "06:50")), "07:30", False), ((("00:10", "05:40"),), "07:16", True),
                    # he is up; a short night
            ((("00:10", "06:30"),), "07:20", False)):                                                                  # up all night
        night(*uses)
        him.exams, him.now = [exam], at(clock)
        assert bool(foresight.oversleeps(him.now)) is asleep, (uses, clock)
    for change in ({"home": "school"}, {"home": None}, {"moved": "07:10"}):
        night(*late, **change)
        assert not foresight.oversleeps(at("07:20"))
    night(*late)
    him.exams = [dict(exam, timed=False)]
    assert not foresight.oversleeps(at("07:20"))
    him.exams, him.now = [exam], at("07:20")
    for _ in range(3):
        foresight.look(him.send, him.now)
        him.now += 60
    rows = [r for r in storage.load(reminders.REM, []) if not r["sent"]]
    assert len(rows) == 1 and rows[0]["call"] and phone.WAKE.search(rows[0]["text"])
    monkeypatch.setattr(school, "upcoming", lambda exams: him.exams if exams else [])
    monkeypatch.setattr(school, "over", lambda e, now=None: False)
    assert "Chemistry mid-term 2 08:30" in phone.words(rows[0])


@pytest.mark.parametrize("exam, text, call, warned", [
    ("08:30", "uyan", True, True), ("09:30", "wake up", True, True), ("10:00", "uyan", True, False), ("03:00", "uyan", True, False),
    ("08:30", "çöpü çıkar", False, False), ("08:30", "call mum", True, False)])
def test_woken_too_late_for_an_exam(him, monkeypatch, exam, text, call, warned):
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(him.now, config.TZ))
    him.exams = [{"title": "Chemistry mid-term 2", "days": 1, "ts": at(exam, 6), "timed": True}]
    said = reminders.set_reminder("2027-01-06T09:00", text, call)
    assert ("too late for what he has that day: Chemistry mid-term 2 at %s" % exam in said) is warned and "set for" in said
    storage.save(reminders.REM, [])


def test_in_seven_days_does_not_wake_him(him, monkeypatch):
    item, up = {"title": "Chemistry mid-term 2", "date": "2027-01-12", "note": "08:30"}, [False]
    monkeypatch.setattr(manners, "is_up", lambda now: up[0])

    def due(n, clock):
        h, m = map(int, clock.split(":"))
        return school._due(item, n, datetime.datetime(2027, 1, 5, h, m, tzinfo=config.TZ))
    assert not due(7, "08:30") and not due(1, "12:29") and due(7, "12:30") and due(0, "06:30")       # (the exam itself)
    up[0] = True
    assert due(7, "08:30") and not due(7, "08:29")
    up[0] = None
    assert due(7, "08:30")


def test_one_finished_topic_is_not_the_whole_exam(him):
    storage.save(coach.STATE, {})
    him.exams = [{"title": "Chemistry mid-term 2", "days": 7, "ts": at("08:30", 12)}]
    coach.studied("redox"), coach.studied("buffers", again=True)
    for said in (coach.exam_plan(), coach.in_short(him.now)):
        assert "finished redox; to repeat buffers" in said and "What else it covers you do not know" in said
    coach.exam_topics("", "redox, buffers, kinetics")
    assert "Done 1 of 3: redox. Today's share is done. After that: kinetics, buffers (again)." in coach.exam_plan()
    assert "do not know" not in coach.exam_plan()
    coach.studied("buffers, kinetics")
    assert "Nothing new is left" in coach.exam_plan()
    storage.save(coach.STATE, {})


def test_public_holidays(him, monkeypatch):
    day = datetime.date
    assert holidays.holiday(day(2027, 1, 6)) == ""                                            # nobody knows in which country he is
    monkeypatch.setattr(config, "TZ", zoneinfo.ZoneInfo("Europe/Rome"))
    assert [holidays.holiday(day(*x)) for x in ((2027, 1, 6), (2027, 1, 7), (2027, 3, 28), (2027, 3, 29), (2026, 4, 5), (2028, 4, 17),
            (2027, 12, 26))] == [
        "Epiphany", "", "Easter", "Easter Monday", "Easter", "Easter Monday", "Santo Stefano"]
    storage.save(shopping.LIST, {"items": [{"text": "süt", "t": 1}, {"text": "ekmek", "t": 1}]})
    for clock, d, said in (("16:00", 5, True), ("14:00", 5, False), ("19:30", 5, False), ("16:00", 6, False)):
        assert bool(foresight.shops_closed(at(clock, d))) is said, (clock, d)
    him.at("16:00", 5)
    assert "close early: tomorrow (Epiphany)." in life.NOW()
    him.at("16:00", 2)
    assert "close early: Wed 06 Jan (Epiphany)." in life.NOW()
    him.at("16:00", 5)
    for _ in range(3):
        foresight.look(him.send, him.now)
        him.now += 7200
    assert him.got == ["Yarın resmi tatil efendim, marketler kapalı olabilir. Listenizde şunlar var: süt, ekmek."]
    storage.save(shopping.LIST, {})
    assert not foresight.shops_closed(at("16:00", 5))


def test_what_is_about_the_market():
    for text in ("param bitti", "ne kadar param var", "hisse senedi alsam mı", "hisselerim nasıl", "parası neyse"):
        assert brain.MARKET.search(text), text
    for text in ("yalnız hissediyorum", "kötü hissettim", "paralel devre nedir", "bu paragrafı özetle", "paranoyak oldum"):
        assert not brain.MARKET.search(text), text


def test_his_course_is_no_reason_for_the_strong_models():
    """He learns Mathematical Analysis, "analiz": the word alone asked the models that are kept for hard questions."""
    for text in ("analiz testi 18 ocak", "analiz sınavını sil", "mathematical analysis is hard", "when is my analysis exam",
                 "should i take an umbrella", "what should i wear"):
        assert not brain.needs_thinking(text), text
    for text in ("should i buy eth", "btc analiz et", "piyasa analizi yap", "analyse my week", "analysis of my trades"):
        assert brain.needs_thinking(text), text


def test_wake_up_is_a_greeting_only_sometimes():
    for text in ("wake up jarvis", "jarvis, wake up", "good morning", "i'm back"):
        assert welcome._wanted(text), text
    for text in ("i need to wake up at seven tomorrow", "when should i wake up", "wake up at 7 tomorrow", "every morning at nine"):
        assert not welcome._wanted(text), text


def test_what_he_missed_after_he_has_said_good_morning(him):
    him.says("iyi geceler", "01:10")
    storage.save("notices.json", [[at("08:00"), "New mail:\n- University: the exam room has changed"]])
    him.now = at("11:00")
    assert "Since 01:10" in welcome.while_away() and "University" in welcome.while_away()
    him.says("günaydın", "11:00")
    him.now += 60
    said = welcome.while_away()
    assert "Since 01:10" in said and "University" in said and "leave out what you have told him already" in said
    him.says("napıyon", "11:20")
    him.now = at("12:30")
    assert "Since 11:20" in welcome.while_away() and "University" not in welcome.while_away()
