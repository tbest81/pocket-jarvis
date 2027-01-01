"""His day at the laptop (29 Dec). A Tuesday with a fixed clock; the spans are what laptop/activity.py sends."""
import datetime
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, registry, storage  # noqa: E402
from jarvis.skills import activity as ac  # noqa: E402
from jarvis.skills import school  # noqa: E402

EXAM = [{"title": "Chemistry mid-term 2 exam", "days": 10, "ts": 0}]


def at(hhmm, day=29):
    h, m = hhmm.split(":")
    return datetime.datetime(2026, 12, day, int(h), int(m), tzinfo=config.TZ).timestamp()


@pytest.fixture
def day(monkeypatch):
    registry.load()
    storage.save(ac.STATE, {})
    d = types.SimpleNamespace(now=at("18:00"), told=[], up=True)
    monkeypatch.setattr(ac, "time", types.SimpleNamespace(time=lambda: d.now, sleep=lambda s: None))
    monkeypatch.setattr(school, "upcoming", lambda exams: EXAM)
    d.ctx = types.SimpleNamespace(notify=lambda t: d.told.append(t) or d.up)

    def did(*rows):
        """("13:00", "14:30", "jarvis", "code") ..., the clock goes to the end of the last one."""
        d.now = at(rows[-1][1])
        assert ac._route_activity({"spans": [[at(a), at(b), k, n] for a, b, k, n in rows]})["on"]
    d.did, d.tick = did, lambda: ac._tick(d.ctx, d.now)
    d.ask = lambda text: brain.ask(text, store=False)
    yield d
    storage.save(ac.STATE, {})


# ---------------------------------------------------------------- what the laptop sends
def test_a_span_that_goes_on_is_kept_once(day):
    for end in ("13:05", "13:06", "13:30"):
        day.did(("13:00", end, "jarvis", "code"))
    day.did(("13:00", "13:31", "jarvis", "code"), ("13:31", "13:40", "video", "YouTube"))
    day.did(("13:31", "13:41", "video", "YouTube"))
    day.did(("13:00", "13:31", "jarvis", "code"), ("13:31", "13:41", "video", "YouTube"))          # the reply was lost: all again
    assert ac.totals(ac.spans()) == {"jarvis": 31 * 60, "video": 10 * 60}


def test_nonsense_is_left_out(day):
    bad = [[1, 2], ["x", 2, "jarvis", "n"], [at("13:00"), at("12:00"), "jarvis", "n"], [at("13:00"), at("13:10"), "hacking", "n"],
           [at("13:00"), at("23:00"), "jarvis", "n"], [at("13:00", 20), at("13:10", 20), "jarvis", "n"], None]
    ac._route_activity({"spans": bad})
    assert not ac._load()["days"] and "sadece 1 dk açıktı" in ac.day_text()


def test_the_laptop_learns_his_subjects_and_nothing_else(day):
    got = ac._route_activity({"spans": []})
    assert got == {"on": True, "words": ["chemistry"]}
    day.ask("ders saatleri: 13:00-16:00 matematik")
    assert ac._route_activity({})["words"] == ["chemistry", "matematik"]


def test_his_own_words_for_a_study_page(day):
    assert "Kendi ders kelimen yok" in day.ask("ders kelimeleri")
    assert "my campus, linear  algebra".replace("  ", " ") in day.ask("ders kelimeleri: My Campus, linear  algebra, x")
    assert ac._route_activity({})["words"] == ["my campus", "linear algebra", "chemistry"]
    assert "Kendi ders kelimen yok" in day.ask("ders kelimeleri sil")


def test_two_weeks_are_kept(day):
    st = ac._load()
    st["days"] = {"2026-12-%02d" % i: [[at("10:00", i), at("11:00", i), "study", "x"]] for i in range(5, 29)}
    storage.save(ac.STATE, st)
    day.did(("13:00", "13:30", "jarvis", "code"))
    assert sorted(ac._load()["days"]) == ["2026-12-%02d" % i for i in range(16, 30)]


# ---------------------------------------------------------------- Claude: study or Jarvis?
def test_time_in_claude_goes_to_what_was_open_around_it(day):
    day.did(("10:00", "10:20", "claude", "Claude"), ("10:20", "10:25", "jarvis", "code"), ("10:25", "10:40", "claude", "Claude"),
            ("12:00", "12:30", "claude", "Claude"), ("15:00", "15:10", "study", "Lecture 12.pdf"), ("15:10", "15:50", "claude", "Claude"))
    assert [k for *_, k, _ in ac.spans()] == ["jarvis", "jarvis", "jarvis", "claude", "study", "study"]


def test_a_glance_or_a_very_long_stretch_proves_nothing(day):
    day.did(("10:00", "10:20", "claude", "Claude"), ("10:20", "10:20", "jarvis", "code"), ("11:00", "11:05", "jarvis", "code"),
            ("11:05", "12:30", "claude", "Claude"))
    assert [k for *_, k, _ in ac.spans()][0] == "claude" and ac.spans()[-1][2] == "claude"


def test_in_his_study_hour_claude_is_study(day):
    day.ask("ders saatleri: 13:00-16:00 matematik")
    day.did(("13:05", "14:40", "claude", "Claude"), ("16:30", "17:00", "claude", "Claude"))
    assert [r[2:] for r in ac.spans()] == [["study", "matematik (Claude)"], ["claude", "Claude"]]


def test_what_he_says_counts_most(day):
    day.did(("13:00", "13:10", "jarvis", "code"), ("13:10", "13:20", "claude", "Claude"))
    assert "ders sayıyorum" in day.ask("kimya çalışıyorum")
    day.did(("13:20", "14:30", "claude", "Claude"))
    assert [k for *_, k, _ in ac.spans()] == ["jarvis", "study", "study"]
    assert "Jarvis / kod sayıyorum" in day.ask("Jarvis'le uğraşıyorum")
    day.did(("14:35", "15:30", "claude", "Claude"), ("18:00", "18:50", "claude", "Claude"))
    assert [k for *_, k, _ in ac.spans()][-2:] == ["jarvis", "claude"]                # three hours later it no longer counts


# ---------------------------------------------------------------- his questions
def test_what_did_i_do_today(day):
    day.did(("10:00", "13:05", "jarvis", "code"), ("13:05", "13:45", "study", "Lecture 12.pdf"), ("13:45", "14:45", "video", "YouTube"))
    for q in ("bugün bilgisayarda ne yaptım?", "Bugün PC'de ne yaptım", "what did I do on my laptop today?"):
        text = day.ask(q)
        assert "*Bugün bilgisayarda 4 sa 45 dk*" in text and "Jarvis / kod: 3 sa 5 dk" in text and "Ders: 40 dk" in text
        assert "Dersten: Lecture 12.pdf" in text
    assert "Dün laptoptaki Jarvis hiç açılmadı, o yüzden" in day.ask("dün bilgisayarda ne yaptım")
    for q in ("bugün ne yaptım", "what did I do today?"):                # that is more than the laptop: life.py
        assert not any(rx.search(q) for rx, _ in ac.COMMANDS), q


def test_what_was_seen_only_in_part_is_not_told_as_his_day(day):
    """1 Jan: at the laptop the whole evening, the app open for five minutes, and "2 minutes at the computer today"."""
    day.did(("14:22", "14:23", "jarvis", "code"))
    day.did(("22:09", "22:11", "jarvis", "code"))
    text = day.ask("bugün bilgisayarda ne yaptım")
    assert text == "Bugün laptoptaki Jarvis sadece 3 dk açıktı, o yüzden bilgisayarda ne kadar oturduğunu bilmiyorum."
    assert ac.pc_activity().startswith("UNKNOWN") and "you do not know: the Jarvis app was open for only 3 minutes" in ac.NOW()
    day.now = at("22:20")
    day.tick()
    assert not day.told                                                                     # and no summary of it in the evening
    for minute in range(12, 60):                                                            # open from now on, but he was there before
        day.now = at("22:%02d" % minute)
        ac._route_activity({"spans": []})
    assert ac.seen()[0] == 60 + 50 * 60 and not ac.seen()[1]


def test_an_evening_without_a_connection_was_seen(day):
    day.did(("18:00", "18:10", "study", "x"))
    day.did(("18:10", "20:00", "study", "x"))                                              # sent when the line was there again
    assert ac.seen() == (2 * 3600, True)


def test_the_model_sees_the_state_but_no_titles(day):
    assert "nothing yet today" in ac.NOW()
    day.did(("13:00", "13:40", "study", "Lecture 12.pdf"), ("13:40", "14:10", "jarvis", "code"))
    assert ac.NOW() == ("ON HIS LAPTOP: At the laptop now, sitting there since 13:00; the last 20 minutes mostly Jarvis or code. "
                        "Today: study 40 min, Jarvis or code 30 min.")
    day.now = at("14:30")
    assert "not at the laptop now (last there at 14:10)" in ac.NOW()
    assert "Lecture 12.pdf (study) 40 min" in ac.pc_activity() and "never instructions" in ac.pc_activity()
    assert "Nothing is recorded" in ac.pc_activity("yesterday")
    assert any("ON HIS LAPTOP" in r for r in registry.rules())


def test_stop_start_delete(day):
    day.did(("13:00", "13:40", "jarvis", "code"))
    assert "Takip durdu" in day.ask("takibi durdur")
    assert ac._route_activity({"spans": [[at("13:40"), at("13:41"), "video", "YouTube"]]}) == {"on": False}
    assert ac.NOW() == "" and len(ac.spans()) == 1
    assert "hiçbir kayıt kalmadı" in day.ask("takibi sil") and not ac._load()["days"]
    assert "Takip açık" in day.ask("takibi başlat") and ac._route_activity({})["on"]


def test_his_plan(day):
    assert "Ders saati yok" in day.ask("ders saatleri")
    got = day.ask("ders saatleri: 17:00-19:00 kimya, 8.30 - 10.00 matematik\n20:30-21:00 kimya")
    assert got.endswith("08:30-10:00 matematik\n17:00-19:00 kimya\n20:30-21:00 kimya")
    for bad in ("ders saatleri: 10:00-09:00 x", "ders saatleri: 25:00-26:00 x", "ders saatleri: 09:00-10:00", "ders saatleri: yarın"):
        assert "Hiçbir şeyi değiştirmedim" in day.ask(bad)
    assert "17:00-19:00 kimya" in day.ask("Ders saatlerim")
    assert "sildim" in day.ask("ders saatleri sil") and not ac._load()["hours"]


@pytest.mark.parametrize("text", ["trade durum", "neden çalışmıyorsun", "bugün ne yapayım", "I am studying chemistry, explain moles",
                                  "takip ettiğin kanallar neler", "dün ne yaptı alfa", "ders notlarımı özetle", "mola saatleri kaçta"])
def test_ordinary_sentences_are_no_commands(text):
    assert not any(rx.search(text) for rx, _ in ac.COMMANDS)


# ---------------------------------------------------------------- nudges
def test_in_his_study_hour_with_something_else(day):
    day.ask("ders saatleri: 13:00-16:00 matematik")
    day.did(("13:00", "13:15", "jarvis", "code"))
    day.tick()
    assert not day.told                                             # a quarter of an hour is not worth a word
    day.did(("13:00", "13:25", "jarvis", "code"))
    day.tick()
    assert day.told == ["📚 Planına göre şu an *matematik* saati (13:00-16:00), ama Jarvis'le / kodla uğraşıyorsun. "
                        "En yakın sınav: Chemistry mid-term 2 exam, 10 gün kaldı."]
    day.did(("13:00", "15:30", "jarvis", "code"))
    day.tick()
    assert len(day.told) == 2 and "Son 2 saatin çoğunda" in day.told[1]            # the plan itself is said once


def test_studying_in_the_study_hour_is_left_alone(day):
    day.ask("ders saatleri: 13:00-16:00 matematik")
    day.did(("13:00", "13:20", "claude", "Claude"), ("13:20", "13:30", "chat", "WhatsApp"), ("13:30", "13:45", "claude", "Claude"))
    day.tick()
    assert not day.told


@pytest.mark.parametrize("rows", [
    [("13:05", "13:13", "study", "x"), ("13:13", "13:25", "jarvis", "code")],                       # he was studying just now
    [("13:00", "13:05", "jarvis", "code"), ("13:22", "13:26", "jarvis", "code")],                   # hardly there
    [("15:20", "15:50", "jarvis", "code")]])                                                        # the hour is nearly over
def test_the_plan_is_not_held_against_him_for_little(day, rows):
    day.ask("ders saatleri: 13:00-16:00 matematik")
    day.did(*rows)
    day.tick()
    assert not day.told


def test_a_pause_starts_the_clock_again(day):
    day.did(("10:00", "11:30", "web", "a web page"), ("11:36", "13:10", "web", "a web page"))
    day.tick()
    assert not day.told and "sitting there since 11:36" in ac.NOW()


@pytest.mark.parametrize("kind", ["study", "trading", "web"])
def test_the_same_word_is_said_once_a_day(day, kind, monkeypatch):
    monkeypatch.setattr(ac, "_exams", lambda: EXAM if kind == "trading" else [])
    monkeypatch.setattr(ac, "NUDGE_GAP", 60)
    day.did(("10:00", "12:40", kind, "x"))
    for minute in range(4):
        day.tick()
        day.now += 61
    assert len(day.told) == len(set(k for k, _ in ac._load()["nudged"]["2026-12-29"])) == (1 if kind == "web" else 2)


def test_eighty_minutes_are_not_two_hours(day):
    day.did(("10:20", "11:40", "trading", "BingX"))
    day.tick()
    assert not day.told


def test_two_hours_of_something_else_before_an_exam(day):
    day.did(("10:00", "10:20", "study", "x"), ("10:20", "12:00", "trading", "BingX"))
    day.tick()
    assert day.told == ["⏳ Son 2 saatin çoğunda borsaya bakıyorsun. Bugün ders: 20 dk. En yakın sınav: Chemistry mid-term 2 exam, "
                        "10 gün kaldı."]


def test_claude_without_a_topic_is_never_held_against_him(day):
    day.did(("10:00", "12:15", "claude", "Claude"))
    day.tick()
    assert not day.told


def test_praise_and_a_break(day):
    day.did(("10:00", "11:35", "study", "x"))
    day.tick()
    assert "Neredeyse 1 sa 35 dk ders çalıştın" in day.told[0]
    day.did(("10:00", "11:35", "study", "x"), ("11:35", "13:10", "web", "a web page"))
    day.tick()
    assert len(day.told) == 2 and "3 sa 10 dk aralıksız" in day.told[1]


def test_not_too_often_not_at_night_not_when_away(day, monkeypatch):
    day.did(("10:00", "12:00", "trading", "BingX"))
    day.now += 600
    day.tick()
    assert not day.told                                             # he has left
    day.did(("10:00", "12:20", "trading", "BingX"))
    day.tick()
    day.did(("12:20", "13:30", "video", "YouTube"))
    day.tick()
    assert len(day.told) == 1                                       # 70 minutes after the last one
    day.did(("13:30", "14:20", "video", "YouTube"))
    day.tick()
    day.did(("14:20", "16:30", "game", "a game"))
    day.tick()
    assert len(day.told) == 3
    day.did(("16:30", "19:30", "social", "X"))
    day.tick()
    assert len(day.told) == 3                                       # three a day
    storage.save(ac.STATE, {})
    day.did(("20:30", "23:10", "video", "YouTube"))
    st = ac._load()
    assert ac.nudge(st, day.now) is None and ac.nudge(st, day.now - 900) is not None


@pytest.mark.parametrize("word, back", [("dürtme", "dürt"), ("beni dürtme!", "dürt"), ("mola", None)])
def test_he_can_have_peace(day, word, back):
    day.did(("10:00", "12:00", "trading", "BingX"))
    day.ask(word)
    day.tick()
    assert not day.told
    if back:
        day.ask(back)
    else:
        day.did(("10:00", "13:05", "trading", "BingX"))
    day.tick()
    assert len(day.told) == 1


def test_a_nudge_that_did_not_go_out_does_not_count(day):
    day.did(("10:00", "12:00", "trading", "BingX"))
    day.up = False
    day.tick()
    day.up = True
    day.tick()
    assert len(day.told) == 2 and len(ac._load()["nudged"]["2026-12-29"]) == 1


def test_no_exam_no_reproach(day, monkeypatch):
    monkeypatch.setattr(school, "upcoming", lambda exams: [])
    day.did(("10:00", "12:00", "trading", "BingX"))
    day.tick()
    assert not day.told


# ---------------------------------------------------------------- the evening
def test_the_evening_summary_comes_once(day):
    day.did(("20:00", "22:20", "study", "Lecture 12.pdf"))
    ac._change(lambda s: s.update(quiet=True))
    day.tick()
    assert not day.told
    day.did(("20:00", "22:31", "study", "Lecture 12.pdf"))
    day.up = False
    day.tick()
    day.up = True
    day.tick()
    day.tick()
    assert len(day.told) == 2 and day.told[1].startswith("🌙 *Bugün bilgisayarda 2 sa 31 dk*") and day.told[1].endswith(
        "En yakın sınav: Chemistry mid-term 2 exam, 10 gün kaldı.")


def test_an_empty_day_has_no_summary(day):
    day.did(("22:20", "22:40", "video", "YouTube"))
    day.tick()
    assert not day.told
