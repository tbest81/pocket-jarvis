"""A model whose quota ran out is skipped for a while; one slow model step gives up after MODEL_WAIT seconds
instead of making him wait for the whole deadline."""
import json
import os
import socket
import struct
import sys
import threading
import time
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import config, llm  # noqa: E402


class Models:
    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, []

    def generate_content(self, model, contents, config=None):
        self.calls.append(model)
        b = self.behaviour[model]
        if isinstance(b, Exception):
            raise b
        time.sleep(b)
        return pytypes.SimpleNamespace(text="answer from " + model, function_calls=None, candidates=[])


@pytest.fixture
def fake():
    saved = llm._client, dict(llm._resting), config.QUOTA_REST, config.MODEL_WAIT
    for kept in (llm._resting, llm._rests, llm._asked_at, llm._slow, llm._told):
        kept.clear()

    def use(behaviour):
        m = Models(behaviour)
        llm._client = pytypes.SimpleNamespace(models=m)
        return m

    yield use
    llm._client = saved[0]
    for kept in (llm._resting, llm._rests, llm._asked_at, llm._slow, llm._told):
        kept.clear()
    llm._resting.update(saved[1])
    config.QUOTA_REST, config.MODEL_WAIT = saved[2], saved[3]


QUOTA = RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota")


def ask(models=("a", "b")):
    return llm.run(["hi"], models=list(models), deadline_s=10, system="s", tools=[]).text


def test_model_with_used_up_quota_is_skipped(fake):
    m = fake({"a": QUOTA, "b": 0})
    assert ask() == "answer from b"
    assert ask() == "answer from b"
    assert m.calls == ["a", "b", "b"]                      # a is not asked again while resting


def test_resting_model_comes_back_later(fake):
    config.QUOTA_REST = 0.2
    m = fake({"a": QUOTA, "b": 0})
    ask()
    time.sleep(0.3)
    m.behaviour["a"] = 0
    assert ask() == "answer from a"


def test_busy_503_does_not_rest_the_model(fake):
    m = fake({"a": RuntimeError("503 UNAVAILABLE high demand"), "b": 0})
    ask()
    ask()
    assert m.calls == ["a", "b", "a", "b"]


def test_all_models_resting_still_tries_them(fake):
    m = fake({"a": QUOTA, "b": QUOTA})
    for _ in range(2):
        with pytest.raises(llm.LLMUnavailable):
            ask()
    assert m.calls.count("a") == 2                         # never left with nothing to ask


def limit(per, delay):
    """As Google writes it (the library puts the whole answer into the error)."""
    return RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota. Please retry in "
                        "%ss.', "
                        "'details': [{'violations': [{'quotaId': 'GenerateRequestsPer%sPerProjectPerModel-FreeTier'}]}, "
                        "{'retryDelay': '%ss'}]}}" % (delay, per, delay))


@pytest.mark.parametrize("msg, times, secs", [
    (str(limit("Minute", 23)), 0, 24), (str(limit("Minute", "0.4")), 0, 3), (str(limit("Day", 23)), 0, 600),
            ("429 Please retry in 1m5.5s", 0, 66.5),
    ("429 RESOURCE_EXHAUSTED", 0, 60), ("429 RESOURCE_EXHAUSTED", 2, 240), ("429 RESOURCE_EXHAUSTED", 99, 600)])
def test_how_long_a_model_rests(msg, times, secs):
    """2 Jan: the limit of a minute put both small models aside for ten, and he heard "Google is not answering" for five."""
    assert llm._how_long(msg, times) == secs


def test_the_limit_of_a_minute_is_waited_for(fake, monkeypatch):
    monkeypatch.setattr(llm, "_how_long", lambda msg, times: 0.3)
    m = fake({"a": limit("Minute", 1), "b": limit("Minute", 1)})
    with pytest.raises(llm.LLMUnavailable) as e:                                 # whoever does not wait is told for how long
        llm.run(["hi"], models=["a", "b"], deadline_s=10, system="s", tools=[])
    assert 0 < e.value.again <= 0.3
    slept = []

    def sleep(s, real=time.sleep):
        slept.append(s)
        m.behaviour.update(a=0)
        real(s)
    monkeypatch.setattr(llm.time, "sleep", lambda s: sleep(s) if s else None)
    assert llm.run(["hi"], models=["a", "b"], deadline_s=10, system="s", tools=[], patience=5).text == "answer from a" and len(slept) == 1


def test_the_limit_of_the_day_is_not_waited_for(fake):
    fake({"a": limit("Day", 20), "b": limit("Day", 20)})
    t0 = time.monotonic()
    with pytest.raises(llm.LLMUnavailable) as e:
        llm.run(["hi"], models=["a", "b"], deadline_s=10, system="s", tools=[], patience=40)
    assert e.value.again == 0 and time.monotonic() - t0 < 1


def test_a_model_whose_minute_is_over_joins_while_another_hangs(fake):
    m = fake({"a": 0, "b": 3})
    llm._resting["a"] = time.monotonic() + 0.4
    t0 = time.monotonic()
    assert llm.run(["hi"], models=["a", "b"], deadline_s=10, system="s", tools=[], hedge_after=0.1).text == "answer from a"
    assert m.calls == ["b", "a"] and 0.3 < time.monotonic() - t0 < 1.5


def test_the_questions_of_a_minute_are_shared_out(fake):
    m = fake({"a-lite": 0, "b-lite": 0})
    for _ in range(llm.A_MINUTE + 3):
        llm.run(["hi"], models=llm.quick(["a-lite", "b-lite"]), deadline_s=10, system="s", tools=[])
    assert m.calls == ["a-lite"] * llm.A_MINUTE + ["b-lite"] * 3


def test_slow_step_gives_up_after_model_wait(fake):
    config.MODEL_WAIT = 0.5
    fake({"a": 3, "b": 3})
    t0 = time.monotonic()
    with pytest.raises(llm.LLMUnavailable):
        llm.run(["hi"], models=["a", "b"], deadline_s=10, system="s", tools=[], hedge_after=0.1)
    assert time.monotonic() - t0 < 1.5                     # not the 10 s deadline


def test_a_request_that_is_never_answered_gives_its_thread_back(monkeypatch):
    """The library itself waits for ever: every lost connection would have taken one of our threads until the next restart."""
    silent = socket.create_server(("127.0.0.1", 0))           # takes the connection and says nothing
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:%d" % silent.getsockname()[1])
    monkeypatch.setenv("GEMINI_API_KEY", "none")
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(llm, "HANG", 0.5)
    t0 = time.monotonic()
    with silent, pytest.raises(Exception) as e:
        llm.client().models.generate_content(model="a", contents="hi")
    assert 0.3 < time.monotonic() - t0 < 5 and any(t in repr(e.value) for t in llm.TRANSIENT)      # and the next model is asked


GOOD = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}, "finishReason": "STOP"}]}).encode()


def _page(code, body, length=None):
    return b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (
        code, length or len(body), body)


def _error(code, status):
    return _page(code, json.dumps({"error": {"code": code, "message": "no", "status": status}}).encode())


@pytest.mark.parametrize("sent, taken", [
    (b"", "b"), ("reset", "b"), (_page(200, GOOD[:40], len(GOOD)), "b"), (_page(200, b"<html>busy</html>"), "b"),
    (_page(520, b"error"), "b"), (_error(499, "CANCELLED"), "b"), (_error(503, "UNAVAILABLE"), "b"),
    (_error(429, "RESOURCE_EXHAUSTED"), "b"), (_page(200, GOOD), "a"),
    (_error(400, "INVALID_ARGUMENT"), None), (_error(403, "PERMISSION_DENIED"), None)])
def test_a_broken_connection_is_not_a_broken_request(monkeypatch, sent, taken):
    """The library itself against a server on this machine that hangs up on model "a". Until 30 Dec that counted as a mistake in the
    request: nobody else was asked, and a trader's post that was being read just then was passed over."""
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                c = server.accept()[0]
            except OSError:
                return
            asked = c.recv(1 << 20)
            if b"/a:" not in asked.split(b"\r\n")[0]:
                c.sendall(_page(200, GOOD))
            elif sent == "reset":
                c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            else:
                c.sendall(sent)
            c.close()
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:%d" % server.getsockname()[1])
    monkeypatch.setenv("GEMINI_API_KEY", "none")
    monkeypatch.setattr(llm, "_client", None)
    monkeypatch.setattr(llm, "_resting", {})
    with server:
        if taken is None:
            with pytest.raises(llm.LLMBadRequest):
                llm.race("hi", models=["a", "b"], deadline_s=5)
        else:
            resp, model = llm.race("hi", models=["a", "b"], deadline_s=5)
            assert (model, llm.text_of(resp)) == (taken, "ok")


def test_nobody_there_is_not_a_broken_request_either(monkeypatch):
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("GEMINI_API_KEY", "none")
    monkeypatch.setattr(llm, "_client", None)
    with pytest.raises(llm.LLMUnavailable):                                    # "try again later", not "something in my set-up is broken"
        llm.race("hi", models=["a", "b"], deadline_s=5)
    assert llm._rejected(TypeError("a tool nobody can describe"))


def test_a_small_model_that_was_slow_is_asked_later_for_a_while(monkeypatch):
    """30 Dec: the first one let him wait almost every time, and each answer took two seconds longer."""
    models, asked = ["a-lite", "b-lite", "big"], []

    def request(model, contents, config_obj):
        asked.append(model)
        took = 0.8 if model == "a-lite" else 0.01
        time.sleep(took)
        return "answer of " + model, took
    monkeypatch.setattr(llm, "_request", request)
    monkeypatch.setattr(llm, "_count", lambda *a: None)
    assert llm.quick(models) == models
    assert llm.race("?", models=llm.quick(models), deadline_s=5, hedge_after=0.55)[1] == "b-lite" and asked == ["a-lite", "b-lite"]
    assert llm.quick(models) == ["b-lite", "a-lite", "big"]                          # never the big one before them: its answers are few
    assert llm.race("?", models=llm.quick(models), deadline_s=5, hedge_after=0.55)[1] == "b-lite" and asked[2:] == ["b-lite"]
    now = time.monotonic()
    monkeypatch.setattr(llm.time, "monotonic", lambda: now + llm.SLOW_FOR + 1)
    assert llm.quick(models) == models


def test_who_was_asked_only_a_moment_ago_is_not_slow(monkeypatch):
    def request(model, contents, config_obj):
        took = 0.7 if model == "a-lite" else 0.6
        time.sleep(took)
        return "x", took
    monkeypatch.setattr(llm, "_request", request)
    monkeypatch.setattr(llm, "_count", lambda *a: None)
    assert llm.race("?", models=["a-lite", "b-lite"], deadline_s=5, hedge_after=0.4)[1] == "a-lite" and not llm._slow
