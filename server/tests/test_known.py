"""The plain questions about his own day are answered out of the drawers: nothing invented, nothing left out, and at once."""
import datetime
import json
import os
import random
import re
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, holidays, llm, registry, storage  # noqa: E402
from jarvis.skills import activity, known, mail, manners, mind, reminders, school, shopping, spending, where  # noqa: E402

NOW = datetime.datetime(2027, 1, 5, 15, 0, tzinfo=config.TZ)               # a Tuesday


def day(n, clock="00:00"):
    h, m = clock.split(":")
    return (NOW + datetime.timedelta(days=n)).replace(hour=int(h), minute=int(m), second=0)


@pytest.fixture
def his(monkeypatch):
    """His drawers, empty; .now is the clock, .google what the calendar says, ("…") asks Jarvis."""
    class His:
        now, google, free = NOW.timestamp(), "No events in that period.", ""

        def __call__(self, text, via=None):
            return brain.ask(text, via=via, store=False)

        def said(self, text, answer):
            at = datetime.datetime.fromtimestamp(self.now, config.TZ).isoformat()
            storage.append_line(brain.ARCHIVE, json.dumps({"t": at, "u": text, "a": answer, "via": "wa"}))

        def phone(self, **more):
            st = {"on": True, "fix": {"t": self.now, "lat": 45, "lon": 7, "acc": 10}, "phone": {"battery": [60, self.now]},
                  "at": {"name": "home", "since": day(0, "13:53").timestamp(), "to": self.now, "lat": 45, "lon": 7}, **more}
            where._change(lambda s: s.update(st))

    h = His()
    names = (reminders.REM, reminders.TASKS, where.STATE, mind.STATE, activity.STATE, school.FILE, shopping.LIST, spending.BOOK,
             known.STATE, brain.HIST)
    for name in names:
        storage.save(name, [] if name in (reminders.REM, reminders.TASKS, school.FILE, brain.HIST) else {})
    storage.write_text(brain.ARCHIVE, "")
    monkeypatch.setattr(time, "time", lambda: h.now)
    monkeypatch.setattr(school, "_today", lambda: datetime.datetime.fromtimestamp(h.now, config.TZ).date())
    monkeypatch.setattr(reminders, "_now", lambda: datetime.datetime.fromtimestamp(h.now, config.TZ))
    monkeypatch.setattr(mail, "calendar_events", lambda days=1: h.google)
    monkeypatch.setattr(holidays, "holiday", lambda day: h.free)
    monkeypatch.setattr(registry, "ahead", lambda text: [])
    monkeypatch.setattr(llm, "run", lambda contents, **k: llm.Result("THE MODEL", [], "m"))
    known._read.clear()
    registry.load()
    yield h
    for name in names:
        storage.save(name, [] if name in (reminders.REM, reminders.TASKS, school.FILE, brain.HIST) else {})
    storage.write_text(brain.ARCHIVE, "")


def remind(when, text, **more):
    with storage.lock(reminders.REM):
        items = storage.load(reminders.REM, [])
        items.append({"id": len(items) + 1, "sent": False, "made": time.time() - 7200, "text": text, **more,
                      **({"when": when.isoformat()} if when else {})})
        storage.save(reminders.REM, items)


def test_the_evening_of_the_second_of_january(his):
    """He set ten o'clock, cancelled it, spoke of the cinema or a concert, and heard: "you get up at ten, and in the afternoon ..."."""
    remind(day(1, "10:00"), "Uyanma vakti", call=True)
    assert his("hatırlatmalarım ne?", "pc-voice") == "Tek hatırlatmanız var, sir: yarın 10:00'da uyandırma."
    assert his("hatırlatmayı iptal et.", "pc-voice") == "İptal ettim, sir: yarın 10:00'da uyandırma."
    assert his("Hatırlatmalarım ne Jarvis?", "pc-voice") == "Bekleyen hatırlatmanız yok, sir."
    mind._change(lambda st: st.update(things=[{"what": "Yarın sinemaya ya da konsere gidiyor", "when": day(1, "12:00").timestamp(),
                                               "t": his.now, "ask": None, "question": None}]))
    said = his("Yarın ne var?", "pc-voice")
    assert said == "Yarın sinemaya ya da konsere gidiyorsunuz, sir." == his("Yok, yarın için ne yapmayı planlıyorum ben?", "pc-voice")
    assert his("aklında ne var benimle ilgili?", "pc-voice") == said
    assert his("bugün ne var") == "Bugün için kayıtlı bir şey yok, sir."


def test_a_day_in_order_and_in_both_languages(his):
    his.phone(phone={"alarm": [day(1, "07:58").timestamp(), his.now]})
    remind(day(1, "18:30"), "anneni ara.")
    remind(day(0, "20:00"), "vitamin", repeat="day")
    remind(day(1, "09:00"), "get up", call=True)
    remind(day(2, "09:00"), "the day after")
    remind(None, "laundry", place="home", leaving=False, set=0)
    school.add_date("Chemistry exam", day(1).date().isoformat(), "08:30")
    his.google = mail.UNTRUSTED + "\nTue 05 Jan 09:00 - over\nWed 06 Jan 11:00 - Lab @ Room 5\n2027-01-06 (all day) - Birthday of Ada\n" \
                                  "Thu 07 Jan 11:00 - another day"
    his.free = "Epiphany"
    assert his("yarın ne var") == (
        "Yarın 07:58'de telefonunuzun alarmı çalıyor, sir. 08:30'da Chemistry exam var. 09:00'da sizi uyandırıyorum. "
        "11:00'de takviminizde Lab @ Room 5 var. 18:30'da hatırlatmanız var: anneni ara. 20:00'de hatırlatmanız var: vitamin. "
        "Takviminizde Birthday of Ada var. Resmî tatil: Epiphany, çoğu yer kapalı.")
    assert his("what's tomorrow") == (
        "Tomorrow at 07:58 the alarm on your phone goes off, sir. At 08:30 there is Chemistry exam. At 09:00 I wake you. "
        "At 11:00 your calendar has Lab @ Room 5. At 18:30 there is a reminder: anneni ara. At 20:00 there is a reminder: vitamin. "
        "Your calendar has Birthday of Ada. It is a public holiday, Epiphany, and most shops are closed.")
    his.free = ""
    assert his("bugün ne var") == "Bugün 20:00'de hatırlatmanız var: vitamin, sir."
    assert his("perşembe ne var").startswith("7 Ocak Perşembe 09:00'da hatırlatmanız var: the day after, sir. 11:00'de takviminizde")
    assert his("what do i have on monday") == "On Monday 11 January at 20:00 there is a reminder: vitamin, sir."


def test_the_week_leaves_out_what_comes_every_day(his):
    assert his("Yeah. What do I have this week?", "call") == "There is nothing down for the next seven days, sir."
    remind(day(0, "20:00"), "vitamin", repeat="day")
    remind(day(3, "10:00"), "pay the rent")
    school.add_date("Chemistry exam", day(4).date().isoformat(), "08:30")
    school.add_date("Analysis exam", day(12).date().isoformat(), "08:30")
    assert his("bu hafta ne var") == (
        "8 Ocak Cuma 10:00'da hatırlatmanız var: pay the rent, sir. 9 Ocak Cumartesi 08:30'da Chemistry exam var.")


def test_his_calendar_when_it_does_not_answer(his):
    his.google = "Calendar lookup failed: HTTP 403"
    assert his("yarın ne var") == "Yarın için kayıtlı bir şey yok, sir."                                # he never had one
    his.google = "No events in that period."
    his.now += 120
    his("yarın ne var")
    his.google, his.now = mail.EXPIRED_MSG, his.now + 120
    assert his("yarın ne var") == "Yarın için kayıtlı bir şey yok, sir. Google takviminize şu an bakamadım."
    his.now += 31 * 86400
    assert "takvim" not in his("yarın ne var")


def test_after_midnight(his):
    """At half past midnight, still up, "tomorrow" is the day that has begun."""
    his.now = day(1, "00:30").timestamp()
    remind(day(1, "10:00"), "gym")
    assert his("yarın ne var") == "Yarın 10:00'da hatırlatmanız var: gym, sir." and "gym" in his("bugün ne var")
    remind(day(1, "19:00"), "call mum")
    remind(day(1, "03:00"), "turn off the oven")
    remind(day(2, "09:00"), "the bank")
    assert his("hatırlatmalarım") == ("4 hatırlatmanız var, sir: bu gece 03:00'te turn off the oven, bu sabah 10:00'da gym, bugün 19:00'da "
                                      "call mum ve 7 Ocak Perşembe 09:00'da the bank.")
    his.phone(slept={"from": day(0, "23:00").timestamp(), "to": day(1, "04:10").timestamp(), "asleep": 5 * 3600, "up": [], "said": True})
    his.now = day(1, "04:30").timestamp()
    if not where.still_up(his.now):
        assert "gym" not in his("yarın ne var")


def test_what_cancel_means(his):
    remind(day(1, "10:00"), "gym")
    remind(day(1, "12:00"), "call mum", call=True)
    assert his("hatırlatmayı iptal et") == "Hangisini, sir? Yarın 10:00'da gym, yarın 12:00'de arama: call mum."
    assert len(known._pending()) == 2
    assert his("iptal et") == "THE MODEL" == his("cancel it") and len(known._pending()) == 2         # what, is for it to find out
    assert his("aramayı iptal et").startswith("İptal ettim, sir: yarın 12:00'de arama") and len(known._pending()) == 1
    assert his("cancel the reminder") == "Cancelled, sir: gym tomorrow at 10:00." and his("cancel all reminders") == (
        "There is no reminder to cancel, sir.")
    for n in range(3):
        remind(day(1, "1%d:00" % n), "number %d" % n)
    assert his("hatırlatmaların hepsini iptal et") == "Hepsini iptal ettim, sir, 3 taneydi." and not known._pending()


def test_cancel_right_after_one_was_set(his):
    remind(day(1, "10:00"), "old")
    remind(day(1, "11:00"), "new", made=time.time())
    his.said("remind me of new at 11", "Done, sir.")
    his.now += 60
    assert his("yok iptal et") == "İptal ettim, sir: yarın 11:00'de new."
    remind(day(1, "11:00"), "new", made=time.time())
    his.said("remind me of new at 11", "Done, sir.")
    his.now += 60
    his.said("write a mail to Ada", "Here it is, sir. Shall I send it?")
    his.now += 5
    assert his("iptal et") == "THE MODEL" and len(known._pending()) == 2, "a mail was spoken of since"


def test_his_own_alarm_is_not_mine(his):
    his.phone(phone={"alarm": [day(1, "07:58").timestamp(), his.now]})
    assert his("alarmı iptal et") == ("Benim kurduğum bir şey yok, sir. Telefonunuzun kendi alarmı 07:58'de, onu siz kapatabilirsiniz.")
    assert his("alarmım kaçta") == "Telefonunuzun alarmı yarın 07:58'de, sir."
    remind(day(1, "08:10"), "wake up", call=True)
    assert his("when is my alarm") == "The one on your phone goes off tomorrow at 07:58 and I wake you tomorrow at 08:10, sir."


def test_night_place_and_day(his):
    for text in ("kaç saat uyudum", "how did i sleep"):
        assert re.search("bilmiyorum|do not know", his(text)), text
    assert his("neredeyim") == "THE MODEL" == his("bugün ne yaptım")                      # nothing known: the model says so in its own way
    his.phone(slept={"from": day(0, "00:20").timestamp(), "to": day(0, "09:50").timestamp(), "asleep": 9.4 * 3600, "up": []},
              visits=[{"name": "home", "since": day(-1, "16:00").timestamp(), "to": day(0, "13:05").timestamp()},
                      {"name": None, "since": day(0, "13:15").timestamp(), "to": day(0, "13:40").timestamp()}], steps={"2027-01-05": 1263})
    assert his("kaç saat uyudum").startswith("Aşağı yukarı 9 buçuk saat, sir. 00:20'de uyudunuz, 09:50'de kalktınız")
    assert his("where am i") == "You are at home, sir, since 13:53." and his("neredeyim") == "Evdesiniz, sir, 13:53'ten beri."
    spending.spent(4, "market")
    assert his("bugün ne yaptım?") == ("09:50'de kalktınız, 9 buçuk saat uyumuştunuz, sir. 13:05'te çıkıp 13:53'te eve döndünüz. "
                                       "1260 adım attınız. 4 euro harcadınız.")
    his.now += 4 * 3600
    assert his("neredeyim") == "THE MODEL", "the phone has been silent for hours"


def test_a_silent_phone_says_nothing_of_now(his):
    """It was last heard of at seven in the morning: whether he has left home since, nobody knows."""
    his.phone(at={"name": "home", "since": day(-1, "16:00").timestamp(), "to": day(0, "07:00").timestamp(), "lat": 45, "lon": 7},
              fix={"t": day(0, "07:00").timestamp(), "lat": 45, "lon": 7, "acc": 10}, phone={"battery": [60, day(0, "07:00").timestamp()]})
    spending.spent(4, "market")
    assert his("bugün ne yaptım") == "THE MODEL"
    his.phone(at={"name": "home", "since": day(-1, "16:00").timestamp(), "to": his.now, "lat": 45, "lon": 7})
    assert his("bugün ne yaptım") == "Evden çıkmadınız, sir. 4 euro harcadınız."


def test_what_he_said_when_nothing_is_fixed(his):
    his.said("yarın akşam arkadaşlarla sinemaya gidiyoruz ya", "Güzel, sir.")
    his.now += 60
    assert his("yarın ne var", "call") == "Yarın kayıtlı bir şey yok ama “yarın akşam arkadaşlarla sinemaya gidiyoruz” demiştiniz, sir."
    assert his("what's tomorrow").startswith("Tomorrow has nothing fixed, but you told me: “yarın akşam arkadaşlarla")


def test_lists_and_exams(his):
    assert his("görevlerim") == "Listenizde açık bir görev yok, sir." and his("ne almam lazım") == "Alışveriş listeniz boş, sir."
    assert his("sınavlarım") == "Kayıtlı bir sınavınız yok, sir."
    reminders.add_task("çamaşır")
    assert his("görevlerimi söyle") == "Tek göreviniz var, sir: çamaşır."
    reminders.add_task("call the bank")
    shopping.need_to_buy("süt, ekmek")
    school.add_date("Chemistry mid-term 2", day(4).date().isoformat(), "08:30")
    school.add_date("Analysis exam", day(1).date().isoformat())
    school.add_date("Dentist", day(1).date().isoformat())
    assert his("my tasks") == "2 of them, sir: çamaşır and call the bank." and his("ne almam lazım") == "Süt ve ekmek, sir."
    assert his("when is my new exam?") == "Analysis exam, tomorrow, sir."
    assert his("Can you tell me my all exams?", "call") == (
        "2 of them, sir. Analysis exam, tomorrow. Chemistry mid-term 2, on Saturday 9 January at 08:30.")
    assert his("sınavlarım ne zaman") == (
        "2 sınavınız var, sir. Analysis exam, yarın. Chemistry mid-term 2, 9 Ocak Cumartesi 08:30'da.")
    his.now += 2 * 86400
    assert his("en yakın sınavım ne zaman") == "Chemistry mid-term 2, 9 Ocak Cumartesi 08:30'da, sir. 2 gün var."


NOT_MINE = (
    "yarın ne yapayım|yarın hava nasıl|bugün hava nasıl|yarın ne var ne yok|bitcoin ne durumda|what's the weather tomorrow|"
    "what should i do tomorrow|trade iptal et|emri iptal et|maili iptal et|iptal|cancel|toplantıyı iptal et|bugün ne yapsam|"
    "neredesin|where are you|what is bitcoin|nerede yemek yiyeyim|bugün pc'de ne yaptım|dün ne yaptım|bugün ne yedim|"
    "yarın 10'da uyandır|saat kaç|napıyon|alarm kur|görev ekle: çamaşır|ekmek almam lazım|sınavım iyi geçti|"
    "kimya sınavına ne kadar kaldı|aklında kalsın|ne zaman uyuyacağım|hatırlatma kur|what time is it|bugün maç var mı|"
    "yarın sınavım var|what do i have to do|remind me tomorrow|remind me on friday|bana yarın hatırlat|hatırlat|"
    "remind me to call mum|cuma günü sinemaya gidiyoruz|what is today|what day is today|bugün günlerden ne|yarın|tomorrow|"
    "my exam went well|sınavım bitti|kaç saat uyumalıyım|bu hafta ne yapayım|friday|plan|list|jarvis|tell me|söyle|"
    "kaç saat uyudum ve neden yorgunum|what's on tomorrow and what's the weather").split("|")


def test_everything_else_is_left_to_the_others():
    taken = [(t, f.__name__) for t in NOT_MINE for rx, f in known.COMMANDS if rx.search(t)]
    assert taken == []


def test_thanks_behind_the_question_change_nothing(his):
    for text in ("Peki yarın ne var? Teşekkürler.", "hey jarvis what's tomorrow? thank you",
                 "Okay. What do I have tomorrow, sir? Thanks, Jarvis."):
        assert "kayıtlı" in his(text) or "nothing down" in his(text), text


def test_any_life_at_any_hour(his):
    """The answer holds exactly the things of that day: every one of them, every hour right, and no hour that is not there."""
    rnd = random.Random(5)
    for turn in range(int(os.environ.get("KNOWN_TURNS", 60))):
        for name in (reminders.REM, school.FILE):
            storage.save(name, [])
        mind._change(lambda st: st.update(things=[]))
        his.now = (NOW + datetime.timedelta(days=rnd.randrange(40), minutes=rnd.randrange(-7 * 60, 9 * 60))).timestamp()
        now, truth = datetime.datetime.fromtimestamp(his.now, config.TZ), []
        for n in range(rnd.randrange(6)):
            at, word = (now + datetime.timedelta(minutes=rnd.randrange(1, 4000))).replace(second=0, microsecond=0), "thing%d" % n
            kind = rnd.choice(("say", "call", "wake", "exam", "plan", "gone", "day"))
            if kind in ("say", "call", "gone", "day"):
                remind(at, word, **{"say": {}, "call": {"call": True}, "gone": {"sent": True}, "day": {"repeat": "day"}}[kind])
            elif kind == "wake":
                remind(at, "uyandır", call=True)
            elif kind == "exam":
                school.add_date(word + " exam", at.date().isoformat(), at.strftime("%H:%M"))
            else:
                plan = {"what": word + " ile geziyor", "when": at.timestamp(), "t": his.now}
                mind._change(lambda st, p=plan: st["things"].append(p))
            truth.append((at, kind, word))
        for text, n in (("yarın ne var", 1), ("what's on for today", 0)):
            there = (now + datetime.timedelta(days=n)).date()
            said = his(text)
            mine = [(a, k, w) for a, k, w in truth if k != "gone" and (a.date() == there or k == "day" and a.date() < there)]
            assert set(re.findall(r"\d\d:\d\d", said)) == {a.strftime("%H:%M") for a, k, w in mine if k != "plan"}, (said, truth)
            assert set(re.findall(r"thing\d", said.lower())) == {w for a, k, w in mine if k != "wake"}, (said, truth)
            assert said.count(", sir") == 1 and "THE MODEL" not in said, said
        waiting = [(a, k, w) for a, k, w in truth if k in ("say", "call", "wake", "day")]
        said = his("hatırlatmalarım ne")
        assert sorted(re.findall(r"\d\d:\d\d", said)) == sorted(a.strftime("%H:%M") for a, k, w in waiting), (said, truth)


# ---------------------------------------------------------------- a plan without an hour (mind.py)
def _plan_of(his, monkeypatch, said, when, ask):
    """He says it, and a small model reads it as it was told to: a day without a time is 12:00 there."""
    his.said(said, "Güzel, sir.")
    his.now += 300
    found = {"new": [{"what": "Yarın sinemaya ya da konsere gidiyor", "when": when.strftime("%Y-%m-%dT%H:%M"),
                      "ask": ask.strftime("%Y-%m-%dT%H:%M"), "question": "Sinema veya konser nasıldı efendim?"}], "over": []}
    monkeypatch.setattr(llm, "call", lambda *a, **k: types.SimpleNamespace(text=json.dumps(found)))
    monkeypatch.setattr(llm, "text_of", lambda r: r.text)
    assert mind.read()


def test_a_plan_without_an_hour_has_none(his, monkeypatch):
    """2 Jan: "tomorrow we go out, cinema or a concert" was kept as 12:00, and he heard of his plans "for the afternoon"."""
    _plan_of(his, monkeypatch, "yarın arkadaşlarla ya sinemaya ya konsere gidiyoruz", day(1, "12:00"), day(1, "14:00"))
    said = mind.in_short(his.now)
    assert "(Wed 06 Jan, he named no hour; said " in said and "12:00" not in said
    assert his("yarın ne var") == "Yarın sinemaya ya da konsere gidiyorsunuz, sir."
    asked = []
    monkeypatch.setattr(manners, "say", lambda send, kind, text, now=None: asked.append((kind, text)) or True)
    for clock, there in (("14:30", 0), ("20:30", 0), ("23:30", 0)):
        his.now = day(1, clock).timestamp()
        assert not mind.ask(asked.append) and not asked, "he may go there in the evening"
    assert "over" not in mind.in_short(day(1, "16:00").timestamp()) and "over" in mind.in_short(day(1, "19:00").timestamp())
    his.now = day(2, "12:00").timestamp()
    assert mind.ask(asked.append) and asked == [("how", "Sinema veya konser nasıldı efendim?")]


def test_a_plan_with_an_hour_keeps_it(his, monkeypatch):
    _plan_of(his, monkeypatch, "yarın akşam sekizde arkadaşlarla sinemaya ya konsere gidiyoruz", day(1, "20:00"), day(1, "23:00"))
    assert "(Wed 06 Jan 20:00; said " in mind.in_short(his.now)
    assert his("yarın ne var") == "Yarın 20:00'de sinemaya ya da konsere gidiyorsunuz, sir."


@pytest.mark.parametrize("said, clock, named", [
    ("yarın 15:00'te dişçi", "15:00", True), ("yarın üçte buluşuyoruz", "15:00", True), ("dentist at 3 pm", "15:00", True),
    ("saat 20.30'da maç var", "20:30", True), ("yarın 10 da", "10:00", True), ("yarın 9 gibi", "21:00", True), ("12'de", "12:00", True),
    ("meet her at 7", "19:00", True), ("yarın akşam sinema", "20:00", False), ("12 kişiyiz yarın", "12:00", False),
    ("bir ara", "13:00", False), ("20.45 maç", "20:30", False), ("yarın 7.5 euro", "07:00", False), ("ona söyledim", "12:00", False)])
def test_which_hour_he_named(said, clock, named):
    assert mind.named_hour(day(1, clock).timestamp(), said) is named


@pytest.mark.parametrize("note, said", [
    ("Ece ile sinemaya gidiyor", "Ece ile sinemaya gidiyorsunuz"), ("Galatasaray maçı izleyecek", "Galatasaray maçı izleyeceksiniz"),
    ("Çarşamba 15:00'te dişçi", "dişçi var"), ("Berber", "Berber var"), ("Pazar kahvaltısı", "Pazar kahvaltısı var"),
    ("Cuma günü kargo gelecek", "kargo gelecek"), ("annesi geliyor", "annesi geliyor"), ("annesiyle buluşuyor", "annesiyle buluşuyorsunuz"),
    ("maç başlıyor", "maç başlıyor"), ("spor salonuna başlıyor", "spor salonuna başlıyorsunuz"), ("arkadaşıyla kavga etti", None),
    ("dentist appointment with the doctor", None)])
def test_a_note_about_him_as_a_sentence_to_him(note, said):
    brain.CURRENT["text"] = "yarın ne var"
    assert known._plan(note) == said


@pytest.mark.parametrize("note, said", [
    ("going to the cinema with Ada", "you are going to the cinema with Ada"), ("has a date on Friday", "you have a date"),
    ("dentist on Thursday at 15:00", "you have: dentist"), ("Ece ile sinemaya gidiyor", None), ("he argued with his friend", None)])
def test_and_in_english(note, said):
    brain.CURRENT["text"] = "what's tomorrow"
    assert known._plan(note) == said


def test_nobody_sleeps_fourteen_hours(his):
    """He had put the phone away for the evening: it is said as it is known."""
    his.phone(screen=[[day(-1, "22:30").timestamp(), day(-1, "22:57").timestamp()],
                      [day(0, "12:50").timestamp(), day(0, "13:40").timestamp()]],
              at={"name": "home", "since": day(-1, "16:00").timestamp(), "to": his.now, "lat": 45, "lon": 7})
    assert where.doubtful(where.sleep(None, his.now))
    assert his("kaç saat uyudum") == "22:57 ile 12:50 arasında telefona dokunmadınız, sir. Ne kadarını uyuduğunuzu bilmiyorum."
    assert "how much of it he slept you do not know" in where.about_sleep(his.now) and "kalktınız" not in his("bugün ne yaptım")
    where._change(lambda st: st.update(slept={"from": day(-1, "22:57").timestamp(), "to": day(0, "12:50").timestamp(),
                                              "asleep": 13.9 * 3600, "up": [], "said": True}))
    assert his("kaç saat uyudum").startswith("14 saat, sir.")


# ---------------------------------------------------------------- "yok 10 olsun" (reminders.py)
@pytest.mark.parametrize("said, when, want", [
    ("yok 10 olsun", "2027-01-06T10:00", day(1, "10:00")), ("no, make it 10", "2027-01-05T22:00", day(1, "22:00")),
    ("yok 16:30'da olsun, 9'da değil", "2027-01-05T16:30", day(1, "16:30")),                # the model took today: it stays tomorrow
    ("yok bugün 16:30'da olsun", "2027-01-05T16:30", day(0, "16:30")), ("yok perşembe 10 olsun", "2027-01-07T10:00", day(2, "10:00")),
    ("yok 10 dakika sonra", "+10", day(0, "15:20"))])
def test_what_he_moves_stays_on_its_day(his, said, when, want):
    """"Wake me at nine tomorrow" - "no, make it ten": the tool refused it, because that is a day away and he had named no day."""
    brain.CURRENT["text"], brain.CURRENT["via"] = "yarın 9'da beni uyandır", None
    reminders.set_reminder("2027-01-06T09:00", "uyan", call=True)
    his.now += 30 if when != "+10" else 600
    brain.CURRENT["text"] = said
    assert "FAILED" not in str(reminders.set_reminder(when, "uyan", call=True))
    assert [at.replace(second=0, microsecond=0) for at, i in known._pending()] == [want]


def test_the_laptop_in_his_day(his):
    """What he did there, the most first, and "at least" when the app was not open all the time."""
    his.phone(slept={"from": day(0, "01:00").timestamp(), "to": day(0, "09:00").timestamp(), "asleep": 8 * 3600, "up": []})
    spans = [[day(0, a).timestamp(), day(0, b).timestamp(), kind, ""] for a, b, kind in (
        ("09:30", "11:30", "study"), ("11:30", "12:15", "video"), ("12:15", "12:18", "chat"))]
    activity._route_activity({"spans": spans})
    said = his("bugün ne yaptım")
    assert said.startswith("09:00'da kalktınız, 8 saat uyumuştunuz, sir. ") and "Laptopta " in said
    assert "3 saat geçti, çoğu ders ve video." in said and "mesajlaşma" not in said
    assert "3 hours at the laptop, mostly study and video." in his("what did i do today").lower()


def test_cancel_what_he_has_just_heard_of(his):
    remind(day(1, "10:00"), "gym")
    his.said("hatırlatmalarım ne", his("hatırlatmalarım ne"))
    his.now += 30
    assert his("iptal et") == "İptal ettim, sir: yarın 10:00'da gym."
    remind(day(1, "10:00"), "gym")
    remind(day(1, "11:00"), "bank")
    his.said("hatırlatmalarım ne", his("hatırlatmalarım ne"))
    his.now += 30
    assert his("iptal et") == "THE MODEL" and len(known._pending()) == 2, "one of two: which?"


def test_the_week_when_the_calendar_is_silent(his):
    his("yarın ne var")
    his.google, his.now = "Calendar lookup failed: timeout", his.now + 120
    assert his("bu hafta ne var") == ("Önümüzdeki yedi gün için kayıtlı bir şey yok, sir. Google takviminize şu an bakamadım.")
    remind(day(6, "10:00"), "bank")
    remind(day(7, "10:00"), "next week")
    assert his("what do i have this week") == (
        "On Monday 11 January at 10:00 there is a reminder: bank, sir. I could not look into your Google calendar just now.")


def test_a_slow_calendar_does_not_keep_him_waiting(his, monkeypatch):
    monkeypatch.setattr(known, "GOOGLE_WAIT", .05)
    gate = threading.Event()
    monkeypatch.setattr(mail, "calendar_events", lambda days=1: gate.wait(5) and "never")
    began = time.monotonic()
    assert his("yarın ne var") == "Yarın için kayıtlı bir şey yok, sir." and time.monotonic() - began < 2
    gate.set()


def test_a_damaged_drawer_leaves_it_to_the_model(his):
    storage.save(reminders.REM, [{"id": 1, "when": "broken", "text": "x", "sent": False}])
    assert his("hatırlatmalarım ne") == his("yarın ne var") == his("hatırlatmayı iptal et") == "THE MODEL"
