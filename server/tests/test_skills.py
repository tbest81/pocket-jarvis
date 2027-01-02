"""Offline tests for the skills' own logic: PC control and its confirmations, the voice credit guard,
transcription, usage warnings, the HUD data format, morning briefing and nightly learning, mail, reminders and
price alerts. Nothing here touches the internet, the laptop, WhatsApp or real data."""
import datetime
import json
import os
import sys
import threading
import time
import types as pytypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, llm, memory, registry, storage  # noqa: E402
from jarvis.skills import (bingx, briefing, mail, market, pc, reminders, school, usage,  # noqa: E402
                           voice)


def setup_module():
    registry.load()


class Ctx:
    """Stands in for WhatsApp: records messages; ok=False simulates the bridge being down."""

    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def notify(self, text):
        if not self.ok:
            return False
        self.sent.append(text)
        return True


def test_tests_never_use_real_data_or_keys():
    assert not config.DATA.startswith("/home/jarvis") and not config.SECRETS.startswith("/home/jarvis")
    assert "jarvis-test" in config.SECRETS


def test_current_message_is_separate_per_thread():
    """A WhatsApp 'yes' must never confirm something asked on the laptop at the same moment (and vice versa)."""
    seen = {}

    def worker(name, text):
        brain.CURRENT["text"] = text
        time.sleep(0.2)
        seen[name] = brain.CURRENT.get("text", "")

    ts = [threading.Thread(target=worker, args=("wa", "yes")), threading.Thread(target=worker, args=("pc", "no"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert seen == {"wa": "yes", "pc": "no"}
    assert threading.Thread(target=lambda: seen.update(new=brain.CURRENT.get("text", ""))).start() is None
    time.sleep(0.05)
    assert seen["new"] == ""


# ================================================================ PC control (fake laptop API)
class FakeLaptop(BaseHTTPRequestHandler):
    calls = []
    token = "test-token"

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.headers.get("X-Token") != FakeLaptop.token:
            self.send_response(403)
            self.end_headers()
            return
        FakeLaptop.calls.append((self.path, body))
        out = {"/cmd": {"reply": "Playing " + body.get("text", "")},
               "/screenshot": {"jpg_b64": "SlBH"},
               "/file": {"name": "cv.pdf", "mime": "application/pdf", "b64": "UERG"} if body.get("name") != "missing"
               else {"error": "no file matching 'missing'"},
               "/power": {"reply": "done: " + body.get("action", "")}}.get(self.path, {"error": "unknown"})
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class FakeBridge(BaseHTTPRequestHandler):
    media = []

    def do_POST(self):
        FakeBridge.media.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"sent")

    def log_message(self, *a):
        pass


@pytest.fixture
def laptop(tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLaptop)
    wa = ThreadingHTTPServer(("127.0.0.1", 0), FakeBridge)
    for s in (srv, wa):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    tok = tmp_path / "pc_token.txt"
    tok.write_text("test-token\n")
    saved = pc.PC_URL, pc.TOKEN_FILE, pc.WA_MEDIA
    pc.PC_URL, pc.TOKEN_FILE = "http://127.0.0.1:%d" % srv.server_address[1], str(tok)
    pc.WA_MEDIA = "http://127.0.0.1:%d/media" % wa.server_address[1]
    FakeLaptop.calls, FakeBridge.media = [], []
    pc._pending.clear()
    yield tok
    srv.shutdown()
    wa.shutdown()
    pc.PC_URL, pc.TOKEN_FILE, pc.WA_MEDIA = saved


def said(text):
    brain.CURRENT["text"] = text


def test_pc_command_reaches_laptop_with_token(laptop):
    assert pc.pc_command("play Get Lucky") == "PC: Playing play Get Lucky"
    assert FakeLaptop.calls == [("/cmd", {"text": "play Get Lucky"})]


def test_pc_wrong_token_is_reported(laptop):
    laptop.write_text("other-token")
    out = pc.pc_command("pause")
    assert out.startswith("FAILED") and "token" in out and FakeLaptop.calls == []


def test_pc_offline_says_failed():
    saved = pc.PC_URL, pc.TOKEN_FILE
    pc.TOKEN_FILE = os.path.join(config.SECRETS, "pc_token.txt")
    open(pc.TOKEN_FILE, "w").write("x")
    pc.PC_URL = "http://127.0.0.1:9"                     # nothing listens there
    try:
        for out in (pc.pc_command("pause"), pc.pc_screenshot(), pc.pc_send_file("cv"), pc.pc_power("lock")):
            assert out.startswith("FAILED - nothing was done: the PC is not reachable"), out
    finally:
        pc.PC_URL, pc.TOKEN_FILE = saved


def test_pc_screenshot_and_file_go_to_whatsapp(laptop):
    assert pc.pc_screenshot() == "Screenshot taken and sent to WhatsApp."
    assert FakeBridge.media[-1]["kind"] == "image" and FakeBridge.media[-1]["b64"] == "SlBH"
    assert pc.pc_send_file("cv") == "Sent cv.pdf to WhatsApp."
    assert FakeBridge.media[-1]["kind"] == "document" and FakeBridge.media[-1]["filename"] == "cv.pdf"
    assert pc.pc_send_file("missing").startswith("Could not send the file: no file matching")


def test_pc_shutdown_needs_his_yes_in_the_next_message(laptop):
    said("shut down my pc")
    assert pc.pc_power("shutdown").startswith("CONFIRMATION NEEDED")
    assert pc.pc_power("shutdown").startswith("CONFIRMATION NEEDED")     # model calling twice cannot confirm
    assert not [c for c in FakeLaptop.calls if c[0] == "/power"]
    said("yes")
    assert pc.pc_power("shutdown") == "PC: done: shutdown"
    assert FakeLaptop.calls[-1] == ("/power", {"action": "shutdown", "target": ""})
    said("yes")                                                          # the yes is used up
    assert pc.pc_power("shutdown").startswith("CONFIRMATION NEEDED")


def test_pc_no_or_other_action_or_late_yes_does_nothing(laptop):
    said("shut down my pc")
    pc.pc_power("shutdown")
    said("no")
    assert pc.pc_power("shutdown").startswith("CONFIRMATION NEEDED")
    said("restart it")
    pc.pc_power("restart")
    said("yes")
    assert pc.pc_power("shutdown").startswith("CONFIRMATION NEEDED")      # yes was for restart, not shutdown
    said("close chrome")
    pc.pc_power("close_app", "chrome")
    pc._pending["t"] -= 200                                              # more than 3 minutes later
    said("yes")
    assert pc.pc_power("close_app", "chrome").startswith("CONFIRMATION NEEDED")
    assert not [c for c in FakeLaptop.calls if c[0] == "/power"]


def test_pc_turkish_yes_and_immediate_actions(laptop):
    said("put the pc to sleep")
    pc.pc_power("sleep")
    said("evet")
    assert pc.pc_power("sleep") == "PC: done: sleep"
    assert pc.pc_power("lock") == "PC: done: lock"
    assert pc.pc_power("format_disk").startswith("Unknown action")


# ================================================================ voice: credit guard, cache, speakable text
@pytest.fixture
def tts(tmp_path):
    made = []

    def fake_make(text, v, fmt, strict):
        made.append(v)
        if v.startswith("eleven:"):
            voice._count(text, "eleven_flash_v2_5")
        return b"AUDIO", v

    saved = voice._make, voice.CACHE_DIR
    voice._make, voice.CACHE_DIR = fake_make, str(tmp_path / "cache")
    storage.save(voice.COUNT_FILE, {})
    yield made
    voice._make, voice.CACHE_DIR = saved
    storage.save(voice.COUNT_FILE, {})


def test_speakable_cleans_and_cuts():
    t = voice.speakable("**Hello** sir! See https://x.com/a 🚀 " + "Long sentence here. " * 40)
    assert "http" not in t and "*" not in t and "🚀" not in t
    assert len(t) <= voice.SPEAK_MAX and t.endswith(".")


def test_elevenlabs_counted_at_half_credit_and_cached(tts):
    r1 = voice._route_tts({"text": "Good morning sir.", "voice": "finley"})
    r2 = voice._route_tts({"text": "Good morning sir.", "voice": "finley"})
    assert r1["voice"].startswith("eleven:") and r2.get("cached") is True
    assert len(tts) == 1                                   # the repeat cost nothing
    assert voice.eleven_used() == int(0.5 * len("Good morning sir."))


def test_low_credits_switch_to_free_voice_but_sample_stays_strict(tts):
    storage.save(voice.COUNT_FILE, {"month": time.strftime("%Y-%m"), "credits": 0.91 * voice.ELEVEN_MONTHLY})
    assert voice._route_tts({"text": "Hello there.", "voice": "finley"})["voice"] == voice.DEFAULT_VOICE
    assert voice._route_tts({"text": "Sample.", "voice": "finley", "strict": True})["voice"].startswith("eleven:")


def test_credit_count_resets_each_month(tts):
    storage.save(voice.COUNT_FILE, {"month": "2000-01", "credits": 29999})
    assert voice.eleven_used() == 0
    voice._count("abcd", "eleven_flash_v2_5")
    assert voice.eleven_used() == 2


def test_elevenlabs_failure_falls_back_and_is_not_cached(tmp_path):
    saved = voice._eleven, voice.CACHE_DIR, voice.subprocess.run
    calls = []

    def fake_run(args, **kw):                               # edge-tts and ffmpeg: write the output file
        calls.append(args[0])
        open(args[-1], "wb").write(b"OGG")

    def broken(*a):
        raise OSError("ElevenLabs down")

    voice._eleven, voice.CACHE_DIR, voice.subprocess.run = broken, str(tmp_path / "c"), fake_run
    try:
        r = voice._route_tts({"text": "Fallback please.", "voice": "finley"})
        assert r["voice"] == voice.DEFAULT_VOICE and r["ogg_b64"]
        assert not os.path.exists(voice.CACHE_DIR) or not os.listdir(voice.CACHE_DIR)
        with pytest.raises(OSError):
            voice._route_tts({"text": "Strict sample.", "voice": "finley", "strict": True})
    finally:
        voice._eleven, voice.CACHE_DIR, voice.subprocess.run = saved


def test_set_voice_aliases_and_validation():
    assert voice._route_set_voice({"voice": "Finley"})["voice"].startswith("eleven:fnYMz3F5gMEDGMWcH1ex")
    assert "error" in voice._route_set_voice({"voice": "x; rm -rf /"})
    assert voice.voice().startswith("eleven:")
    storage.write_text(voice.VOICE_FILE, "")
    assert voice.voice() == voice.DEFAULT_VOICE


def _fake_call(text):
    def call(contents, **kw):
        call.contents = contents
        return pytypes.SimpleNamespace(text=text)
    return call


def test_transcribe_returns_words_and_drops_noise():
    saved = llm.call
    try:
        llm.call = _fake_call("Hello Jarvis")
        assert voice._route_transcribe({"audio_b64": "T0dH", "mime": "audio/ogg; codecs=opus"}) == {"text": "Hello Jarvis"}
        assert llm.call.contents[0].inline_data.mime_type == "audio/ogg"
        for noise in ("", "[noise]", "(silence)", "<inaudible>", "...", "No speech"):
            llm.call = _fake_call(noise)
            assert voice._route_transcribe({"audio_b64": "T0dH"}) == {"text": ""}, noise
    finally:
        llm.call = saved


@pytest.mark.parametrize("answer, called, text", [
    ("JARVIS: what time is it?", True, "Jarvis, what time is it?"), ("JARVIS: trade kapat HOME", True, "Jarvis, trade kapat HOME"),
    ("Hey Jarvis, saat kaç?", True, "Jarvis, saat kaç?"), ("JARVIS:", True, "Jarvis."), ("JARVIS: [silence]", True, "Jarvis."),
    ("Hey, Carvis what time is it", True, "Jarvis, what time is it"), ("Bak kanka. Hey Çarvis, saat kaç?", True, "Jarvis, saat kaç?"),
    ("yes I know hey jervis play music", True, "Jarvis, play music"), ("Hey Servis", True, "Jarvis."),
    ("", False, ""), ("süzül", False, ""), ("home", False, ""), ("Dirty deeds! Hey! There we go!", False, ""),
    ("servis geldi mi", False, ""), ("hey, I have never seen this", False, ""), ("I told you about Jarvis yesterday", False, "")])
def test_a_wake_up_counts_only_when_he_was_really_called(monkeypatch, answer, called, text):
    """29 Dec: the small detector took talk in the room for "hey jarvis" and Jarvis answered it."""
    fake = _fake_call(answer)
    monkeypatch.setattr(llm, "call", fake)
    want = {"called": True, "text": text} if called else {"called": False, "text": "", "heard": answer}
    assert voice._route_transcribe({"audio_b64": "T0dH", "wake": True}) == want
    # the model writes down, it does not judge: told "when in doubt, not called" it refused two clear calls in a row
    asked = fake.contents[1]
    assert "Hey Jarvis" in asked and "NOT CALLED" not in asked and "Servis" not in asked


# ================================================================ usage report and warnings
def test_usage_report_and_each_warning_only_once():
    saved = usage.eleven, usage.tavily, usage.gmail, llm.usage_today
    usage.eleven = lambda: (25000, 30000, "the 1st")
    usage.tavily = lambda: (850, 1000)
    usage.gmail = lambda: (False, 3, "expired")
    llm.usage_today = lambda: (300, 40)
    storage.save(usage.STATE, {})
    try:
        rep = usage._cmd_usage("usage?", None)
        assert "25000 / 30000" in rep and "850 / 1000" in rep and "EXPIRED" in rep and "300 requests" in rep
        ctx = Ctx()
        usage._check(ctx)
        usage._check(ctx)                                  # second run: nothing new to say
        text = "\n".join(ctx.sent)
        assert len(ctx.sent) == len(set(ctx.sent)) >= 4
        assert "ElevenLabs" in text and "web search" in text and "Gmail" in text and "Gemini" in text
    finally:
        usage.eleven, usage.tavily, usage.gmail, llm.usage_today = saved


def test_usage_survives_broken_checks():
    saved = usage.eleven, usage.tavily, usage.gmail

    def boom():
        raise OSError("no network")

    usage.eleven = usage.tavily = boom
    usage.gmail = lambda: (None, None, "not connected")
    try:
        rep = usage.usage_report()
        assert "could not check" in rep and "not connected" in rep
        usage._check(Ctx())
    finally:
        usage.eleven, usage.tavily, usage.gmail = saved


def test_usage_direct_command_needs_no_model():
    assert brain.ask("usage?", store=False).startswith("Here is the current status")


# ================================================================ HUD: exactly the fields the laptop draws
def test_the_tests_cannot_reach_the_internet(no_internet):
    with pytest.raises(OSError):
        bingx._get("/openApi/swap/v2/quote/premiumIndex", {"symbol": "ETH-USDT"})
    assert no_internet == ["open-api.bingx.com"]
    no_internet.clear()


def test_the_laptop_screen_asks_bingx_nothing_for_a_position(monkeypatch):
    """It looks every second; the mark price BingX may leave out is asked for by the watcher only."""
    p = {"symbol": "ETH-USDT", "positionSide": "SHORT", "positionAmt": "-1", "leverage": "5", "unrealizedProfit": "-2.5"}
    asked = []
    monkeypatch.setattr(bingx, "_get", lambda path, params=None: asked.append(path) or {"markPrice": "1562"})
    assert bingx._numbers(p, ask=False)["margin"] == 0 and asked == []
    assert bingx._numbers(p)["margin"] == pytest.approx(312.4) and len(asked) == 1
    assert bingx._numbers(dict(p, markPrice="1562"), ask=False)["margin"] == pytest.approx(312.4) and len(asked) == 1


def test_hud_status_matches_what_the_laptop_draws():
    saved = bingx._creds, bingx._balance, bingx._positions, dict(market._board)
    bingx._creds = lambda: ("k", "s")
    bingx._balance = lambda: {"availableMargin": "12.345", "equity": "60.5"}
    bingx._positions = lambda: [
        {"symbol": "BTC-USDT", "positionSide": "LONG", "positionAmt": "0.01", "unrealizedProfit": "5",
         "initialMargin": "50", "leverage": "10"},
        {"symbol": "ETH-USDT", "positionSide": "BOTH", "positionAmt": "-1", "unrealizedProfit": "-2.5",
         "initialMargin": "0", "leverage": "5"}]
    bingx._status_cache["t"] = 0
    market._board.update(crypto={"BTC": (45000.0, 2.5), "ETH": (3000.0, None)}, slow={"BTC.D": (57.3, None)})
    today = school._today()
    storage.save(school.FILE, [])
    school.add_date("Analysis exam", (today + datetime.timedelta(days=5)).isoformat(), "14:30")
    school.add_date("Dentist appointment", (today + datetime.timedelta(days=9)).isoformat())
    reminders.add_task("buy batteries")
    try:
        d = json.loads(json.dumps({k: fn() for k, fn in registry.STATUS.items()}))   # as sent over HTTP
        b = d["bingx"]
        assert b["equity"] == 60.5 and b["balance"] == 12.35
        assert [(p["symbol"], p["side"], p["leverage"], p["pnl"], p["pnl_pct"]) for p in b["positions"]] == \
            [("BTC-USDT", "LONG", 10, 5.0, 10.0), ("ETH-USDT", "SHORT", 5, -2.5, 0.0)]
        assert any(e["name"] == "Analysis exam" and e["days"] == 5 and isinstance(e["ts"], (int, float))
                   for e in d["exams"])
        texts = [t["text"] for t in d["tasks"]]
        assert "buy batteries" in texts and "Dentist appointment" in texts and "Analysis exam" not in texts
        assert all(isinstance(t["done"], bool) for t in d["tasks"])
        rows = {m["symbol"]: m for m in d["market"]}
        assert rows["BTC"]["change_pct"] == 2.5 and isinstance(rows["BTC"]["price"], str)
        assert rows["BTC.D"]["price"] == "57.3%" and rows["BTC.D"]["change_pct"] is None
        assert rows["ETH"]["change_pct"] is None
    finally:
        bingx._creds, bingx._balance, bingx._positions = saved[:3]
        market._board.clear()
        market._board.update(saved[3])
        bingx._status_cache["t"] = 0


def test_hud_bingx_card_empty_when_no_key_or_api_down():
    saved = bingx._creds, bingx._balance
    try:
        bingx._creds = lambda: (None, None)
        bingx._status_cache["t"] = 0
        assert bingx.status() is None
        bingx._creds = lambda: ("k", "s")

        def down():
            raise OSError("BingX down")

        bingx._balance = down
        bingx._status_cache["t"] = 0
        assert bingx.status() is None
    finally:
        bingx._creds, bingx._balance = saved
        bingx._status_cache["t"] = 0


# ================================================================ morning briefing and nightly learning
def _at(h, m, day=17):
    return datetime.datetime(2026, 12, day, h, m, tzinfo=config.TZ)


def test_morning_briefing_once_per_day_and_failure_is_told():
    saved = briefing._brief, briefing._learn_once
    briefing._learn_once = lambda ctx: None
    st = {"sent": None, "learned": None, "tries": 0}
    ctx = Ctx()
    try:
        briefing._brief = lambda: "Good morning, sir. Brief."
        h, m = briefing._at(briefing.MORNING)
        for _ in range(3):                                   # the loop looks every 20 s within the minute
            briefing._tick(ctx, st, _at(h, m))
        briefing._tick(ctx, st, _at(h, m + 1))
        assert ctx.sent == ["Good morning, sir. Brief."]

        def broken():
            raise llm.LLMUnavailable("all busy")

        briefing._brief = broken
        briefing._tick(ctx, st, _at(h, m, day=18))
        assert ctx.sent[-1].startswith("Good morning, sir. My briefing failed today")
    finally:
        briefing._brief, briefing._learn_once = saved


def test_briefing_uses_enough_tool_calls():
    saved = llm.run
    seen = {}

    def fake_run(contents, **kw):
        seen.update(kw)
        return llm.Result("brief", [], "m")

    llm.run = fake_run
    try:
        assert briefing._brief() == "brief"
        assert seen["max_calls"] >= 20 and seen["tools"] is registry.TOOLS
    finally:
        llm.run = saved


def test_learning_tries_at_most_three_times_per_night():
    saved = briefing._learn_once
    tries = []

    def broken(ctx):
        tries.append(1)
        raise llm.LLMUnavailable("busy")

    briefing._learn_once = broken
    h, m = briefing._at(briefing.LEARN)
    st = {"sent": None, "learned": None, "tries": 0}
    briefing._tick(Ctx(), st, _at(h, m))
    assert not briefing.AUTO_MEMORY and not tries            # nothing is saved by itself unless he switches it on
    briefing.AUTO_MEMORY = True
    try:
        for i in range(10):
            briefing._tick(Ctx(), st, _at(h, m + i))
        assert len(tries) == 3
        briefing._tick(Ctx(), st, _at(h, m, day=18))
        assert len(tries) == 4                               # a new night tries again
    finally:
        briefing.AUTO_MEMORY = False
        briefing._learn_once = saved


def _archive(n, start=0):
    for i in range(start, start + n):
        storage.append_line("archive.jsonl", json.dumps({"t": "x", "u": "question %d" % i, "a": "answer"}))


def test_learning_saves_new_facts_and_tells_him():
    storage.write_text("archive.jsonl", "")
    storage.write_text("learn_offset.txt", "0")
    memory.clear()
    memory.add("Name is Alex")
    _archive(3)
    saved = llm.call
    llm.call = _fake_call("- Studies computer science\n- Name is Alex\nnoise line\n- Exam on 20 January")
    try:
        ctx = Ctx()
        briefing._learn_once(ctx)
        assert memory.lines() == ["Name is Alex", "Studies computer science", "Exam on 20 January"]
        assert "forget NUMBER" in ctx.sent[0] and "Studies computer science" in ctx.sent[0]
        assert "question 2" in llm.call.contents                # the new chats were shown to the model
        llm.call = _fake_call("NONE")
        ctx2 = Ctx()
        briefing._learn_once(ctx2)                              # nothing new since last night
        assert ctx2.sent == [] and len(memory.lines()) == 3
        assert storage.read_text("learn_offset.txt") == "3"
    finally:
        llm.call = saved
        memory.clear()


def test_learning_continues_after_the_archive_got_shorter():
    storage.write_text("archive.jsonl", "")
    storage.write_text("learn_offset.txt", "500")               # e.g. the archive was restored from a backup
    _archive(2)
    saved = llm.call
    llm.call = _fake_call("NONE")
    try:
        briefing._learn_once(Ctx())
        assert storage.read_text("learn_offset.txt") == "2"
        _archive(1, start=2)
        llm.call = _fake_call("- Likes tea")
        briefing._learn_once(Ctx())
        assert "question 2" in llm.call.contents and memory.lines() == ["Likes tea"]
    finally:
        llm.call = saved
        memory.clear()


# ================================================================ mail (fake Google API)
def _b64(s):
    import base64
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


MSGS = {
    "a1b2c3d4e5f60001": {"from": "Prof. Rossi <rossi@university.edu>", "subject": "Exam room changed", "snippet": "Room 7"},
    "a1b2c3d4e5f60002": {"from": "Google <no-reply@accounts.google.com>", "subject": "Security alert",
                         "snippet": "New sign-in"},
    "a1b2c3d4e5f60003": {"from": "Bank <info@bank.it>", "subject": "Hello", "snippet": "Your code is 123456"},
}


@pytest.fixture
def gmail():
    inbox = {"ids": ["a1b2c3d4e5f60001", "a1b2c3d4e5f60002", "a1b2c3d4e5f60003"], "expired": False}

    def fake_get(url, params=None):
        if inbox["expired"]:
            raise mail.AuthExpired("expired")
        if url.endswith("/messages"):
            return {"messages": [{"id": i} for i in inbox["ids"]]}
        if "/calendars/" in url:
            return {"items": [{"start": {"dateTime": "2026-12-17T10:00:00+01:00"}, "summary": "Lecture",
                               "location": "Aula 1"}, {"start": {"date": "2026-12-18"}, "summary": "Holiday"}]}
        mid = url.rsplit("/", 1)[1]
        m = MSGS[mid]
        headers = [{"name": "From", "value": m["from"]}, {"name": "Subject", "value": m["subject"]}]
        if params and params.get("format") == "full":
            return {"payload": {"headers": headers, "mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/html", "body": {"data": _b64("<p>Exam moved to <b>room 7</b></p><script>x</script>")}}]}}
        return {"payload": {"headers": headers}, "snippet": m["snippet"], "internalDate": str(int(time.time() * 1000))}

    saved = mail._get
    mail._get = fake_get
    storage.save(mail.STATE, {"seen": [], "init": False, "warned": False})
    yield inbox
    mail._get = saved


def test_mail_hides_security_and_code_mails(gmail):
    out = mail.check_mail()
    assert out.startswith(mail.UNTRUSTED)
    assert "Exam room changed" in out and "Security alert" not in out and "123456" not in out


def test_mail_read_strips_html_and_refuses_bad_ids(gmail):
    out = mail.read_mail("a1b2c3d4e5f60001")
    assert "Exam moved to room 7" in out and "<" not in out.split("Subject:")[1] and "script" not in out
    assert mail.read_mail("../../etc") == "That is not a valid message id."
    assert "will not display" in mail.read_mail("a1b2c3d4e5f60002")


def test_calendar_formats_events(gmail):
    out = mail.calendar_events(2)
    assert "Lecture @ Aula 1" in out and "2026-12-18 (all day) - Holiday" in out


def test_mail_alerts_new_mail_once_and_expiry_once(gmail):
    saved = mail.QUIET_UNTIL_HOUR
    mail.QUIET_UNTIL_HOUR = 0
    try:
        sent = []
        mail._poll(sent.append)                                 # first look: just records what is there
        assert sent == []
        gmail["ids"].append("a1b2c3d4e5f60009")
        MSGS["a1b2c3d4e5f60009"] = {"from": '"Ali" <ali@x.com>', "subject": "Dinner?", "snippet": "tonight"}
        mail._poll(sent.append)
        mail._poll(sent.append)
        assert sent == ["New mail:\n- Ali: Dinner?"]
        gmail["expired"] = True
        mail._poll(sent.append)
        mail._poll(sent.append)
        assert len(sent) == 2 and "expired" in sent[1]
        assert mail.check_mail() == mail.EXPIRED_MSG
    finally:
        mail.QUIET_UNTIL_HOUR = saved
        MSGS.pop("a1b2c3d4e5f60009", None)


# ================================================================ reminders and price alerts reach him
def test_reminder_is_sent_once_and_retried_if_whatsapp_is_down():
    storage.save(reminders.REM, [])
    past = (datetime.datetime.now(config.TZ) - datetime.timedelta(minutes=1)).isoformat()
    storage.save(reminders.REM, [{"id": 1, "when": past, "text": "water the plant", "sent": False},
                                 {"id": 2, "when": "garbage", "text": "broken entry", "sent": False}])
    down = Ctx(ok=False)
    reminders._tick(down)
    assert storage.load(reminders.REM, [])[0]["sent"] is False         # not lost while WhatsApp is down
    ctx = Ctx()
    reminders._tick(ctx)
    reminders._tick(ctx)
    assert ctx.sent == ["Reminder, sir: water the plant"]


def test_reminder_rejects_past_and_bad_times_and_text_ids():
    assert reminders.set_reminder("2020-01-01T10:00", "x").startswith("FAILED - not set")
    assert reminders.set_reminder("tomorrow 10", "x").startswith("Error")
    future = (datetime.datetime.now(config.TZ) + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    rid = int(reminders.set_reminder(future, "x").split()[1])
    assert reminders.cancel_reminder(str(rid)) .startswith("Reminder %d cancelled (" % rid)       # id given as text
    tid = int(reminders.add_task("y").split()[1])
    assert reminders.complete_task(float(tid)) .startswith("Task %d done (" % tid)


def test_price_alert_fires_once_and_is_retried_if_whatsapp_is_down():
    saved = market.quote
    market.quote = lambda s: {"symbol": "BTC", "price": 50000.0, "change": 1.0, "currency": "USD", "source": "BingX"}
    storage.save(market.ALERTS, [{"id": 1, "symbol": "BTC", "cond": "above", "value": 49000.0, "base": 45000.0,
                                  "done": False},
                                 {"id": 2, "symbol": "BTC", "cond": "below", "value": 40000.0, "base": 45000.0,
                                  "done": False},
                                 {"id": 3, "symbol": "BTC", "cond": "moves_percent", "value": 10, "base": 45000.0,
                                  "done": False}])
    try:
        market._check_alerts(Ctx(ok=False))
        assert not any(a["done"] for a in storage.load(market.ALERTS, []))
        ctx = Ctx()
        market._check_alerts(ctx)
        market._check_alerts(ctx)
        assert ctx.sent == [config.URGENT + "BTC is above 49,000 now, sir: 50,000.00 USD (+1.00% in 24h).",
                            config.URGENT + "BTC has moved 10 percent, sir: 50,000.00 USD (+1.00% in 24h)."]
        assert market._alert({"cond": "below", "value": 50500.5, "tr": True}, market.quote("btc")) == (
            config.URGENT + "BTC, 50.500,50 seviyesinin altına indi efendim: 50.000,00 USD (+1,00% 24 saatte).")
        assert market.remove_price_alert("2") == "Alert 2 removed."
    finally:
        market.quote = saved


# ================================================================ personal settings come from the settings file
def test_no_personal_defaults_and_city_setting_is_used():
    from jarvis.skills import weather
    assert config.OWNER_NAME == "the user" and config.CITY == "London" and config.BILL_DAY == 0
    asked = []

    def fake_get(url):
        asked.append(url)
        return {"results": []}

    saved = weather._get, config.CITY
    weather._get, config.CITY = fake_get, "Paris"
    try:
        weather.get_weather()
        weather.get_weather("  ")
        assert all(u.endswith("name=Paris") for u in asked) and len(asked) == 2
    finally:
        weather._get, config.CITY = saved


# ================================================================ dates: "today" in a web page is not today
def test_web_and_news_results_start_with_todays_date():
    from jarvis import prompt
    from jarvis.skills import news, web
    today = config.today_text()
    saved = web._tavily, news._fetch if hasattr(news, "_fetch") else None
    web._tavily = lambda q: "Galatasaray vs Alanyaspor today, 19 December"
    web._cache.clear()
    try:
        first = web.web_search("galatasaray next match")
        again = web.web_search("galatasaray next match")          # from the cache: date still added
        for out in (first, again):
            assert out.startswith("Today is %s." % today) and "relative to when they were written" in out
    finally:
        web._tavily = saved[0]
        web._cache.clear()
    assert "DATES:" in prompt.build() and "say 'today'" in prompt.build()


def test_security_mails_are_hidden_in_turkish_and_italian_too():
    for subject in ("Güvenlik uyarısı", "Doğrulama kodunuz", "Şifre sıfırlama", "Tek kullanımlık şifre",
                    "Avviso di sicurezza", "Il tuo codice di verifica", "Nuovo accesso al tuo conto",
                    "Security alert", "Your code is 123456"):
        assert mail.SENSITIVE.search(subject), subject
    for normal in ("Exam room changed", "Sınav tarihi değişti", "Cena stasera?", "EDISU borsa di studio"):
        assert not mail.SENSITIVE.search(normal), normal


def test_bank_withdrawal_is_sent_at_once_even_at_night(gmail, monkeypatch):
    sent = []
    mail._poll(sent.append)                                     # first look
    MSGS["a1b2c3d4e5f60010"] = {"from": "UniCredit - Prelievo Smart <no-reply@unicredit.eu>",
                                "subject": "Prelievo Smart - operazione di prelievo contante n. 1",
                                "snippet": "Gentile Cliente, trova in allegato il riepilogo dell&#39;operazione. "
                                           "PRELIEVO SMART DEL 01/02/2026 presso ATM n. 1234 - MILANO - VIA "
                                           "DELL&#39;ESEMPIO, 1 Cordiali Saluti UniCredit"}
    MSGS["a1b2c3d4e5f60011"] = {"from": "UniCredit S.p.A. <mail@news.unicredit.it>", "subject": "Le feste",
                                "snippet": "storie"}
    MSGS["a1b2c3d4e5f60012"] = {"from": '"Ali" <ali@x.com>', "subject": "Dinner?", "snippet": "tonight"}
    gmail["ids"] += ["a1b2c3d4e5f60010", "a1b2c3d4e5f60011", "a1b2c3d4e5f60012"]
    saved = mail.QUIET_UNTIL_HOUR
    try:
        mail.QUIET_UNTIL_HOUR = 25                              # night: only the bank mail goes out
        mail._poll(sent.append)
        mail._poll(sent.append)
        assert sent == [config.URGENT + "UniCredit: cash withdrawal on 01/02/2026 at the ATM in MILANO - VIA DELL'ESEMPIO, 1. "
                        "If this was not you, block the card in the UniCredit app now, sir."]
        mail.QUIET_UNTIL_HOUR = 0                               # morning: the rest, the withdrawal not again
        mail._poll(sent.append)
        mail._poll(sent.append)
        assert len(sent) == 2 and "Ali: Dinner?" in sent[1] and "Prelievo" not in sent[1]
        MSGS["a1b2c3d4e5f60013"] = dict(MSGS["a1b2c3d4e5f60010"], snippet="no details")   # daytime: once only
        gmail["ids"].append("a1b2c3d4e5f60013")
        mail._poll(sent.append)
        mail._poll(sent.append)
        assert len(sent) == 3 and sent[2].startswith(config.URGENT + 'UniCredit: "Prelievo Smart')
    finally:
        mail.QUIET_UNTIL_HOUR = saved
        for k in ("a1b2c3d4e5f60010", "a1b2c3d4e5f60011", "a1b2c3d4e5f60012", "a1b2c3d4e5f60013"):
            MSGS.pop(k, None)


def test_every_close_is_marked_urgent():
    r = {"symbol": "BTC-USDT", "side": "long", "entry": 100.0, "exit": 90.0, "move": -10.0, "net": -5.0,
         "roe": -50.0, "known": True, "fee": -0.1, "fund": 0.0}
    assert bingx._close_text(dict(r, how="stop loss"), 10.0).startswith(config.URGENT)
    assert bingx._close_text(dict(r, how="liquidated"), None).startswith(config.URGENT)
    assert bingx._close_text(dict(r, how="take profit"), 10.0).startswith(config.URGENT)


def test_a_made_up_stop_loss_never_reaches_him():
    """19 Dec: the model said "you opened it with a stop loss at 45,000, as we discussed" while BingX showed none."""
    registry.load()
    lie = ("You opened a 5x long on BTC at 45,808 with a stop loss at 45,000 and a take profit at 47,400, exactly "
           "as we discussed.")
    assert brain._violation("but i already opened the position", lie, ["get_crypto_price"])[0] == "claim"
    assert brain._violation("but i already opened the position", lie, ["bingx_trade_status"]) is None
    plan = "Direction: Long on a minor pullback.\nStop Loss: 45,000 USDT (1.75% away)\nLeverage: 5.0x"
    assert brain._violation("give me a plan", plan, ["bingx_market"]) is None       # a proposal is not a claim


def test_a_question_spoken_on_the_laptop_says_so_to_the_model(monkeypatch):
    """24 Dec: asked by voice on the PC, the model answered "we are talking on WhatsApp"."""
    seen = []

    def fake(contents, deep, spoken_to):
        seen.append(" ".join(getattr(p, "text", "") or "" for p in contents[-1].parts))
        return llm.Result("Sure, sir.", [], "fake")
    monkeypatch.setattr(brain, "_generate", fake)
    assert brain.ask("what can you see", store=False, via="pc-voice") == "Sure, sir."
    assert brain.ask("what can you see", store=False) == "Sure, sir."
    assert brain.PC_NOTE in seen[0] and brain.PC_NOTE not in seen[1]


def test_every_whatsapp_alert_also_goes_to_the_laptop(monkeypatch):
    """24 Dec: alerts should pop up on the PC too; a laptop that is off must not break WhatsApp."""
    from jarvis import notify
    sent = []
    monkeypatch.setattr(notify, "to_pc", lambda text: sent.append(text))
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda *a, **k: type("R", (), {"read": lambda s: b"{}"})())
    assert notify.whatsapp("New mail: Ali: dinner?") is True
    assert sent == ["New mail: Ali: dinner?"]


def test_the_laptop_push_never_raises_when_the_pc_is_off():
    from jarvis import notify
    t = notify.to_pc("hello")             # no token file and nothing listening in tests
    t.join(10)
    assert not t.is_alive()


@pytest.mark.parametrize("text, reply, read, does", [
    # 1 Jan: "Add a task: buy batteries" went on the shopping list, the open tasks had been read before, and he was told this
    ("add a task: buy batteries", "It has been added to your task list, sir.", "list_tasks", "add_task"),
    ("add a task: buy batteries", "I've added that to your tasks.", "list_tasks", "add_task"),
    ("görevlerime ekle: pil al", "Görevlerinize ekledim efendim.", "list_tasks", "add_task"),
    ("remind me at nine", "Done, sir. I have set a reminder for nine.", "list_reminders", "set_reminder"),
    ("9 da hatırlat", "Hatırlatıcıyı saat dokuza kurdum efendim.", "list_reminders", "set_reminder"),
    ("btc 90k olunca haber ver", "Alarmı 90 bine kurdum efendim.", "get_crypto_price", "set_price_alert"),
    ("put my exam in", "I've put the exam in for Friday, sir.", "upcoming_dates", "add_date"),
    ("we need milk", "Added milk to your shopping list, sir.", "shopping_list", "need_to_buy")])
def test_looking_is_not_doing(text, reply, read, does):
    registry.load()
    assert brain._violation(text, reply, [read])[0] == "claim"
    assert brain._violation(text, reply, [read, does]) is None


@pytest.mark.parametrize("reply, read", [
    ("You have three open tasks, sir: laundry, the library card and the essay.", "list_tasks"),
    ("You put that on your task list yesterday, sir; I added it at six.", "list_tasks"),
    ("Your reminder for nine is still set, sir.", "list_reminders"),
    ("O hatırlatıcıyı dün kurdum efendim, yarın dokuzda.", "list_reminders"),
    ("Milk and bread are on your shopping list, sir.", "shopping_list"),
    ("Your next exam is on Friday, sir, and you have not put it off so far.", "upcoming_dates")])
def test_telling_what_is_there_is_no_deed(reply, read):
    registry.load()
    assert brain._violation("what is there?", reply, [read]) is None
