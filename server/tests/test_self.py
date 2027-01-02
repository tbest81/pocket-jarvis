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
        assert pc["said"] == chat["said"] + [brain.TYPED_NOTE]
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
        copies = "Open copies: SOL short (stop not looked at lately" if mode == "live" else "Open copies: NONE."
        assert words in systems[-1] and copies in systems[-1]
        assert systems[-1].count("RIGHT NOW:") == 1

    def broken():
        raise OSError("bad file")
    monkeypatch.setattr(autotrade, "mode", broken)
    assert brain.ask("tell me a joke", store=False) == "Fine, sir." and "RIGHT NOW:" not in systems[-1]


def test_a_message_about_money_is_sent_until_whatsapp_takes_it(monkeypatch):
    """28 Dec: with the bridge restarting, "ARC kapatıldı" was logged as failed and never seen."""
    out, up, naps = [], [False], []
    monkeypatch.setattr(notify, "to_pc", lambda t: None)
    monkeypatch.setattr(notify, "_post", lambda t: up[0] and (out.append(t) or True))

    def nap(s):
        naps.append(s)
        up[0] = len(naps) >= 3
        assert len(naps) < 20
    monkeypatch.setattr(notify.time, "sleep", nap)

    class Later:
        def __init__(self, target, **kw):
            jobs.append(target)

        def start(self):
            pass
    jobs = []
    monkeypatch.setattr(notify.threading, "Thread", Later)
    assert notify.whatsapp("reminder") is False and not jobs                      # its caller tries again itself
    notify.sure("ARC kapatıldı")
    notify.sure("DOGE açıldı")
    assert len(jobs) == 1 and not out
    jobs[0]()
    assert out == ["ARC kapatıldı", "DOGE açıldı"] and not notify._unsent
    assert len([x for x in storage.load(notify.SENT, []) if "ARC" in x[1]]) == 1
    notify.sure("now")
    assert out[-1] == "now" and len(jobs) == 1
    notify._unsent.append((0.0, "six hours old"))
    notify._resend()
    assert "six hours old" not in out


def test_a_command_that_fails_is_answered(monkeypatch):
    """A command that met a BingX outage raised, and WhatsApp showed "I cannot reach my brain"."""
    import re

    def broken(text, m):
        raise OSError("BingX down")
    monkeypatch.setattr(registry, "COMMANDS", [(re.compile("^trade durum$"), broken)])
    assert "çalışmadı (BingX down)" in brain.ask("trade durum", store=False)


def test_main_gives_the_money_modules_the_sure_way(monkeypatch):
    from jarvis.skills import autotrade, bingx, telegram_watch
    ctx = type("Ctx", (), {"notify": lambda t: "plain", "sure": lambda t: "sure"})
    got = []
    monkeypatch.setattr(bingx, "_creds", lambda: ("k", "s"))
    monkeypatch.setattr(telegram_watch, "_info", {"state": "", "seen": 0.0, "told": False})
    monkeypatch.setattr(telegram_watch, "_login", lambda: {"session": "x", "chats": []})

    class Stop(BaseException):
        pass

    def stop(n):
        got.append(n)
        raise Stop
    monkeypatch.setattr(bingx, "_cycle", stop)
    monkeypatch.setattr(telegram_watch, "_session", lambda login, n: stop(n))
    for mod in (bingx, telegram_watch):
        monkeypatch.setattr(mod.time, "sleep", lambda s: None)
        with pytest.raises(Stop):
            mod._loop(ctx)
    monkeypatch.setattr(autotrade.threading, "Thread", lambda target, args, **k: type("T", (), {"start": lambda s: got.append(args[0])})())
    monkeypatch.setattr(autotrade, "_notify_later", [None])
    autotrade.start(ctx)
    assert [n("x") for n in got] == ["sure"] * 3


def test_what_the_skills_want_read_ahead_is_collected_and_logged(capsys):
    """registry.load() runs again after a change: nothing may be in the list twice."""
    registry.load()
    registry.load()
    names = [tool.__name__ for _, tool in registry.AHEAD]
    assert names == ["list_tasks", "upcoming_dates", "his_phone", "shopping_list", "nearest_shops", "get_weather", "bingx_trade_status",
                     "look_at_screen", "exam_plan", "spending", "while_away"]
    assert registry.ahead("naber") == []
    registry.AHEAD[6][1]()
    assert "[tool] bingx_trade_status" in capsys.readouterr().out
