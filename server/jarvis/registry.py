"""Loads the skills and collects what they offer. A skill is a module in jarvis/skills/ that may define:

    TOOLS     functions Gemini may call (docstring = description, type hints = parameters)
    RULE      one paragraph added to the system prompt
    NOW       fn() -> str: one line on the present state, asked again for every prompt
    BESIDE    fn() -> str: something to be put next to his message, e.g. what Jarvis asked him by himself a while ago
    AHEAD     [(fn(text) -> bool, tool)]  the model would call this tool anyway: it is run before the model is asked, one round less
              (it returns what the tool says, or a list of message parts: a picture)
    COMMANDS  [(compiled regex, handler(text, match) -> reply)]   answered directly, no model involved
    CLAIMS    [(compiled regex, {tool names})]  "the reply says X happened" -> one of these tools must have run
    READS     {tool names} that only look something up: after them alone nothing was "added" or "set"
    LIVE      compiled regex: questions that must be answered with a fresh tool call
    MUST      [(compiled regex, {tool names})]  he says this -> the tool has to run, or the answer does not count
    SHOWS     {tool names} that put his screen before the model: "Spotify is playing" is then no claim that Jarvis did it
    INSTEAD   fn(text) -> reply or None: does what he asks for when the model has twice only said that it does
    ROUTES    {"POST /path": handler(request_dict) -> response_dict}   extra HTTP endpoints
    STATUS    {"key": fn() -> json}   fields of GET /status (the laptop HUD)
    start(ctx)   background work (ctx.notify(text) sends him a WhatsApp message)

Skills are loaded in a fixed order. Two tools with the same name stop the server at start-up
(Gemini rejects such requests, which used to make Jarvis answer without tools).
"""
import concurrent.futures
import functools
import importlib
import time

from . import events
from .log import log


def _timed(fn):
    """Same tool for Gemini (functools.wraps keeps name, docstring and signature), plus a log line per call."""
    if getattr(fn, "_timed", False):
        return fn

    @functools.wraps(fn)
    def wrapper(*a, **k):
        t0 = time.monotonic()
        try:
            out = fn(*a, **k)
            log("tool", "%s %.1fs" % (fn.__name__, time.monotonic() - t0))
            return out
        except Exception as e:
            log("tool", "%s FAILED after %.1fs: %s" % (fn.__name__, time.monotonic() - t0, str(e)[:150]))
            events.record("tool", "%s: %s" % (fn.__name__, str(e)[:120]))
            return "TOOL FAILED (%s): %s" % (fn.__name__, str(e)[:150])

    wrapper._timed = True
    return wrapper

ORDER = ["reminders", "school", "activity", "where", "shopping", "weather", "market", "bingx", "news", "web", "mail", "pc", "screen",
         "errand", "browser", "voice", "scribe", "phone", "docs", "quiz", "known", "manners", "mind", "foresight", "spending", "welcome",
                 "trader_words", "copytrade", "autotrade", "telegram_watch",
         "usage", "health", "briefing", "window", "update", "life"]

AHEAD_WAIT = 2.5             # seconds he waits for such a tool at most; then the model is asked without it and can still call it
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="ahead")
skills = []
NOWS, NOTES = [], []
AHEAD = []
SHOWS, READS = set(), {"recent_alerts", "bingx_market", "bingx_trade_status", "bingx_risk", "copy_trades"}
TOOLS, RULES, COMMANDS, CLAIMS, LIVE, ROUTES, STATUS = [], [], [], [], [], {}, {}
MUST = []


def load(names=None):
    """(Re)load the skills; safe to call again (everything is rebuilt from scratch)."""
    from . import brain, memory, notify
    del skills[:], NOWS[:], NOTES[:], AHEAD[:], TOOLS[:], RULES[:], COMMANDS[:], CLAIMS[:], LIVE[:], MUST[:]
    ROUTES.clear()
    STATUS.clear()
    SHOWS.clear()
    COMMANDS.extend(brain.CORE_COMMANDS)
    TOOLS.extend(memory.TOOLS + notify.TOOLS)
    for name in (names or ORDER):
        try:
            mod = importlib.import_module("jarvis.skills." + name)
        except Exception as e:
            log("skills", "FAILED to load", name, str(e)[:200])
            continue
        skills.append(mod)
        TOOLS.extend(getattr(mod, "TOOLS", []))
        if getattr(mod, "RULE", ""):
            RULES.append(mod.RULE)
        if getattr(mod, "NOW", None):
            NOWS.append(mod.NOW)
        if getattr(mod, "BESIDE", None):
            NOTES.append(mod.BESIDE)
        AHEAD.extend((wanted, _timed(tool)) for wanted, tool in getattr(mod, "AHEAD", []))
        SHOWS.update(getattr(mod, "SHOWS", ()))
        READS.update(getattr(mod, "READS", ()), (tool.__name__ for _, tool in getattr(mod, "AHEAD", [])))
        COMMANDS.extend(getattr(mod, "COMMANDS", []))
        CLAIMS.extend(getattr(mod, "CLAIMS", []))
        MUST.extend(getattr(mod, "MUST", []))
        if getattr(mod, "LIVE", None) is not None:
            LIVE.append(mod.LIVE)
        ROUTES.update(getattr(mod, "ROUTES", {}))
        STATUS.update(getattr(mod, "STATUS", {}))
        log("skills", "loaded", name, "(%d tools)" % len(getattr(mod, "TOOLS", [])))
    check_unique(TOOLS)
    TOOLS[:] = [_timed(fn) for fn in TOOLS]
    return skills


def rules():
    """The skills' paragraphs for the system prompt, with their present state last."""
    out = list(RULES)
    for fn in NOWS:
        try:
            out.append(fn())
        except Exception as e:                      # a broken state file must not stop him from getting an answer
            log("skills", "no state from", fn.__module__, str(e)[:100])
    return out


def notes():
    out = []
    for fn in NOTES:
        try:
            out.append(fn())
        except Exception as e:
            log("skills", "no note from", fn.__module__, str(e)[:100])
    return [x for x in out if x]


def ahead(text):
    """[(tool, what it says)] for the tools this question needs for sure. Until 30 Dec the model asked for them itself, and an answer about
    his trades took two rounds and up to 12 seconds."""
    out = []
    for wanted, tool in AHEAD:
        try:
            if wanted(text):
                out.append((tool.__name__, _pool.submit(tool).result(timeout=AHEAD_WAIT)))
        except Exception as e:                      # too slow, or broken: then as before
            log("skills", "not read ahead:", tool.__name__, repr(e)[:100])
    return out


def instead(text):
    """What a skill does with this message by itself, and what he is told then; None: nothing."""
    for mod in skills:
        fn = getattr(mod, "INSTEAD", None)
        said = fn(text) if fn else None
        if said:
            return said
    return None


def check_unique(tools):
    seen = {}
    for fn in tools:
        if fn.__name__ in seen:
            raise RuntimeError("duplicate tool name %r in %s and %s" % (fn.__name__, seen[fn.__name__], fn.__module__))
        seen[fn.__name__] = fn.__module__
