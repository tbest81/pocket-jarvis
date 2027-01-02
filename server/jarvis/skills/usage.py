"""Everything that can run out or expire, checked every 6 hours, with a WhatsApp warning in time.
"usage?" (or "credits?", "kullanım?") is answered straight from the numbers, without a model."""
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from .. import config, llm, storage
from ..log import log

STATE = "usage_state.json"
WARN_SHARE = 0.80
GEMINI_LIMITED_WARN = 25
GMAIL_PRODUCTION = os.path.exists(config.data_path("gmail_production"))   # published Google app: no 7-day expiry


def _get_json(url, headers):
    return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12).read())


def eleven():
    from . import voice
    try:
        key = open(voice.ELEVEN_KEY, encoding="utf-8").read().strip()
        d = _get_json("https://api.elevenlabs.io/v1/user/subscription", {"xi-api-key": key})
        reset = d.get("next_character_count_reset_unix")
        return int(d.get("character_count") or 0), int(d.get("character_limit") or 0), \
            datetime.fromtimestamp(reset, config.TZ).strftime("%d %b") if reset else "?"
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        return voice.eleven_used(), voice.ELEVEN_MONTHLY, "the 1st (counted by Jarvis)"


def tavily():
    key = open(config.secret_path("tavily.key"), encoding="utf-8").read().strip()
    d = _get_json("https://api.tavily.com/usage", {"Authorization": "Bearer " + key})
    k, a = d.get("key") or {}, d.get("account") or {}
    used = max(int(a.get("plan_usage") or 0), int(k.get("usage") or 0))
    return used, int(a.get("plan_limit") or k.get("limit") or 1000)


def gmail():
    """(ok True/False/None, days since the permission was granted, note)."""
    try:
        t = json.load(open(config.data_path("google_token.json"), encoding="utf-8"))
    except Exception:
        return None, None, "not connected"
    st = storage.load(STATE, {})
    h = hashlib.sha256(t["refresh_token"].encode()).hexdigest()[:16]
    if st.get("gmail_rt") != h:
        st["gmail_rt"], st["gmail_since"] = h, time.time()
        storage.save(STATE, st)
    days = (time.time() - st["gmail_since"]) / 86400
    body = ("client_id=%s&client_secret=%s&refresh_token=%s&grant_type=refresh_token"
            % (t["client_id"], t.get("client_secret", ""), t["refresh_token"])).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(
            "https://oauth2.googleapis.com/token", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"}), timeout=12).read()
        return True, days, ""
    except urllib.error.HTTPError as e:
        return (False, days, "expired") if "invalid_grant" in e.read().decode("utf-8", "replace") else (None, days, "check failed")
    except Exception as e:
        return None, days, "check failed (%s)" % str(e)[:50]


def _pct(u, l):
    return 100.0 * u / l if l else 0.0


def usage_report() -> str:
    """Status of everything that can run out or expire: ElevenLabs voice credits, Tavily web searches, Gemini
    requests today, the Gmail permission and the server invoice day."""
    lines = []
    try:
        u, l, r = eleven()
        lines.append("Voice (ElevenLabs): %d / %d credits used (%.0f%%), resets %s; the free voice takes over at 90%%."
                     % (u, l, _pct(u, l), r))
    except Exception as e:
        lines.append("Voice (ElevenLabs): could not check (%s)." % str(e)[:60])
    try:
        u, l = tavily()
        lines.append("Web search (Tavily): %d / %d searches this month (%.0f%%)." % (u, l, _pct(u, l)))
    except Exception as e:
        lines.append("Web search (Tavily): could not check (%s)." % str(e)[:60])
    c, lim = llm.usage_today()
    lines.append("Brain (Gemini, free): %d requests today, %d hit the free limit." % (c, lim))
    ok, days, note = gmail()
    if ok is False:
        lines.append("Gmail permission: EXPIRED - run google_reauth.bat on the laptop.")
    elif ok:
        lines.append("Gmail permission: working (%s)." % ("permanent" if GMAIL_PRODUCTION else "about %.0f day(s) left" % max(0, 7 - days)))
    else:
        lines.append("Gmail permission: %s." % note)
    if config.BILL_DAY:
        lines.append("Server: invoice reminder on day %d of each month." % config.BILL_DAY)
    return "\n".join(lines)


def _cmd_usage(text, m):
    return "Here is the current status, sir:\n" + "\n".join("- " + l for l in usage_report().splitlines())


def _check(ctx):
    st = storage.load(STATE, {})
    warned = st.setdefault("warned", {})
    today = datetime.now(config.TZ).strftime("%Y-%m-%d")
    month = today[:7]
    msgs = []

    def once(key, period, text):
        if warned.get(key) != period:
            warned[key] = period
            msgs.append(text)

    try:
        u, l, r = eleven()
        if l and u >= WARN_SHARE * l:
            once("eleven", month, "ElevenLabs voice credits are %.0f%% used (resets %s). "
                 "At 90%% I switch to the free voice." % (_pct(u, l), r))
    except Exception:
        pass
    try:
        u, l = tavily()
        if l and u >= WARN_SHARE * l:
            once("tavily", month, "web search credits are %.0f%% used this month (%d of %d)." % (_pct(u, l), u, l))
    except Exception:
        pass
    if llm.usage_today()[1] >= GEMINI_LIMITED_WARN:
        once("gemini", today, "Gemini's free daily limit was hit often today; answers may be slower until tomorrow.")
    ok, days, _ = gmail()
    if ok is False:
        once("gmail", today, "your Gmail permission has expired, so mail alerts are off. Run google_reauth.bat on the laptop.")
    elif ok and days is not None and days >= 6 and not GMAIL_PRODUCTION:
        once("gmail_soon", today, "your Gmail permission expires within about a day. Run google_reauth.bat on the laptop.")
    if config.BILL_DAY and datetime.now(config.TZ).day == config.BILL_DAY:
        once("bill", month, config.BILL_NOTE)
    st = storage.load(STATE, {})
    st["warned"] = warned
    storage.save(STATE, st)
    for t in msgs:
        getattr(ctx, "sure", ctx.notify)("Heads-up, sir: " + t)


def _loop(ctx):
    time.sleep(60)
    while True:
        try:
            _check(ctx)
        except Exception as e:
            log("usage", "check error:", str(e)[:150])
        time.sleep(6 * 3600)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="usage").start()


TOOLS = [usage_report]
READS = {"usage_report"}
COMMANDS = [(re.compile(r"^\W*(?:usage|credits?|kullan[ıi]m|kota|limits?|quota)\W*$|\b(?:my|our|system)\s+(?:usage|credits?)\b",
                        re.I), _cmd_usage)]
