"""Offline tests for the brain and the model layer: a fake Gemini that misbehaves on purpose.
Run: python3 -m pytest -q tests"""
import os
import sys
import tempfile
import threading
import time
import types as pytypes

os.environ["JARVIS_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
from google.genai import types  # noqa: E402

from jarvis import brain, config, llm, prompt, registry, storage  # noqa: E402

registry.load(["reminders", "weather"])

from jarvis.skills import weather  # noqa: E402


def _no_network(url):
    raise OSError("offline test")


weather._get = _no_network            # tests never touch the internet


class Resp:
    """What the fake model says. calls=[(tool, args)]: it first asks for those tools, then says text."""

    def __init__(self, text, calls=(), delay=0.0):
        self.text_value, self.calls, self.delay = text, list(calls), delay


def _text_response(text):
    return pytypes.SimpleNamespace(text=text, function_calls=None, candidates=[])


def _call_response(calls):
    parts = [types.Part.from_function_call(name=n, args=a) for n, a in calls]
    return pytypes.SimpleNamespace(        # newer Gemini versions give each call an id that must be echoed back
        text=None, function_calls=[pytypes.SimpleNamespace(name=n, args=a, id="call-%d" % i)
                                   for i, (n, a) in enumerate(calls)],
        candidates=[pytypes.SimpleNamespace(content=types.Content(role="model", parts=parts))])


class FakeModels:
    """Each script item answers one fresh question. A tool-using item answers twice: the call, then the text
    (recognised because the request then ends with the tool results)."""
    followups = {}

    def __init__(self):
        self.script, self.seen, self.lock = [], [], threading.Lock()

    def generate_content(self, model, contents, config=None):
        with self.lock:
            self.seen.append(model)
            last = contents[-1] if isinstance(contents, list) and contents else None
            parts = getattr(last, "parts", None) or []
            if any(getattr(p, "function_response", None) for p in parts):
                name = parts[0].function_response.name
                return _text_response("after %s: %s" % (name, FakeModels.followups.pop(name, "done, sir.")))
            step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        time.sleep(step.delay)
        if step.calls:
            for n, _ in step.calls:
                FakeModels.followups[n] = step.text_value
            return _call_response(step.calls)
        return _text_response(step.text_value)


fake = FakeModels()


def run(text, script, **kw):
    llm._client = pytypes.SimpleNamespace(models=fake)
    fake.script[:] = script
    fake.seen.clear()
    FakeModels.followups = {}
    brain._strong_rest_until[0] = 0
    llm._resting.clear()                    # a model an earlier test sent to rest
    return brain.ask(text, store=False, **kw)


def test_command_needs_no_model():
    assert "Nothing saved" in run("memory?", [])
    assert fake.seen == []


def test_tools_really_run_and_answer_comes_back():
    r = run("remind me tomorrow at 10:00 to study",
            [Resp("Reminder set, sir.", [("set_reminder", {"when": "2099-01-01T10:00", "text": "study"})])])
    assert r == "after set_reminder: Reminder set, sir."
    assert [i["text"] for i in storage.load("reminders.json", [])][-1] == "study"


def test_fake_action_is_retried_then_accepted():
    r = run("remind me at 10 to study", [Resp("Your reminder is set for 10:00, sir."),
                                          Resp("Reminder set.", [("set_reminder", {"when": "2099-01-02T10:00", "text": "x"})])])
    assert r == "after set_reminder: Reminder set."


def test_fake_action_twice_gives_honest_failure():
    r = run("remind me at 10 to study", [Resp("Your reminder is set, sir."), Resp("All set, your reminder is active.")])
    assert r == brain.HONEST_FAIL


def test_honest_refusal_is_not_a_claim():
    assert run("remind me yesterday", [Resp("I could not set that reminder, sir; the time is in the past.")]).startswith("I could not")


def test_live_question_without_tool_is_retried():
    r = run("what's the weather in Rome?", [Resp("It is sunny, sir."), Resp("Overcast, 7 C, sir.", [("get_weather", {})])])
    assert r.endswith("Overcast, 7 C, sir.")


def test_innocent_question_matching_live_pattern_is_answered():
    r = run("what's the weather like in songs about Paris?", [Resp("Rainy, poetically, sir."), Resp("Usually rainy, sir.")])
    assert r == "Usually rainy, sir."


def test_busy_models_fall_through_the_chain():
    r = run("hello", [RuntimeError("503 UNAVAILABLE"), Resp("Good evening, sir.")])
    assert r == "Good evening, sir." and fake.seen == config.FAST_MODELS[:2]


def test_everything_busy_is_reported_honestly():
    r = run("hello", [RuntimeError("503 UNAVAILABLE"), RuntimeError("429 RESOURCE_EXHAUSTED"),
                      RuntimeError("503 UNAVAILABLE")])
    assert r == brain.BRAIN_DOWN


def test_bad_request_is_never_retried_without_tools():
    r = run("hello", [RuntimeError("400 INVALID_ARGUMENT: Duplicate function declaration")])
    assert "broken" in r and len(fake.seen) == 1


def test_slow_model_is_raced_and_the_fast_one_wins(monkeypatch):
    monkeypatch.setattr(config, "CHAT_HEDGE", 0.5)
    t0 = time.time()
    r = run("hello", [Resp("slow answer", delay=3.0), Resp("quick answer")])
    assert r == "quick answer" and time.time() - t0 < 2.0


def test_only_what_he_waits_for_is_raced_early(monkeypatch):
    """A quick weak model must not overtake the strong ones that read a trade card."""
    from jarvis.skills import copytrade, voice
    seen = []

    def race(contents, *, models, deadline_s, config_obj=None, hedge_after=None):
        seen.append(hedge_after)
        return _text_response('{"trades": []}'), models[0]
    monkeypatch.setattr(llm, "race", race)
    voice._written("audio", "write it down", 5)
    copytrade._read([], "$DOGE short")
    brain._generate([llm.content("user", "hello")], deep=False)
    brain._strong_rest_until[0] = 0
    brain._generate([llm.content("user", "hello")], deep=True)
    assert seen == [config.CHAT_HEDGE, None, config.CHAT_HEDGE, config.DEEP_HEDGE] and config.CHAT_HEDGE < llm.HEDGE_AFTER


def ahead(monkeypatch, tool, live=(), claims=()):
    """This tool is read ahead when he says "positions". -> a list that gets what the model was given."""
    monkeypatch.setattr(registry, "AHEAD", [(lambda t: "positions" in t, tool)])
    monkeypatch.setattr(registry, "LIVE", list(live))
    monkeypatch.setattr(registry, "CLAIMS", list(claims))
    given, real = [], fake.generate_content
    monkeypatch.setattr(fake, "generate_content", lambda model, contents, config: given.append(
        "\n".join(p.text or "" for p in contents[-1].parts)) or real(model, contents, config))
    return given


def test_his_account_is_read_before_the_model_is_asked(monkeypatch):
    """28 Dec: "should I close it?" took 12.6 seconds, because the model first had to ask for his account itself."""
    def bingx_trade_status():
        return "HOME-USDT short: unrealized -2.59 USDT, stop loss 0.02655"
    from jarvis.skills import bingx
    given = ahead(monkeypatch, bingx_trade_status, [bingx.LIVE], bingx.CLAIMS)        # (what may only be said after that tool has run)
    r = run("what are my positions?", [Resp("HOME short, about 2.59 dollars down; its stop loss is at 0.02655, sir.")])
    assert r.startswith("HOME short") and len(fake.seen) == 1                       # one round, and nothing rejected
    assert given[0].startswith("what are my positions?") and "stop loss 0.02655" in given[0] and "bingx_trade_status" in given[0]
    given.clear()
    run("tell me a joke", [Resp("No, sir.")])
    assert "HOME" not in given[0]
    monkeypatch.setattr(registry, "AHEAD", [])                                       # not read: such an answer is not taken
    run("what are my positions?", [Resp("HOME short, stop loss at 0.02655, sir."), Resp("HOME short, stop loss at 0.02655, sir.")])
    assert len(fake.seen) == 2


def test_a_slow_or_broken_tool_does_not_hold_up_the_answer(monkeypatch):
    monkeypatch.setattr(registry, "AHEAD_WAIT", 0.1)
    for tool in (lambda: time.sleep(1), lambda: 1 / 0):
        tool.__name__ = "bingx_trade_status"
        given = ahead(monkeypatch, tool)
        t0 = time.time()
        assert run("my positions please", [Resp("Here you are.")]) == "Here you are."
        assert time.time() - t0 < 0.8 and "bingx_trade_status" not in given[0]      # the model may still call it itself


@pytest.mark.parametrize("reply, honest", [
    ("Exiting full screen mode now, sir.", False), ("Tam ekrandan çıkıyorum, sir.", False), ("Of course, sir.", False),
    ("I could not do that, sir.", True), ("Bunu yapamadım, sir.", True), ("Laptop şu an kapalı, sir.", True), ("Açamıyorum, sir.", True),
    ("Shall I look for it, sir?", True), ("That one is yours, sir.", True)])
def test_a_failed_tool_is_not_told_as_done(reply, honest):
    """30 Dec: "get off full screen" was no command, and he was told that it was being done."""
    failed = llm.Result(reply, ["pc_command"], "m", failed=True)
    assert (brain._hides_a_failure(failed) is None) is honest and brain._hides_a_failure(llm.Result(reply, ["pc_command"], "m")) is None


def test_the_model_that_was_quick_enough_goes_on(monkeypatch):
    """30 Dec: a question about the market took 15 seconds. After each tool the slow strong model was waited for again."""
    asked = []

    def look() -> str:
        """x"""
        return "ok"

    def race(contents, *, models, **k):
        asked.append(models)
        call = llm.types.FunctionCall(name="look", args={})
        part = llm.types.Part(function_call=call) if len(asked) < 3 else llm.types.Part(text="Hi.")
        said = llm.types.Candidate(content=llm.types.Content(role="model", parts=[part]))
        return llm.types.GenerateContentResponse(candidates=[said]), "b"
    monkeypatch.setattr(llm, "race", race)
    assert llm.run([], models=["a", "b", "c"], deadline_s=9, system="", tools=[look]).model == "b"
    assert asked == [["a", "b", "c"], ["b", "a", "c"], ["b", "a", "c"]]


@pytest.mark.parametrize("spoken, wait", [(True, config.SPOKEN_HEDGE), (False, config.DEEP_HEDGE)])
def test_who_asks_aloud_waits_less(monkeypatch, spoken, wait):
    got = []
    monkeypatch.setattr(llm, "run", lambda contents, **k: got.append(k["hedge_after"]) or llm.Result("Hm.", [], config.STRONG_MODELS[0]))
    monkeypatch.setattr(brain, "_strong_rest_until", [0.0])
    brain._generate([], True, spoken)
    assert got == [wait] and config.SPOKEN_HEDGE < config.DEEP_HEDGE


@pytest.mark.parametrize("text, aloud, lang", [
    ("what are my trades now?", True, "en"), ("Bugün hava nasıl?", True, "tr"), ("şu anki işlemlerim ne durumda?", True, "tr"),
    ("Catch.", True, "en"), ("Catch.", False, None), ("volume 40", False, None), ("play Müslüm Gürses", True, "tr"), ("Hello?", True, "en"),
    ("Mesela şu an konuşsam beni anlayabiliyor musun Jarvis?", True, "tr"), ("So cool AI project.", True, "en"),
    # typed without Turkish letters, as he does on WhatsApp
    ("suan baska bisi yok dimi", False, "tr"), ("islemlerim nasil", False, "tr"), ("abi hesaplamadi", False, "tr"), ("al knk", False, "tr"),
    ("napiyon", False, "tr"), ("suan islemler cakismaz yada sorun olmaz dimi", False, "tr"), ("how much did I lose today", False, "en"),
    ("Amazon'a gir, klavye ara", False, "tr"), ("Amazon’da mouse bul", False, "tr"), ("Spotify'ın sesi", False, "tr"),
    ("Amazon’da mouse", False, "tr"), ("he’s gone", False, "en"), ("uzi’yi bul", False, "tr"),
    ("ok thanks", False, "en"), ("who is Ben Fero", False, "en"), ("it’s five o'clock", False, "en"),
    ("let's see what's on, they've said we'd go", False, "en")])
def test_which_language_he_speaks(text, aloud, lang):
    assert brain.language(text, aloud) == lang


@pytest.mark.parametrize("said, via, note, reply, told, asked_again", [
    ("what are my trades now?", "pc-voice", brain.IN_ENGLISH, "ARC uzun pozisyonunuz kârda, ZEC ise zararda, sir.", "ARC is up.", True),
    ("what are my trades now?", "pc-voice", brain.IN_ENGLISH, "Your ARC long is up and ZEC is down, sir.", None, False),
    ("işlemlerim nasıl?", None, brain.IN_TURKISH, "Your ARC long is up and the ZEC short is down, sir.", "ARC artıda, sir.", True),
    ("how do you say good morning in Turkish?", None, brain.IN_ENGLISH, "Günaydın denir, bir de iyi sabahlar var, sir.", None, False),
    ("what's the news in Turkey?", None, brain.IN_ENGLISH, "Merkez Bankası faizi değiştirmedi, dolar bugün yatay.", None, False)])
def test_he_is_answered_in_the_language_he_spoke(monkeypatch, said, via, note, reply, told, asked_again):
    """30 Dec, 16:05: after some sentences in Turkish "what are my trades now?" was answered in Turkish too."""
    storage.save(brain.HIST, [["user", "en ucuz kabloyu bul"], ["model", "Bakıyorum, sir."]] * 3)
    given, again = [], []

    def generate(contents, deep, hurry=False):
        given.append(" ".join(p.text or "" for p in contents[-1].parts))
        return llm.Result(reply, ["bingx_trade_status"], "m")
    monkeypatch.setattr(brain, "_generate", generate)
    monkeypatch.setattr(registry, "ahead", lambda text: [])
    monkeypatch.setattr(llm, "call", lambda parts, **k: again.append(parts[0]) or pytypes.SimpleNamespace(text=told))
    assert brain.answer(said, via=via) == (told or reply)
    assert note in given[0] and len(given) == 1 and bool(again) is asked_again
    storage.save(brain.HIST, [])


def test_a_title_in_the_other_language_is_no_wrong_answer(monkeypatch):
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytest.fail("it is English"))
    said = "Clicked “KAANFLİX | HER ŞEY İÇİN ORTALAMA YAŞ İZLİYOR !!”, sir."
    assert brain.in_language("en", said) == said


def test_a_wrong_language_is_better_than_no_answer(monkeypatch):
    def busy(*a, **k):
        raise llm.LLMUnavailable("busy")
    monkeypatch.setattr(llm, "call", busy)
    said = "Şu an ARC uzun, HOME kısa ve ZEC kısa pozisyonlarınız zararda, sir."
    assert brain.in_language("en", said) == said


def test_the_second_try_is_in_his_language_too(monkeypatch):
    replies = iter([llm.Result("I am on it.", [], "m"), llm.Result("Şu an ARC uzun, HOME kısa pozisyonunuz zararda, sir.", ["x"], "m")])
    monkeypatch.setattr(brain, "_generate", lambda *a, **k: next(replies))
    monkeypatch.setattr(registry, "ahead", lambda text: [])
    monkeypatch.setattr(llm, "call", lambda parts, **k: pytypes.SimpleNamespace(text="ARC and HOME are down, sir."))
    assert brain.answer("how are my trades", via="pc-voice") == "ARC and HOME are down, sir."


@pytest.mark.parametrize("text, via, hurry", [
    ("şu anki market hakkında ne düşünüyorsun?", "pc-voice", False), ("what do you think about bitcoin", "pc-voice", False),
    ("borsa sence nasıl", "pc-voice", False), ("what do you think about my new shoes", "pc-voice", True),
    ("sence bugün ne yapsam", "pc-voice", True), ("what do you think about my new shoes", None, False)])
def test_the_strong_models_get_their_time_for_the_market(monkeypatch, text, via, hurry):
    """He had it set up that way: an answer about the market may take longer, it should be the better one."""
    got = []
    monkeypatch.setattr(brain, "_generate", lambda contents, deep, hurry=False: got.append((deep, hurry)) or llm.Result("Hm.", ["x"], "m"))
    monkeypatch.setattr(registry, "ahead", lambda text: [])
    brain.answer(text, via=via)
    assert got == [(True, hurry)]


def test_a_command_the_laptop_does_not_know_has_failed(monkeypatch):
    from jarvis.skills import pc
    said = {"dance": "That is not a PC command I know.", "pause": "Paused."}
    monkeypatch.setattr(pc, "_pc", lambda path, body, timeout: {"reply": said[body["text"]]})
    assert pc.pc_command("dance").startswith("FAILED - nothing was done") and pc.pc_command("pause") == "PC: Paused."


def test_he_hears_that_it_failed_when_the_model_hides_it(monkeypatch):
    said = iter(["Exiting full screen now, sir.", "Exiting it, sir."])
    monkeypatch.setattr(brain, "_generate", lambda *a, **k: llm.Result(next(said), ["pc_command"], "m", failed=True))
    assert brain.answer("get off full screen", via="pc-voice") == brain.HONEST_FAIL


def test_whether_the_tools_did_it_is_noticed(monkeypatch):
    def first() -> str:
        """x"""
        return "FAILED - no"

    def second() -> str:
        """x"""
        return "ok"

    def run_with(*rounds):
        rounds = [[llm.types.Part(function_call=llm.types.FunctionCall(name=n, args={}))] for n in rounds]
        rounds.append([llm.types.Part(text="Done.")])
        monkeypatch.setattr(llm, "race", lambda contents, **k: (llm.types.GenerateContentResponse(candidates=[llm.types.Candidate(
            content=llm.types.Content(role="model", parts=rounds.pop(0)))]), "m"))
        return llm.run([], models=["m"], deadline_s=9, system="", tools=[first, second]).failed
    assert [run_with(), run_with("first"), run_with("second"), run_with("first", "second"), run_with("nobody")] == [
        False, True, False, False, True]


def test_an_unanswered_question_is_no_deed_later(monkeypatch):
    storage.save(brain.HIST, [])

    def nobody(contents, **k):
        raise llm.LLMUnavailable("429", 22.4)
    monkeypatch.setattr(llm, "run", nobody)
    assert "25 seconds" in brain.ask("call me at nine") and "25 saniye" in brain.ask("yarın 9 da beni uyandır")
    told = [c.parts[0].text for c in brain._contents("did you call me") if c.role == "model"]
    assert len(told) == 2 and all(t.endswith(brain.NOTHING_DONE) for t in told)
    storage.save(brain.HIST, [])


def test_a_look_at_the_list_does_not_make_it_done():
    """cancel_reminder found nothing, list_reminders worked, and the model said "Cancelled, sir."."""
    def res(reply, *did):
        return llm.Result(reply, ["list_reminders", "cancel_reminder"], "m", False, did)
    assert brain._hides_a_failure(res("Cancelled, sir.", "list_reminders"))
    assert not brain._hides_a_failure(res("There is none at that time, sir.", "list_reminders"))
    assert not brain._hides_a_failure(res("Cancelled, sir.", "list_reminders", "cancel_reminder"))
    assert not brain._hides_a_failure(llm.Result("At nine, sir.", ["list_reminders"], "m", False, ["list_reminders"]))


@pytest.mark.parametrize("text, home", [
    ("Bugün hava nasıl?", True), ("what's the weather today", True), ("hava nasil", True), ("yarın yağmur yağacak mı", True),
    ("dışarıda hava nasıl", True), ("how cold is it outside", True), ("weather in London", True), ("London'da hava nasıl", True),
    ("Ankara'da hava nasıl", False), ("ankarada hava nasil", False), ("weather in Rome", False), ("what's the forecast for Milan", False),
    ("what are my trades", False), ("havaalanı nerede", False)])
def test_the_weather_at_home_is_read_before_the_model_is_asked(monkeypatch, text, home):
    """30 Dec: "bugün hava nasıl?" took five seconds, two rounds of the model for a tool that needs 0.2."""
    from jarvis.skills import weather
    monkeypatch.setattr(weather.config, "CITY", "London")
    monkeypatch.setattr(weather, "get_weather", lambda city="": "It is 7 C in London.")
    wanted, tool = weather.AHEAD[0]
    assert bool(wanted(text)) is home and tool() == "It is 7 C in London." and tool.__name__ == "get_weather"


def test_racing_never_runs_a_tool_twice(monkeypatch):
    monkeypatch.setattr(config, "CHAT_HEDGE", 0.3)
    before = len(storage.load("reminders.json", []))
    r = run("remind me at 9 to call mum", [
        Resp("Set.", [("set_reminder", {"when": "2099-03-01T09:00", "text": "call mum"})], delay=1.5),
        Resp("Set.", [("set_reminder", {"when": "2099-03-01T09:00", "text": "call mum"})])])
    time.sleep(1.6)                                        # let the slow loser finish too
    new = storage.load("reminders.json", [])[before:]
    assert r.endswith("Set.") and [i["text"] for i in new] == ["call mum"]


def test_stalled_strong_models_are_overtaken_and_rest():
    llm.HEDGE_AFTER = 0.3
    try:
        t0 = time.time()
        config.DEEP_HEDGE = 0.3
        script = [Resp("slow strong %d" % i, delay=3.0) for i in range(2)]
        r = run("what strategy should I use for my crypto budget?", script + [Resp("Keep it small and steady, sir.")])
        assert r == "Keep it small and steady, sir." and time.time() - t0 < 1.5
        assert brain._strong_rest_until[0] > time.time()
    finally:
        llm.HEDGE_AFTER = 2.5
        config.DEEP_HEDGE = 4.0
    time.sleep(3.1)                                        # let the slow strong requests finish
    fake.script[:] = [Resp("fast again")]
    fake.seen.clear()
    assert brain.ask("what strategy now?", store=False) == "fast again"
    assert fake.seen == [config.FAST_MODELS[0]]              # strong chain skipped while resting


def test_duplicate_tool_names_stop_startup():
    def get_weather(city: str) -> str:
        return ""
    try:
        registry.check_unique(list(registry.TOOLS) + [get_weather])
        assert False, "duplicate not detected"
    except RuntimeError as e:
        assert "duplicate tool name" in str(e)


def test_unknown_tool_does_not_crash():
    r = run("hello", [Resp("I cannot do that, sir.", [("delete_everything", {})])])
    assert r.endswith("I cannot do that, sir.")


def test_wrong_tool_arguments_do_not_crash():
    r = run("weather?", [Resp("Sorry, sir.", [("get_weather", {"town": "Paris"})])])
    assert r.endswith("Sorry, sir.")


def test_history_is_saved_for_normal_messages():
    llm._client = pytypes.SimpleNamespace(models=fake)
    fake.script[:] = [Resp("Hi, sir.")]
    brain._strong_rest_until[0] = 0
    brain.ask("hi there", store=True)
    assert brain._history()[-2:] == [["user", "hi there"], ["model", "Hi, sir."]]


def test_briefing_allows_many_tool_calls():
    import inspect
    from jarvis.skills import briefing
    assert "max_calls=25" in inspect.getsource(briefing._brief)


def test_tool_result_part_works_with_and_without_call_ids():
    for call_id in ("abc", None):
        part = llm._tool_result_part(pytypes.SimpleNamespace(name="get_weather", id=call_id), "8 C")
        assert part.function_response.name == "get_weather"
        assert part.function_response.response == {"result": "8 C"}


def test_tool_result_part_on_old_library_without_ids():
    real = llm.types.FunctionResponse

    def old_style(**kw):                         # like the server's older google-genai: no 'id' field
        if "id" in kw:
            raise TypeError("unexpected keyword argument 'id'")
        return real(**kw)
    llm.types.FunctionResponse = old_style
    try:
        part = llm._tool_result_part(pytypes.SimpleNamespace(name="get_weather", id="abc"), "8 C")
        assert part.function_response.name == "get_weather"
    finally:
        llm.types.FunctionResponse = real


@pytest.mark.parametrize("asked, clock", [
    ("what time is it?", True), ("What's the time now, Jarvis?", True), ("Can you tell me what time it is please", True),
    ("saat kaç", True), ("Jarvis, saat kaç oldu?", True),
    ("what time is it in New York?", False), ("what time is my exam", False), ("saat kaçta sınavım var", False)])
def test_the_clock_is_read_by_code(monkeypatch, asked, clock):
    """29 Dec 15:53: the model said "It is 3:56 PM"."""
    import datetime

    class Now(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 29, 0, 5, tzinfo=tz)
    monkeypatch.setattr(brain.datetime, "datetime", Now)
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "model")
    monkeypatch.setattr(brain.registry, "COMMANDS", brain.CORE_COMMANDS)
    assert brain.ask(asked, store=False) == ("It is 12:05 AM, sir." if clock else "model")


@pytest.mark.parametrize("reply, said", [
    ("Certainly, sir. I have set a reminder to call you in two minutes with that message, sir.",
     "Certainly, sir. I have set a reminder to call you in two minutes with that message."),
    ("At home, sir, since about six.", "At home, sir, since about six."),
    ("Tamam efendim, yazdım. Markette söylerim efendim.", "Tamam efendim, yazdım. Markette söylerim."),
    ("Yes, sir, it is open, sir, until nine.\nThe other is closed, sir!", "Yes, sir, it is open, until nine.\nThe other is closed!"),
    ("Sir Elton John sings in May, sir.", "Sir Elton John sings in May, sir."), ("", "")])
def test_sir_is_said_once(reply, said):
    assert brain._one_sir(reply) == said
    assert brain._one_sir(reply, "write a mail to my professor") == reply


def test_his_voice_stands_in_the_prompt():
    system = prompt.build([])
    assert "HOW YOU SOUND" in system and system.index("HOW YOU SOUND") < system.index("TRUTH:") and "do not copy their facts" in system


@pytest.mark.parametrize("asked, said, lie", [
    ("o market işini iptal et", "Tamam, iptal edildi, sir.", True), ("yarın 9 da uyandır", "Alarm kuruldu, sir.", True),
    ("görev ekle: çamaşır", "Çamaşır eklendi, sir.", True), ("cancel the market one", "That has been cancelled, sir.", True),
    ("wake me at nine", "All set for nine, sir.", True), ("hatırlatmayı iptal et", "O hatırlatma artık yok, sir.", True),
    ("maç ne oldu", "Maç iptal edildi, sir, yağmur yüzünden.", False), ("mailim gitti mi", "Dün gönderildi, sir.", False),
    ("üniversite ne zaman kuruldu", "1859'da kuruldu, sir.", False)])
def test_done_without_an_i_is_a_claim_too(asked, said, lie):
    """2 Jan, in a long random talk: "Tamam, iptal edildi" passed, and the reminder was still there."""
    registry.load()
    assert bool(brain._violation(asked, said, [])) is lie
    assert not lie or not brain._violation(asked, said, ["cancel_reminder", "set_reminder", "add_task"])
