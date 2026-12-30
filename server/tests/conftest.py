"""Loaded by pytest before any test file: every test run uses empty temporary folders for data and secrets,
so tests can never read real keys or change real data, whichever test file is imported first."""
import os
import socket
import tempfile

os.environ["JARVIS_DATA"] = tempfile.mkdtemp(prefix="jarvis-test-data-")
os.environ["JARVIS_SECRETS"] = tempfile.mkdtemp(prefix="jarvis-test-secrets-")
os.environ["JARVIS_TRADERS"] = "Alfa=alfa;Beta=beta"
os.environ.pop("GEMINI_API_KEY", None)
os.environ["JARVIS_HEARTBEAT_URL"] = ""          # a test run must never look like the real server's sign of life

for name in [k for k in os.environ if k.lower().endswith("_proxy")]:
    del os.environ[name]                         # a proxy would hide from no_internet() who is asked

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """A test must give the same result where BingX can be reached and where it cannot. On 29 Dec one asked for the real price of ETH: it
    passed on the computer it was written on and failed on the server. Now a test that asks anybody outside fails everywhere."""
    asked, find = [], socket.getaddrinfo

    def look_up(host, *a, **k):
        if host in (None, "", "localhost", "::1") or str(host).startswith("127."):
            return find(host, *a, **k)
        asked.append(host)
        raise OSError("no internet in the tests: %s" % host)
    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    yield asked
    assert not asked, "this test asked the real internet: %s" % asked


@pytest.fixture(autouse=True)
def quiet_comments(monkeypatch, request):
    """The comment on a new trade comes from a thread of its own; only the tests about it (marked "comments") have it."""
    if "comments" not in request.fixturenames:
        from jarvis.skills import copytrade
        monkeypatch.setattr(copytrade, "_talk", lambda fresh, notify: None)


@pytest.fixture(autouse=True)
def no_slow_models():
    """Which model was slow in one test must not change the order in the next."""
    from jarvis import llm
    llm._slow.clear()


@pytest.fixture(autouse=True)
def fresh_bingx():
    """What bingx.py remembers between two looks must not travel from one test to the next."""
    from jarvis.skills import bingx
    bingx._busy[0], bingx._status_cache["t"], bingx._status_cache["v"] = 0.0, 0.0, None
    for kept in (bingx._last, bingx._levels, bingx._refused, bingx._asked):
        kept.clear()
    yield


@pytest.fixture(autouse=True)
def fresh_autotrade():
    """Nor what autotrade.py remembers of BingX's answers, nor the trades of the test before."""
    from jarvis import config
    from jarvis.skills import autotrade, copytrade, telegram_watch
    for name in (autotrade.STATE, copytrade.STATE, copytrade.DIARY, telegram_watch.POSTS):
        if os.path.exists(config.data_path(name)):
            os.remove(config.data_path(name))
    for kept in (autotrade._missing, autotrade._bare, autotrade._stops, autotrade._fitted, autotrade._tried, autotrade._by_me):
        kept.clear()
    autotrade._dual[:] = [None, 0.0]
    telegram_watch._info.update(state="kurulu değil", seen=0.0, told=False)
    yield
