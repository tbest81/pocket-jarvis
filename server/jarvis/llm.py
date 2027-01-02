"""Talking to Gemini.

Rules that make Jarvis predictable:
- Requests are raced: if a model is slow (Gemini's latency varies from 1 s to 20 s), the next model in the
  chain is asked too, and the first answer wins.
- Tools are run by us, once per call the model asks for, never inside the raced requests.
- A model chain is tried in order; a busy/overloaded/rate-limited model makes us move to the next
  one at once (no sleeping and retrying the same chain over and over).
- The whole chain has a hard deadline. A model that hangs cannot keep the user waiting.
- If the request itself is broken (bad tool schema etc.) we never "retry without tools": that made
  the model answer prices and dates from memory. We raise, and the caller says so honestly.
- Every call is counted per model and day (usage report).
"""
import json
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait as futures_wait

from google import genai
from google.genai import types

from . import config, events, storage
from .log import log

_client = None
_pool = ThreadPoolExecutor(max_workers=32, thread_name_prefix="llm")   # a few hanging calls must not block new ones
_count_lock = threading.Lock()

TRANSIENT = ("429", "RESOURCE_EXHAUSTED", "500", "502", "503", "504", "UNAVAILABLE", "INTERNAL",
             "overloaded", "DEADLINE_EXCEEDED", "timed out", "Timeout", "404", "NOT_FOUND")
NETWORK = ("httpx", "httpcore", "h11", "aiohttp", "requests", "urllib3")       # these report a broken connection as an error of their own


class LLMUnavailable(Exception):
    """No model answered in time (all busy, rate-limited or hanging)."""


class LLMBadRequest(Exception):
    """The request itself was rejected: a bug on our side, never papered over."""


HANG = 100           # seconds after which a request that Google never answers gives its thread back (no answer is waited for longer). The
                     # library has no limit of its own: each lost connection took one of the 32 threads until the next restart


def client():
    global _client
    if _client is None:
        _client = genai.Client(http_options=types.HttpOptions(timeout=HANG * 1000))
    return _client


def _count(model, limited):
    with _count_lock:
        st = storage.load("gemini_usage.json", {})
        day = time.strftime("%Y-%m-%d")
        if st.get("day") != day:
            st = {"day": day, "models": {}}
        row = st["models"].setdefault(model, [0, 0])
        row[0] += 1
        row[1] += 1 if limited else 0
        storage.save("gemini_usage.json", st)


def usage_today():
    st = storage.load("gemini_usage.json", {})
    if st.get("day") != time.strftime("%Y-%m-%d"):
        return 0, 0
    return sum(r[0] for r in st["models"].values()), sum(r[1] for r in st["models"].values())


_resting = {}        # model -> time.monotonic() until which it is skipped (its quota ran out)
_resting_lock = threading.Lock()


def _usable(models):
    """The chain without models whose quota ran out recently; the whole chain if that would leave nothing."""
    now = time.monotonic()
    with _resting_lock:
        ok = [m for m in models if _resting.get(m, 0) <= now]
    return ok or list(models)


def _rest(model):
    with _resting_lock:
        _resting[model] = time.monotonic() + config.QUOTA_REST
    log("llm", "%s quota used up, skipping it for %d min" % (model, config.QUOTA_REST // 60))


_slow = {}           # model -> time.monotonic() until which the other small ones are asked first
SLOW_FOR = 5 * 60


def quick(models):
    """The same models, but a small one that let him wait in the last minutes comes after the other small ones. (30 Dec: one afternoon the
    first of them was slow almost every time, and each answer took two seconds longer.) Only for what he waits for."""
    now = time.monotonic()
    with _resting_lock:
        small = sorted((m for m in models if "lite" in m), key=lambda m: _slow.get(m, 0) > now)
    return small + [m for m in models if "lite" not in m]


HEDGE_AFTER = 2.5    # seconds: if the model has not answered by then, ask the next model too and take the first
                     # (measured: a healthy lite answer takes 0.6-1.2 s, a struggling one 5-7 s)


def _request(model, contents, config_obj):
    t0 = time.monotonic()
    resp = client().models.generate_content(model=model, contents=contents, config=config_obj)
    return resp, time.monotonic() - t0


def _rejected(e):
    """Is the request itself wrong: did Google refuse it, or could it not even be built? A connection that broke, half an answer or a page
    instead of one is something else: until 30 Dec one dropped connection counted as a mistake in the request, no other model was
    asked, and the trader's post that was being read was passed over."""
    code = getattr(e, "code", None)
    if isinstance(code, int):
        return 400 <= code < 500 and code not in (404, 408, 409, 425, 429, 499)
    broken = isinstance(e, (OSError, json.JSONDecodeError)) or type(e).__module__.startswith(NETWORK)
    return not broken and not any(t in str(e) for t in TRANSIENT)


def race(contents, *, models, deadline_s, config_obj=None, hedge_after=None):
    """One model request, raced: the first model starts; every hedge_after seconds without an answer (or at
    once after a busy/limit error) the next model in the chain joins; the first good answer wins.
    Safe to race because requests never execute tools themselves (see run()). Returns (response, model)."""
    hedge_after = HEDGE_AFTER if hedge_after is None else hedge_after
    end = time.monotonic() + deadline_s
    pending, began = {}, {}                       # future -> model; model -> when it was asked
    queue = _usable(models)
    last = "no model tried"

    def launch():
        model = queue.pop(0)
        began[model] = time.monotonic()
        pending[_pool.submit(_request, model, contents, config_obj)] = model

    launch()
    next_hedge = time.monotonic() + hedge_after
    while pending:
        now = time.monotonic()
        if now >= end:
            break
        wait = min(end, next_hedge if queue else end) - now
        done, _ = futures_wait(list(pending), timeout=max(0.05, wait), return_when=FIRST_COMPLETED)
        for fut in done:
            model = pending.pop(fut)
            try:
                resp, secs = fut.result()
            except Exception as e:
                msg = str(e)
                limited = "429" in msg or "RESOURCE_EXHAUSTED" in msg
                _count(model, limited)
                if limited:
                    _rest(model)
                if _rejected(e):
                    log("llm", "REQUEST REJECTED (bug):", model, msg[:300])
                    events.record("bug", "Gemini rejected the request: " + msg[:150])
                    raise LLMBadRequest(msg[:300])
                last = "%s: %s" % (model, msg[:120])
                log("llm", "busy, next model:", last)
                if queue:
                    launch()
                    next_hedge = time.monotonic() + hedge_after
                continue
            _count(model, False)
            events.ok("model")
            now = time.monotonic()
            with _resting_lock:
                _slow.pop(model, None)
                _slow.update({m: now + SLOW_FOR for m in pending.values() if now - began[m] > secs + 0.5})
            log("llm", "%s answered in %.1fs" % (model, secs))
            return resp, model
        if not done and queue and time.monotonic() >= next_hedge:
            log("llm", "%s slow, racing %s" % ("/".join(pending.values()), queue[0]))
            launch()
            next_hedge = time.monotonic() + hedge_after
        if not pending and queue:
            launch()
    for fut, model in pending.items():
        last = "%s timed out" % model
    log("llm", "no answer within %ds (%s)" % (deadline_s, last))
    raise LLMUnavailable(last)


def call(contents, *, models, deadline_s, system=None, extra_config=None, hedge_after=None):
    """A plain request without tools (transcription, learning ...). Returns the response."""
    cfg = dict(extra_config or {})
    if system is not None:
        cfg["system_instruction"] = system
    return race(contents, models=models, deadline_s=deadline_s, hedge_after=hedge_after,
                config_obj=types.GenerateContentConfig(**cfg) if cfg else None)[0]


def _function_calls(resp):
    """The tool calls the model asked for (works on every google-genai version)."""
    calls = getattr(resp, "function_calls", None)
    if calls is not None:
        return list(calls)
    out = []
    for cand in (getattr(resp, "candidates", None) or [])[:1]:
        for part in (getattr(getattr(cand, "content", None), "parts", None) or []):
            if getattr(part, "function_call", None):
                out.append(part.function_call)
    return out


def _tool_result_part(fc, out):
    """The tool's result for the model. Works with old and new google-genai versions: older ones have no 'id'
    on function responses (the server's version), newer ones want it echoed back when the call had one."""
    response = {"result": out if isinstance(out, (str, int, float, dict, list)) else str(out)}
    call_id = getattr(fc, "id", None)
    if call_id:
        try:
            return types.Part(function_response=types.FunctionResponse(name=fc.name, response=response, id=call_id))
        except Exception:
            pass                                   # this version has no id field
    return types.Part(function_response=types.FunctionResponse(name=fc.name, response=response))


class Answer(str):
    """What a tool gives back when its words are the whole answer: he gets them at once, and the model is not asked again."""


class Result:
    def __init__(self, text, called, model, failed=False, did=None):
        self.text, self.called, self.model, self.failed = text, called, model, failed      # failed: tools ran, and none of them did it
        self.did = set(called if did is None else did)                                     # the names of those that did something


# how a tool begins that has done nothing (save_memory's "NOT SAVED" is none: small models call it at every word, and answer to the word)
DID_NOTHING = ("FAILED", "TOOL FAILED", "Error", "ALERT NOT SET")


def run(contents, *, models, deadline_s, system, tools, max_calls=10, hedge_after=None, step_s=None):
    """Answer with tools. The model asks for tool calls; WE run each requested call exactly once (so racing
    models can never run a tool twice), give the results back, and repeat until it answers in text.
    Returns Result(text, names of tools called, model that wrote the final answer).
    deadline_s bounds everything (tools included); step_s (default config.MODEL_WAIT) bounds one model step."""
    step_s = config.MODEL_WAIT if step_s is None else step_s
    end = time.monotonic() + deadline_s
    by_name = {fn.__name__: fn for fn in tools}
    cfg = types.GenerateContentConfig(
        system_instruction=system, tools=list(tools),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
    contents = list(contents)
    called, asked, did, model = [], False, set(), None
    for _ in range(max_calls + 1):
        left = end - time.monotonic()
        if left < 1.5:
            raise LLMUnavailable("ran out of time after tools %s" % called)
        # the one that was quick enough goes on: a strong model that let him wait four seconds would do so again after every tool
        # (30 Dec: 15 seconds for one question about the market)
        chain = [model] + [m for m in models if m != model] if model else models
        resp, model = race(contents, models=chain, deadline_s=min(left, step_s), config_obj=cfg, hedge_after=hedge_after)
        calls = _function_calls(resp)
        if not calls:
            return Result(text_of(resp), called, model, asked and not did, did)
        contents.append(resp.candidates[0].content)          # keeps the model's own call (and thought signature)
        parts, out, asked = [], None, True
        for fc in calls:
            fn = by_name.get(fc.name)
            if fn is None:
                out = "TOOL FAILED: there is no tool named %s." % fc.name
            else:
                called.append(fc.name)
                try:
                    out = fn(**dict(fc.args or {}))
                except TypeError as e:
                    out = "TOOL FAILED (%s): wrong arguments: %s" % (fc.name, str(e)[:120])
            if not str(out).startswith(DID_NOTHING):
                did.add(fc.name)
            parts.append(_tool_result_part(fc, out))
        if len(calls) == 1 and isinstance(out, Answer):
            return Result(str(out), called, model)
        contents.append(types.Content(role="user", parts=parts))
    return Result("I had to stop: the request needed too many steps, sir.", called, model)


def text_of(resp):
    try:
        return (resp.text or "").strip()
    except Exception:
        return ""


def part_text(text):
    return types.Part(text=text)


def content(role, text):
    return types.Content(role=role, parts=[types.Part(text=text)])
