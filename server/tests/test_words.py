"""What he says when a small thing is done (1 Jan: "Certainly, sir. I have set a reminder to call you in two minutes with that message,
sir.")"""
import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, notify, registry, storage, words  # noqa: E402
from jarvis.skills import reminders, shopping, spending, where  # noqa: E402

NOW = datetime.datetime(2027, 1, 5, 20, 0, tzinfo=config.TZ)                    # a Tuesday


@pytest.fixture
def say(own_words, monkeypatch):
    registry.load()
    for name in (reminders.REM, reminders.TASKS, shopping.LIST, where.STATE):
        storage.save(name, [] if name in (reminders.REM, reminders.TASKS) else {})
    monkeypatch.setattr(reminders, "_now", lambda: NOW)
    monkeypatch.setattr(words.random, "choice", lambda some: some[0])
    words._last[0] = ""

    def said(text, tool, *a, **k):
        brain.CURRENT["text"] = text
        brain.CURRENT["via"] = None
        return tool(*a, **k)
    yield said
    brain.CURRENT["text"] = ""


@pytest.mark.parametrize("text, when, call, want", [
    ("call me in two minutes", "+2", True, "I'll ring you in two minutes, sir."), ("2 dk sonra beni ara", "+2", True, "2 dakika sonra "
            "arıyorum efendim."),
    ("remind me in an hour", "+60", False, "I'll remind you in an hour, sir."), ("1 saat sonra hatırlat", "+60", False, "1 saat sonra "
            "hatırlatırım efendim."),
    ("remind me at half past ten", "2027-01-05T22:30", False, "I'll remind you at 22:30, sir."),
    ("22.30da hatırlat", "2027-01-05T22:30", False, "Saat 22:30'da hatırlatırım efendim."),
    ("yarın 9 da beni uyandır", "2027-01-06T09:00", True, "Yarın 09:00'da uyandırırım efendim."),
    ("wake me up at nine tomorrow", "2027-01-06T09:00", True, "I'll wake you tomorrow at 9:00, sir."),
    ("call me at midnight", "2027-01-06T00:00", True, "I'll ring you tonight at 00:00, sir."),
    ("gece 2 de ara", "2027-01-06T02:00", True, "Bu gece 02:00'de arıyorum efendim."),
    ("remind me on friday at eight", "2027-01-08T08:00", False, "I'll remind you on Friday 8 January at 8:00, sir."),
    ("cuma 8de hatırlat", "2027-01-08T08:00", False, "8 Ocak Cuma 08:00'de hatırlatırım efendim.")])
def test_a_reminder(say, text, when, call, want):
    got = say(text, reminders.set_reminder, when, "uyandırma" if "uyan" in text else "wake up" if "wake" in text else "x", call)
    assert got == want and isinstance(got, llm.Answer) and len(storage.load(reminders.REM, [])) == 1


@pytest.mark.parametrize("text", [
    "remind me at nine and tell me the weather", "9 da hatırlat, bir de hava nasıl?", "yarın her saat başı hatırlat", "remind me at "
            "nine, ten",
    "what about a reminder?", "x " * 20])
def test_when_he_wants_more_the_model_goes_on(say, text):
    got = say(text, reminders.set_reminder, "+60", "x")
    assert got.startswith("Reminder 1 set for") and not isinstance(got, llm.Answer)


def test_what_did_not_work_is_never_said_to_be_done(say):
    for when in ("2027-01-05T10:00", "x"):
        assert not isinstance(say("remind me at ten", reminders.set_reminder, when, "x"), llm.Answer)
    assert say("remind me when i get home", reminders.remind_at, "home", "x").startswith("Error")
    assert say("ekmeği aldım", shopping.bought, "ekmek").startswith("Nothing like that")


def test_shopping(say):
    storage.save(where.STATE, {"on": True, "fix": {"lat": 1, "lon": 1, "acc": 10, "t": 0}})
    assert say("sütüm bitmiş", shopping.need_to_buy, "Süt") == "Markete girince hatırlatırım efendim: süt."
    assert say("we are out of bread", shopping.need_to_buy, "bread") == "Bread. I'll remind you at the shop, sir."
    assert say("aldım sütü", shopping.bought, "süt") == "Güzel. Geriye bread kaldı efendim."
    assert say("got the bread", shopping.bought, "bread") == "Then that's everything, sir."


def test_tasks_and_spending(say):
    assert say("add a task: buy batteries", reminders.add_task, "buy batteries") == "It's on your task list, sir: buy batteries."
    assert say("görevlere ekle: çamaşır", reminders.add_task, "çamaşır") == "Yazdım efendim: çamaşır."
    assert say("markete 12 euro verdim", spending.spent, 12, "market") == "Not ettim efendim: market, 12 euro."
    assert say("coffee was 1.50", spending.spent, 1.5, "coffee") == "Got it. That makes 13.50 euros today, sir."


def test_every_answer_passes_the_check_for_honesty(say, monkeypatch):
    """What the code says must not be taken for a lie by brain._violation, in neither language and no variant."""
    storage.save(where.STATE, {"on": True, "fix": {"lat": 1, "lon": 1, "acc": 10, "t": 0}, "places": [{"name": "home", "lat": 1,
            "lon": 1}]})
    for pick in (0, -1):
        monkeypatch.setattr(words.random, "choice", lambda some: some[pick])
        for text in ("remind me of it", "bana hatırlat"):
            for tool, args in ((reminders.set_reminder, ("+5", "x")), (reminders.set_reminder, ("+5", "x", True)), (reminders.add_task,
                    ("x",)),
                               (reminders.set_reminder, ("+5", "wake up", True)), (shopping.need_to_buy, ("milk, bread",)),
                               (shopping.bought, ("milk",)), (shopping.bought, ("all",)), (spending.spent, (5, "x")), (spending.spent, (5,
                                       "y"))):
                storage.save(reminders.TASKS, []), storage.save(reminders.REM, [])
                got = say(text, tool, *args)
                assert isinstance(got, llm.Answer), (tool, got)
                assert brain._violation(text, got, [tool.__name__]) is None and brain._plain(got, text) == got, got


def test_the_endings_of_the_hours():
    for clock, want in (("09:00", "09:00'da"), ("10:30", "10:30'da"), ("07:05", "07:05'te"), ("20:00", "20:00'de"), ("00:00", "00:00'da"),
                        ("18:45", "18:45'te"), ("08:20", "08:20'de"), ("21:40", "21:40'ta"), ("13:10", "13:10'da"), ("06:00", "06:00'da")):
        assert words.de(clock) == want


@pytest.mark.parametrize("said, want", [
    ("Certainly, sir. It is raining.", "It is raining, sir."), ("Of course. Your exam is on Friday, sir.", "Your exam is on Friday, sir."),
    ("Very well, sir. It is at nine. You have time.", "It is at nine, sir. You have time."),
    ("Elbette efendim. Sınavınız cuma günü.", "Sınavınız cuma günü efendim."),
    ("It is raining, sir. Let me know if you need anything else.", "It is raining, sir."),
    ("Yağmur yağıyor efendim. Başka bir isteğiniz var mı?", "Yağmur yağıyor efendim."),
    ("Of course, sir.", "Of course, sir."), ("Certainly, sir. Done.", "Certainly, sir. Done."),
    ("Is there anything else?", "Is there anything else?"), ("Surely it will rain, sir.", "Surely it will rain, sir."),
    ("Would you like tea, sir? It is late.", "Would you like tea, sir? It is late."), ("", "")])
def test_without_the_ticks_of_a_machine(said, want):
    assert words.natural(said) == want


def test_a_task_that_stands_there_already(say):
    say("görev ekle: çamaşır", reminders.add_task, "Çamaşır yıka")
    again = say("görev ekle: çamaşır", reminders.add_task, "çamaşır yıka ")
    assert not isinstance(again, llm.Answer) and "already" in again and len(reminders.open_tasks()) == 1
    reminders.complete_task(1)
    assert isinstance(say("görev ekle: çamaşır", reminders.add_task, "çamaşır yıka"), llm.Answer)


def test_one_way_to_address_him(monkeypatch):
    """He is "sir" in Turkish too, like in the films; whoever likes it otherwise sets one line."""
    pairs = [("Tamam efendim, siz istemeden aramam.", "Tamam, sir, siz istemeden aramam."), ("Ne demek efendim.", "Ne demek, sir."),
             ("Efendim, bu saatte aramamı istemiştiniz: x.", "Sir, bu saatte aramamı istemiştiniz: x."),
             ("Hepsini aldınız mı efendim: süt?", "Hepsini aldınız mı, sir: süt?"), ("Yarın görüşürüz.", "Yarın görüşürüz.")]
    for other, usual in pairs:
        assert words.title(other) == usual == words.title(usual)
    assert words.title("It is raining, sir.") == "It is raining, sir."
    monkeypatch.setattr(config, "TITLE_TR", "efendim")
    for other, usual in pairs:
        assert words.title(usual) == other == words.title(other)
    assert words.title("It is raining, sir.") == "It is raining, sir."


def test_a_letter_keeps_its_words(monkeypatch):
    monkeypatch.setattr(brain, "_ask", lambda *a: "Taslak: Sayın hocam, size iyi günler dilerim efendim.")
    assert brain.ask("hocaya bir mail draft yaz", store=False).endswith("dilerim efendim.")
    assert brain.ask("günaydın de bana", store=False).endswith("dilerim, sir.")


def test_a_message_goes_out_whatever_happens_to_its_words(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "_post", lambda text: sent.append(text) or True)
    monkeypatch.setattr(notify, "to_pc", lambda text: None)
    assert notify.whatsapp("Tamam efendim, kapattım.") and notify.whatsapp("💬 Alfa: teşekkürler efendim") and notify.whatsapp("")
    monkeypatch.setattr(words, "title", lambda text: 1 / 0)
    assert notify.whatsapp("🚨 stop, efendim") is True
    assert sent == ["Tamam, sir, kapattım.", "💬 Alfa: teşekkürler efendim", "", "🚨 stop, efendim"]
