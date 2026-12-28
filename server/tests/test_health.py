"""The self-check: each problem is told once (and again only after hours), 'fixed' when it goes away, silence
while all is well, an evening summary only if tools crashed, and "health?" answered without the model."""
import datetime
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, config, events, registry  # noqa: E402
from jarvis.skills import bingx, health, market  # noqa: E402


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
    yield
    market._board.clear()
    market._board.update(saved[0])
    bingx._creds, bingx.status, health._started = saved[1], saved[2], saved[3]
    health._expected_jobs.clear()
    health._expected_jobs.update(saved[4])
    health.JOBS = health.JOBS_SAVED
    events.clear()


def _st():
    return {"told": {}, "digest": None}


NOON = datetime.datetime(2026, 12, 17, 12, 0, tzinfo=config.TZ).timestamp()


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


def test_model_outage_needs_three_failures_and_clears_on_success(clean):
    events.record("model", "busy")
    events.record("model", "busy")
    assert "model" not in health.problems()
    events.record("model", "busy")
    assert "3 times" in health.problems()["model"]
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
