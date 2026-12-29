"""A model whose quota ran out is skipped for a while; one slow model step gives up after MODEL_WAIT seconds
instead of making him wait for the whole deadline."""
import os
import socket
import sys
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
    llm._resting.clear()

    def use(behaviour):
        m = Models(behaviour)
        llm._client = pytypes.SimpleNamespace(models=m)
        return m

    yield use
    llm._client = saved[0]
    llm._resting.clear()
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
