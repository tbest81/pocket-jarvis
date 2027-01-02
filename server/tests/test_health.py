"""The self-check: each problem is told once (and again only after hours), 'fixed' when it goes away, silence
while all is well, an evening summary only if tools crashed, and "health?" answered without the model."""
import datetime
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, events, registry, storage  # noqa: E402
from jarvis.skills import autotrade, bingx, health, market  # noqa: E402


class Ctx:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def notify(self, text):
        if not self.ok:
            return False
        self.sent.append(text)
        return True


@pytest.fixture
def clean():
    registry.load()
    saved = dict(market._board), bingx._creds, bingx.status, health._started, set(health._expected_jobs)
    events.clear()
    market._board["crypto_t"] = time.time()
    bingx._creds = lambda: (None, None)
    health._started = time.time() - 3600
    health._expected_jobs.clear()
    health.JOBS_SAVED, health.JOBS = health.JOBS, ()      # the test process runs no background jobs
    reboot, health.REBOOT = health.REBOOT, os.devnull + "/none"          # 1 Jan: the real server waited for one, and a test failed on it
    yield
    health.REBOOT = reboot
    market._board.clear()
    market._board.update(saved[0])
    bingx._creds, bingx.status, health._started = saved[1], saved[2], saved[3]
    health._expected_jobs.clear()
    health._expected_jobs.update(saved[4])
    health.JOBS = health.JOBS_SAVED
    events.clear()


def test_an_update_waits_for_a_reboot(clean, tmp_path):
    assert "reboot" not in health.problems() and "reboot" not in health.server_status()
    (tmp_path / "reboot-required").write_text("*** System restart required ***")
    health.REBOOT = str(tmp_path / "reboot-required")
    assert "needs a reboot" in health.problems()["reboot"] and "A reboot is needed" in health.server_status()


def _st():
    return {"told": {}, "digest": None}


NOON = datetime.datetime(2026, 12, 17, 12, 0, tzinfo=config.TZ).timestamp()


def test_a_damaged_file_is_kept_and_he_is_told(clean):
    """The copies he holds stand in such a file: beginning anew without a word would mean that nobody closes them."""
    with open(config.data_path("some.json"), "w") as f:
        f.write('{"held": {"ARC-USDT|sho')
    assert storage.load("some.json", {}) == {} and storage.load("other.json", 5) == 5
    with open(config.data_path("some.json.broken")) as f:
        assert f.read().startswith('{"held"')
    ctx = Ctx()
    health._step(ctx, _st(), NOON)
    assert [t for t in ctx.sent if "some.json was damaged" in t and "some.json.broken" in t] and "other" not in str(ctx.sent)
    os.remove(config.data_path("some.json.broken"))
    ctx.sent.clear()
    health._step(ctx, {"told": {"file": NOON}, "digest": None}, NOON)
    assert not any("Fixed" in t for t in ctx.sent)                              # what stood in it is lost all the same


def test_a_lost_trading_state_is_told_after_another_restart_too(clean):
    """What was noted of a damaged file is gone with the process, the file put aside is not. Nobody told him that the copying was off."""
    path = config.data_path("autotrade.json.broken")
    open(path, "w").close()
    try:
        assert "switched OFF" in health.problems()["file"] and "trade canlı" in health.problems()["file"]
    finally:
        os.remove(path)


def test_a_disk_that_takes_nothing_is_found(clean, monkeypatch):
    real = open

    def readonly(path, mode="r", *a, **k):
        if "w" in mode:
            raise OSError(30, "Read-only file system")
        return real(path, mode, *a, **k)
    monkeypatch.setattr("builtins.open", readonly)
    assert "Read-only" in health._check_files()["write"]


def test_an_expired_key_is_not_called_fixed_because_nobody_asked(clean):
    events.record("bug", "Gemini rejected the request: 400 API key expired")
    with events._lock:
        events._events[-1] = (time.time() - 3600, *events._events[-1][1:])
    assert "API key expired" in health._check_bugs()["bug"]
    events.ok("model")
    assert not health._check_bugs()


def test_messages_that_whatsapp_refuses_are_told_outside(clean, monkeypatch):
    sent = []
    monkeypatch.setattr(health, "_whatsapp_up", lambda: True)
    monkeypatch.setattr(health, "_signal", lambda why: sent.append(why) or "")
    now = time.time()
    monkeypatch.setattr(health, "_watch", dict(health._watch, checked=now))
    for failing in ([0.0, 0.0], [now - 900, now - 890], [now - 900, now]):       # never, once a while ago, for a quarter of an hour now
        monkeypatch.setattr(health.notify, "_failing", failing)
        health._beat(now)
    assert [bool(why) for why in sent] == [False, False, True]


def test_silent_when_all_is_well(clean):
    ctx = Ctx()
    st = _st()
    for i in range(5):
        health._step(ctx, st, NOON + i * 300)
    server = [t for t in ctx.sent if "disk" in t or "memory" in t or "reboot" in t]
    assert ctx.sent == server                           # only real server issues of this machine, if any


def test_prices_stop_told_once_then_fixed(clean):
    ctx = Ctx()
    st = _st()
    market._board["crypto_t"] = time.time() - 600
    health._step(ctx, st, NOON)
    health._step(ctx, st, NOON + 300)
    health._step(ctx, st, NOON + 600)
    warn = [t for t in ctx.sent if "live prices" in t]
    assert len(warn) == 1 and "10 min" in warn[0]
    market._board["crypto_t"] = time.time()
    health._step(ctx, st, NOON + 900)
    health._step(ctx, st, NOON + 1200)
    assert len([t for t in ctx.sent if t.startswith("Fixed, sir") and "prices" in t]) == 1


def test_problem_repeated_after_six_hours(clean):
    ctx = Ctx()
    st = _st()
    market._board["crypto_t"] = time.time() - 600
    health._step(ctx, st, NOON)
    health._step(ctx, st, NOON + 5 * 3600)
    health._step(ctx, st, NOON + 6 * 3600 + 60)
    assert len([t for t in ctx.sent if "live prices" in t]) == 2


def test_warning_retried_if_whatsapp_was_down(clean):
    market._board["crypto_t"] = time.time() - 600
    st = _st()
    health._step(Ctx(ok=False), st, NOON)
    ctx = Ctx()
    health._step(ctx, st, NOON + 300)
    assert any("live prices" in t for t in ctx.sent)


def test_stopped_background_job_is_found(clean):
    health.JOBS = ("hb_test_job",)
    stop = threading.Event()
    t = threading.Thread(target=stop.wait, name="hb_test_job", daemon=True)
    t.start()
    assert "jobs" not in health.problems()                # remembered as expected at the first check
    stop.set()
    t.join()
    assert "hb_test_job" in health.problems()["jobs"]


def test_bingx_unreadable(clean):
    bingx._creds = lambda: ("k", "s")
    bingx.status = lambda: None
    assert "BingX" in health.problems()["bingx"]
    bingx.status = lambda: {"equity": 1}
    assert "bingx" not in health.problems()


def test_a_trading_key_that_is_no_longer_taken_is_found_before_the_next_trade(clean, monkeypatch):
    refused = autotrade.BingXError(100413, "Incorrect apiKey")
    answer, asked = [refused], []

    def call(method, path, params):
        asked.append((method, path))
        if isinstance(answer[0], Exception):
            raise answer[0]
        return answer[0]
    monkeypatch.setattr(autotrade, "_call_once", call)
    monkeypatch.setattr(autotrade.time, "sleep", lambda s: None)
    monkeypatch.setattr(health, "_refusals", [0])
    storage.save(autotrade.STATE, {"mode": "off"})
    assert health.problems() == {} and asked == []                             # nothing depends on it now
    storage.save(autotrade.STATE, {"mode": "live"})
    assert "orders" not in health.problems()                                   # once can be BingX having a bad moment
    assert "Incorrect apiKey" in health.problems()["orders"] and set(asked) == {("GET", "/openApi/swap/v1/positionSide/dual")}
    answer[0] = {"dualSidePosition": "true"}
    assert "orders" not in health.problems()
    answer[0] = OSError("no connection")                                       # that is no answer about the key
    assert "orders" not in health.problems() and "orders" not in health.problems()
    answer[0] = refused
    monkeypatch.setattr(bingx, "busy_for", lambda: 60.0)                       # asked too often: that is told elsewhere
    assert "orders" not in health.problems() and "orders" not in health.problems()


def test_model_outage_needs_three_failures_and_clears_on_success(clean):
    for _ in range(5):
        events.record("model", "busy")
    assert "model" not in health.problems()                                    # a busy minute is no outage (2 Jan)
    with events._lock:
        events._events[0] = (time.time() - 1000, *events._events[0][1:])
    assert "5 times" in health.problems()["model"]
    time.sleep(0.01)
    events.ok("model")
    assert "model" not in health.problems()


def test_rejected_request_is_a_bug_alarm(clean):
    events.record("bug", "Gemini rejected the request: duplicate function name web_search")
    assert "duplicate function name" in health.problems()["bug"]


def test_a_crashing_check_is_reported_not_fatal(clean):
    saved = health.CHECKS

    def broken():
        raise OSError("no /proc")

    health.CHECKS = [broken]
    try:
        assert "failed" in list(health.problems().values())[0]
    finally:
        health.CHECKS = saved


def test_evening_digest_only_with_tool_errors(clean):
    evening = datetime.datetime(2026, 12, 17, 21, 31, tzinfo=config.TZ).timestamp()
    ctx = Ctx()
    st = _st()
    health._step(ctx, st, evening)
    assert not any("Daily check" in t for t in ctx.sent)
    events.record("tool", "get_weather: timed out")
    events.record("tool", "get_weather: timed out again")
    events.record("tool", "web_search: 429")
    st2 = _st()
    health._step(ctx, st2, evening)
    health._step(ctx, st2, evening + 300)               # once per day
    digest = [t for t in ctx.sent if "Daily check" in t]
    assert len(digest) == 1 and "get_weather: 2 times (last: timed out again)" in digest[0]
    assert "web_search: 1 time (last: 429)" in digest[0]


def test_tool_crash_is_recorded(clean):
    def flaky_tool() -> str:
        """test"""
        raise ValueError("boom")

    out = registry._timed(flaky_tool)()
    assert out.startswith("TOOL FAILED") and events.since(60, "tool")[-1][2] == "flaky_tool: boom"


def test_health_command_answers_without_the_model(clean):
    reply = brain.ask("health?", store=False)
    assert reply.startswith("Jarvis health, sir") and "Server:" in reply and "Last 24 h" in reply
    assert brain.ask("sağlık", store=False).startswith("Jarvis health")


def test_a_dead_telegram_reader_is_reported(clean, monkeypatch):
    """Nothing told him when the traders' posts were no longer read: a close would have been missed in silence."""
    from jarvis.skills import telegram_watch as tw
    monkeypatch.setattr(tw, "_info", {"state": "bağlantı sorunu", "seen": time.time() - 1500, "told": False})
    assert "telegram" not in health.problems()                    # no login: he does not use it
    monkeypatch.setattr(tw, "_login", lambda: {"session": "x", "chats": [1]})
    assert "for 25 min (bağlantı sorunu)" in health.problems()["telegram"]
    tw._info["seen"] = time.time() - 5
    assert "telegram" not in health.problems()
    tw._info["seen"], health._started = 0.0, time.time() - 60     # just started
    assert "telegram" not in health.problems()
    assert {"telegram", "autotrade"} <= set(health.JOBS_SAVED)


# ---------------------------------------------------------------- the signal to the outside watcher
@pytest.fixture
def watcher(clean, monkeypatch):
    """A local server plays both the watcher (/ping...) and the WhatsApp bridge (/media)."""
    import http.server
    import types
    w = types.SimpleNamespace(got=[], wa=400, code=200, body="OK")

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            media = self.path == "/media"
            if not media:
                w.got.append((self.path, data))
            self.send_response(w.wa if media else w.code)
            self.end_headers()
            self.wfile.write(b"" if media else w.body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_port
    real = health.urllib.request.Request
    monkeypatch.setattr(config, "WHATSAPP_PUSH", base)
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://watch.test/ping")
    monkeypatch.setattr(health.urllib.request, "Request",
                        lambda url, **k: real(url.replace("https://watch.test", base), **k))
    monkeypatch.setattr(health, "_watch", {"checked": NOON, "wa": NOON, "ok": 0.0, "error": ""})
    monkeypatch.setattr(health.notify, "_failing", [0.0, 0.0])                # what an earlier test could not send
    yield w
    srv.shutdown()
    srv.server_close()


def test_signal_while_all_is_well(watcher):
    health._beat(NOON)
    assert watcher.got == [("/ping", "")] and health._watch["ok"] == NOON and health._watch["error"] == ""


def test_whatsapp_cut_off_is_a_fail_only_after_ten_minutes(watcher):
    watcher.wa = 503
    health._beat(NOON + 590)
    assert watcher.got[-1] == ("/ping", "")
    health._beat(NOON + 610)
    assert watcher.got[-1][0] == "/ping/fail" and "WhatsApp is not connected" in watcher.got[-1][1]
    watcher.wa = 400
    health._beat(NOON + 730)
    assert watcher.got[-1] == ("/ping", "")


def test_a_bridge_that_does_not_run_counts_as_cut_off(watcher, monkeypatch):
    assert health._whatsapp_up()
    monkeypatch.setattr(config, "WHATSAPP_PUSH", "http://127.0.0.1:1")
    assert not health._whatsapp_up()


def test_a_stuck_self_check_is_a_fail(watcher):
    health._beat(NOON + 1100)
    assert watcher.got[-1] == ("/ping", "")
    health._beat(NOON + 1210)
    assert watcher.got[-1][0] == "/ping/fail" and "self-check is stuck" in watcher.got[-1][1]


def test_a_signal_that_is_not_taken_is_told_after_half_an_hour(watcher):
    now = time.time()
    health._watch.update(ok=now - 600)
    for code, body, word in ((200, "OK (not found)", "does not know the address"), (500, "", "HTTP 500")):
        watcher.code, watcher.body = code, body
        health._beat(now)
        assert word in health._watch["error"] and health._watch["ok"] == now - 600
        assert "watch" not in health.problems()
        assert word in health.report()                             # "health?" shows it at once
    health._watch["ok"] = now - 1900
    assert "although I am not" in health.problems()["watch"]
    watcher.code, watcher.body = 200, "OK"
    health._beat(time.time())
    assert "watch" not in health.problems() and "on, last signal 0 min ago" in health.report()


def test_the_address_is_never_logged_and_must_be_https(watcher, monkeypatch, capsys):
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://127.0.0.1:1/secret-address")
    health._beat(NOON)
    assert health._watch["error"] and "secret-address" not in capsys.readouterr().out + health._watch["error"]
    monkeypatch.setattr(config, "HEARTBEAT_URL", "http://watch.test/ping")
    health._beat(NOON)
    assert "https" in health._watch["error"] and watcher.got == []


def test_heartbeat_runs_only_with_an_address_and_not_right_at_the_start(clean, monkeypatch):
    names, slept = [], []

    class T:
        def __init__(self, target, name, **k):
            names.append(name)

        def start(self):
            pass

    monkeypatch.setattr(health.threading, "Thread", T)
    monkeypatch.setattr(health, "_watch", dict(health._watch))
    health.start(Ctx())
    assert names == ["health"] and "not set up" in health.report()
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://watch.test/ping")
    health.start(Ctx())
    assert "heartbeat" in names and "2 min after the start" in health.report()
    assert time.time() - health._watch["wa"] < 5 and time.time() - health._watch["checked"] < 5

    class Stop(BaseException):
        pass

    def sleep(s):
        slept.append(s)
        if len(slept) == 2:
            raise Stop

    beats = []
    monkeypatch.setattr(health.time, "sleep", sleep)
    monkeypatch.setattr(health, "_beat", lambda now: beats.append(len(slept)))
    with pytest.raises(Stop):
        health._beat_loop()
    assert slept == [120, 120] and beats == [1]                    # waited first, then one signal


def test_every_round_of_the_self_check_is_noted(clean, monkeypatch):
    """Also a round that failed: the loop itself still runs."""
    class Stop(BaseException):
        pass

    n = []

    def sleep(s):
        n.append(s)
        if len(n) == 2:
            raise Stop

    monkeypatch.setattr(health, "_watch", dict(health._watch, checked=0.0))
    monkeypatch.setattr(health.time, "sleep", sleep)
    monkeypatch.setattr(health, "_step", lambda *a: 1 / 0)
    with pytest.raises(Stop):
        health._loop(Ctx())
    assert time.time() - health._watch["checked"] < 5
