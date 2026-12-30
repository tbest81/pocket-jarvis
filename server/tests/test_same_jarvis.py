"""29 Dec: "I want exactly the same brain, memory and abilities on WhatsApp and on the PC". What he does on one side must be
known on the other, and what works on one side must work on the other."""
import base64
import datetime
import json
import os
import sys
import time
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import api, brain, config, llm, notify, registry, storage  # noqa: E402
from jarvis.skills import copytrade, docs, pc, voice  # noqa: E402


@pytest.fixture
def mind(monkeypatch):
    """The real ask() with a model that only shows what it was given."""
    registry.load()
    for name in (brain.HIST, brain.ARCHIVE, notify.SENT, docs.INFO, docs.LAST):
        try:
            os.remove(config.data_path(name))
        except FileNotFoundError:
            pass
    brain._talk.update(at=None, rows=[])
    seen = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: seen.append(contents) or llm.Result("Fine, sir.", [], "m"))
    yield pytypes.SimpleNamespace(seen=seen, said=lambda: [(c.role, c.parts[0].text) for c in seen[-1]])
    docs.close()


def test_music_started_on_the_laptop_is_known_on_whatsapp(mind):
    brain.note("play some tarkan", "Playing Kuzu Kuzu by Tarkan.", "pc")
    brain.ask("which song did I just put on?")
    assert mind.said()[:2] == [("user", "play some tarkan"), ("model", "Playing Kuzu Kuzu by Tarkan.")]
    brain.note("  ", "x", "pc")
    brain.note("x", " ", "pc")
    assert len(storage.load(brain.HIST, [])) == 4


def test_the_window_sees_both_sides_with_their_time(mind):
    before = time.time()
    brain.ask("hello from the phone")
    brain.ask("trade durum")
    brain.ask("typed here", via="pc")
    brain.ask("memory?", via="pc")                                 # answered in code, without the model
    brain.ask("said here", via="pc-voice")
    brain.ask("a voice note", via="wa-voice")
    rows = brain.talk()
    assert [(r["u"], r["via"]) for r in rows] == [("hello from the phone", "wa"), ("trade durum", "wa"), ("typed here", "pc"),
                                                  ("memory?", "pc"), ("said here", "pc-voice"), ("a voice note", "wa-voice")]
    assert before - 1 <= rows[0]["t"] <= rows[-1]["t"] <= time.time() + 1 and rows[0]["a"] == "Fine, sir."


def test_the_window_gets_the_last_ten_and_short(mind):
    for i in range(14):
        brain.note("question %d %s" % (i, "x" * 300), "y" * 900, "wa")
    rows = brain.talk()
    assert len(rows) == 10 and rows[-1]["u"].startswith("question 13") and len(rows[0]["u"]) == 200 and len(rows[0]["a"]) == 401
    assert brain.talk() is rows                                    # asked every second: the file is not read again
    brain.note("one more", "yes", "wa")
    assert brain.talk()[-1]["u"] == "one more"


def test_an_old_or_broken_archive_does_not_matter(mind):
    assert brain.talk() == []
    now = datetime.datetime.now(config.TZ).isoformat()
    with open(config.data_path(brain.ARCHIVE), "w", encoding="utf-8") as f:
        f.write('cut in the middle"}\n' + json.dumps({"t": now, "u": "before 29 Dec", "a": "ok"}) + "\n[1]\n")
    assert [(r["u"], r["via"]) for r in brain.talk()] == [("before 29 Dec", "")]


def test_alerts_that_came_while_the_window_was_closed(mind):
    notify._note("🚨 *INJ* closed")
    for i in range(12):
        notify._note("alert %d" % i)
    rows = notify.last()
    assert len(rows) == 10 and rows[-1][1] == "alert 11" and abs(rows[-1][0] - time.time()) < 5
    notify._note("*bold* text")
    assert notify.last()[-1][1] == "bold text"


def test_the_status_carries_both(mind, monkeypatch):
    monkeypatch.setattr(registry, "STATUS", {})
    api._status["body"] = None
    brain.ask("hello")
    notify._note("an alert")
    d = json.loads(api._status_body())
    api._status["body"] = None
    assert d["talk"][-1]["u"] == "hello" and d["alerts"][-1][1] == "an alert"


def _file(name="notes.pdf", mime="application/pdf", caption="", **kw):
    return dict({"name": name, "mime": mime, "caption": caption, "data_b64": base64.b64encode(b"DATA").decode()}, **kw)


def test_a_file_given_on_the_laptop_works_like_on_whatsapp(mind):
    assert docs._route_doc(_file(caption="what is on page 2?", via="pc")) == {"reply": "Fine, sir."}
    last = mind.seen[-1][-1].parts
    assert last[0].inline_data.data == b"DATA" and brain.TYPED_NOTE in [p.text for p in last]
    assert [(r["u"], r["via"]) for r in brain.talk()] == [("(document: notes.pdf) what is on page 2?", "pc")]     # once
    brain.ask("and page 3?")                                       # asked on WhatsApp: the same file is still open
    assert mind.seen[-1][-1].parts[0].inline_data.data == b"DATA"


def test_what_the_code_answers_to_a_file_is_remembered_too(mind, monkeypatch):
    monkeypatch.setattr(copytrade, "_cmd_photo", lambda text, m: "👍 DOGE LONG")
    monkeypatch.setattr(pc, "save_to_pc", lambda name, data: "Done, sir.")
    assert docs._route_doc(_file("card.png", "image/png", "trade", via="pc")) == {"reply": "👍 DOGE LONG"}
    assert docs._route_doc(_file("a.zip", "application/zip", "send this to my pc"))["reply"] == "Done, sir."
    assert "I can read PDF" in docs._route_doc(_file("a.zip", "application/zip"))["reply"]
    assert [(r["u"], r["a"][:12], r["via"]) for r in brain.talk()] == [
        ("(document: card.png) trade", "👍 DOGE LONG", "pc"), ("(document: a.zip) send this to my pc", "Done, sir.", "wa"),
        ("(document: a.zip)", "I can read P", "wa")]


def test_the_voice_can_be_changed_on_the_laptop_too(mind):
    before = voice.voice()
    try:
        assert "finley" in brain.ask("/voice", via="pc")
        assert brain.ask("/voice ryan", via="pc") == "Voice set to edge:en-GB-RyanNeural, sir."
        assert voice.voice() == "edge:en-GB-RyanNeural"
        assert "Could not set that voice" in brain.ask("/voice ../x", via="pc")
        assert brain.ask("your voice sounds good") == "Fine, sir."
    finally:
        storage.write_text(voice.VOICE_FILE, before)


def test_he_knows_whose_voice_wakes_the_laptop(monkeypatch):
    """30 Dec: "you know my voice now, I think?" was answered with a guess."""
    storage.save(pc.HEARS, None)
    assert pc.NOW() == ""                                                  # never heard of a laptop: nothing to say
    pc.hears(None)                                                         # an older app does not tell it
    assert pc.NOW() == ""
    pc.hears("him")
    assert "only his own voice wakes you" in pc.NOW() and "not running now" not in pc.NOW()
    pc.hears("everybody")
    assert "anybody who says" in pc.NOW() and "learned" not in pc.NOW()
    pc.hears("everybody, his voice is not known here")
    assert "has not been learned there yet" in pc.NOW()
    storage.save(pc.HEARS, {"who": "him", "t": time.time() - 3600})
    assert "not running now" in pc.NOW() and pc.NOW() in registry.rules()
    storage.save(pc.HEARS, None)
