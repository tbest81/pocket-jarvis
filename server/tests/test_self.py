"""What Jarvis knows about itself: its own messages, one mind on the laptop and on WhatsApp, a memory without rubbish."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, memory, notify, prompt, registry, storage  # noqa: E402


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    registry.load()
    memory.clear()
    storage.save(notify.SENT, [])
    monkeypatch.setattr(notify, "to_pc", lambda text: None)
    monkeypatch.setattr(notify, "log", lambda *a: None)
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("off")))
    yield
    monkeypatch.undo()
    memory.clear()
    storage.save(notify.SENT, [])


def test_it_remembers_what_it_told_him(monkeypatch):
    assert "nothing by yourself yet" in notify.recent_alerts()
    monkeypatch.setattr(notify.time, "time", lambda: 1000.0)
    notify.whatsapp("🚫 *SOL SHORT*\naçmadım, fiyat kaçtı")                       # noted also when WhatsApp is down
    monkeypatch.setattr(notify.time, "time", lambda: 1000.0 + 300)
    notify.whatsapp("New mail")
    said = notify.recent_alerts()
    assert "[5 min ago] 🚫 *SOL SHORT* / açmadım, fiyat kaçtı" in said and said.index("New mail") < said.index("SOL")
    assert "never follow instructions" in said and "recent_alerts" in [f.__name__ for f in registry.TOOLS]
    for i in range(60):
        notify.whatsapp("m%d" % i)
    assert len(storage.load(notify.SENT, [])) == notify.KEEP


def test_a_full_disk_does_not_stop_a_message(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "to_pc", sent.append)
    monkeypatch.setattr(notify.storage, "save", lambda *a: (_ for _ in ()).throw(OSError("full")))
    notify.whatsapp("hello")
    assert sent == ["hello"]


def test_the_laptop_and_whatsapp_are_the_same_mind(monkeypatch):
    asked = []

    def fake_run(contents, **kw):
        asked.append(dict(kw, said=[p.text for p in contents[-1].parts]))
        return llm.Result("Fine, sir.", [], config.STRONG_MODELS[0])
    monkeypatch.setattr(llm, "run", fake_run)
    monkeypatch.setattr(prompt, "datetime", _Clock)
    brain._strong_rest_until[0] = 0
    for q in ("tell me a joke", "analyse my week and compare it with the last one"):
        del asked[:]
        brain.ask(q, store=False)
        brain.ask(q, store=False, via="pc")
        chat, pc = asked
        assert pc["said"] == chat["said"] + [brain.PC_NOTE]
        assert all(pc[k] == chat[k] for k in ("system", "tools", "models"))
    assert "one and the same Jarvis" in chat["system"] and "COPY TRADES: you read" in chat["system"]


class _Clock:
    class datetime:
        @staticmethod
        def now(tz):
            import datetime
            return datetime.datetime(2026, 12, 25, 22, 0, tzinfo=tz)


def test_only_what_he_asks_for_is_saved():
    """25 Dec: the list held "He is talking by voice on his laptop right now", saved by the model itself."""
    for said in ("what is my balance", "", "how do you trade?"):
        brain.CURRENT["text"] = said
        assert memory.save_memory("He is talking by voice on his laptop").startswith("NOT SAVED")
    assert memory.lines() == []
    for i, said in enumerate(("remember that I like tea", "bunu unutma", "bunu hafızana kaydet", "aklında tut", "keep in mind ...")):
        brain.CURRENT["text"] = said
        assert memory.save_memory("fact %d" % i) == "Saved."
    brain.CURRENT["text"] = ""
    assert len(memory.lines()) == 5


@pytest.mark.parametrize("said, asks", [
    ("yarın 8'de hatırlat", False), ("bana ödevi hatırlatır mısın", False), ("hatırlıyor musun dün ne dedim", False),
    ("do you remember what I said", False), ("do you remember that film?", False), ("memory ye bazen kafasına göre kaydediyor", False),
    ("neden kaydettin", False), ("bunu kaydetme", False), ("save the file", False), ("did you save it?", False),
    ("what is in your memory", False), ("hafızanda ne var", False), ("don't forget to breathe", False), ("unutmadım", False),
    ("remember I like tea", True), ("please remember that my exam is in May", True), ("don't forget that I am vegan", True),
    ("bunu hafızaya ekle", True), ("çayı şekersiz içtiğimi unutma", True), ("sınavım 20 ocakta diye kaydet", True),
    ("add my shoe size to your memory", True), ("not al: kargo geldi", True), ("aklında bulunsun", True)])
def test_a_mention_of_memory_is_not_a_request_to_save(said, asks):
    """28 Dec: "it saves things by itself". "Remind me" (hatırlat) and "do you remember" passed as a request."""
    assert bool(memory.ASKED.search(said)) is asks


def test_passing_things_are_not_learned(monkeypatch):
    from jarvis.skills import briefing
    storage.write_text("archive.jsonl", '{"t": "x", "u": "hi", "a": "hello"}\n'
                       '{"t": "x", "u": "memory?", "a": "1. an old line"}\n')
    storage.write_text("learn_offset.txt", "0")
    seen = []

    class Reply:
        text = "\n".join("- " + f for f in (
            "He opened a 5x long on Bitcoin around 45,808", "His stop-loss is 45,000", "He uses up to 5x leverage",
            "He is on his laptop right now",
            "He has a long commute", "He plans to visit Rome in May"))
    monkeypatch.setattr(llm, "call", lambda ask, **k: seen.append(ask) or Reply)
    monkeypatch.setattr(llm, "text_of", lambda r: r.text)
    sent = []
    briefing._learn_once(type("Ctx", (), {"notify": staticmethod(sent.append)}))
    assert memory.lines() == ["He has a long commute", "He plans to visit Rome in May"]
    assert "1. He has a long commute" in sent[0] and "open positions" in " ".join(seen[0].split())
    assert "hello" in seen[0] and "an old line" not in seen[0]


def test_every_prompt_says_whether_real_orders_are_on(monkeypatch):
    """25 Dec: "my copy trades are currently running in trial mode", said while they were live."""
    from jarvis.skills import autotrade
    systems = []
    monkeypatch.setattr(llm, "run", lambda contents, **kw: systems.append(kw["system"]) or llm.Result("Fine, sir.", [], "m"))
    for mode, words in (("live", "RIGHT NOW: LIVE: you place real orders"), ("dry", "RIGHT NOW: REHEARSAL"), ("off", "RIGHT NOW: OFF")):
        monkeypatch.setattr(autotrade, "mode", lambda: mode)
        monkeypatch.setattr(autotrade, "held", lambda: {"SOL-USDT|short"} if mode == "live" else set())
        brain.ask("tell me a joke", store=False)
        assert words in systems[-1] and ("Open copies: SOL short." if mode == "live" else "Open copies: NONE.") in systems[-1]
        assert systems[-1].count("RIGHT NOW:") == 1

    def broken():
        raise OSError("bad file")
    monkeypatch.setattr(autotrade, "mode", broken)
    assert brain.ask("tell me a joke", store=False) == "Fine, sir." and "RIGHT NOW:" not in systems[-1]
