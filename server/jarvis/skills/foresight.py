"""What a good butler sees coming before he is asked. Few things, each by code from what is known, each once:
  - tomorrow morning there is an exam or an appointment and nothing will wake him: he is offered a call;
  - the phone that is to wake him is nearly empty: he is told before he goes to bed;
  - tomorrow is a public holiday and something is on his shopping list;
  - an exam is over: he is asked how it went.
All of it goes through manners.py, but for one thing: on the morning of an exam he is still asleep an hour before it. Then his phone
rings."""
import datetime
import threading
import time

from .. import config, holidays, storage
from ..log import log
from . import manners

STATE, SEEN = "foresight.json", "foresight_exams.json"
EVENING, NOON = 20, 12
LOW = 25                                        # percent of battery that do not last for a night with an alarm at its end


def _told(key):
    return key in storage.load(STATE, {})


def _note(key, now):
    with storage.lock(STATE):
        st = {k: t for k, t in storage.load(STATE, {}).items() if now - t < 30 * 86400}
        st[key] = now
        storage.save(STATE, st)


def _clock(t):
    return datetime.datetime.fromtimestamp(t, config.TZ).strftime("%H:%M")


def _wakes(now, until):
    """When something will wake him before that time: his phone's alarm, or a call he has asked for. None: nothing is known."""
    from . import reminders, where
    alarm = where._load()["phone"].get("alarm", [0])[0]
    times = [alarm] if now < alarm < until else []
    for i in storage.load(reminders.REM, []):
        if not i["sent"] and i.get("call") and "when" in i:
            t = datetime.datetime.fromisoformat(i["when"]).timestamp()
            if now < t < until:
                times.append(t)
    return min(times, default=None)


def early(now):
    """(key, text): something before noon tomorrow, and no alarm."""
    from . import school
    d = datetime.datetime.fromtimestamp(now, config.TZ)
    if not EVENING <= d.hour < 23:
        return None
    rows = [e for e in school.upcoming(True) + school.upcoming(False) if e["days"] == 1 and e.get("timed") and e["ts"]]
    rows = [e for e in rows if datetime.datetime.fromtimestamp(e["ts"], config.TZ).hour < NOON]
    if not rows:
        return None
    e = min(rows, key=lambda e: e["ts"])
    if _wakes(now, e["ts"]):
        return None
    call, tr = e["ts"] - 90 * 60, manners.in_turkish()
    return "early %s %d" % (e["title"], e["ts"]), (
        "Yarın saat %s: %s, efendim, ama sizi uyandıracak bir şey görmüyorum. Saat %s gibi arayayım mı?" if tr else
        "%s tomorrow: %s, sir, and I see nothing that will wake you. Shall I ring you at %s?") % (_clock(e["ts"]), e["title"], _clock(call))


def empty(now):
    """(key, text): the phone has to wake him and will not last until then."""
    from . import where
    d, ph = datetime.datetime.fromtimestamp(now, config.TZ), where._load()["phone"]
    level, t = ph.get("battery", [None, 0])
    if not 21 <= d.hour < 23 or level is None or level >= LOW or now - t > 3600 or ph.get("charging", [True])[0]:
        return None
    wake = _wakes(now, now + 15 * 3600)
    if not wake:
        return None
    return "empty " + config.his_day(now), (
        "Telefonunuzun şarjı yüzde %d efendim. Sabah %s alarmı çalsın istiyorsanız şarja takın." if manners.in_turkish() else
        "Your phone is at %d percent, sir. If it is to wake you at %s, it needs the charger.") % (level, _clock(wake))


def shops_closed(now):
    """(key, text): tomorrow is a public holiday, and there is something on his shopping list."""
    from . import shopping
    d, things = datetime.datetime.fromtimestamp(now, config.TZ), shopping._names()
    if not things or not 15 <= d.hour < 19 or not any(n == 1 for n, *_ in holidays.soon(now)):
        return None
    what = ", ".join(things[:4])
    return "holiday %s" % d.date(), (
        "Yarın resmi tatil efendim, marketler kapalı olabilir. Listenizde şunlar var: %s." if manners.in_turkish() else
        "Tomorrow is a public holiday, sir, and the shops may be closed. Still on your list: %s.") % what


def _remember_exams(now):
    """The exam of today is written down while it is still among the dates: tomorrow it is gone from them, and he is asked then."""
    from . import school
    for e in school.upcoming(True):
        if e["days"] == 0 and e["ts"]:
            key = "exam %s|%s" % (e["title"], datetime.datetime.fromtimestamp(e["ts"], config.TZ).date())
            with storage.lock(SEEN):
                st = storage.load(SEEN, {})
                if key not in st:
                    st[key] = {"t": e["ts"], "title": e["title"], "timed": bool(e.get("timed"))}
                    storage.save(SEEN, dict(list(st.items())[-20:]))


def after_exam(now):
    """(key, text): it is over since three hours (without a known hour: in the evening of that day)."""
    for key, e in storage.load(SEEN, {}).items():
        over = e["t"] + 3 * 3600 if e["timed"] else e["t"] + 9 * 3600
        if over <= now < over + 24 * 3600 and not _told(key) and not manners.unwanted("exam", e["title"]):
            return key, ("%s nasıl geçti efendim?" if manners.in_turkish() else "How did it go, sir? (%s)") % e["title"]
    return None


STILL, LONG = 30 * 60, 90 * 60                  # seconds without a look at the phone: he may be in the shower; he sleeps


def _asleep(st, now):
    """Has he not got up yet? After the last long time without the phone he has used it for less than five minutes (he switched the alarm
    off, he looked at the clock), and now it lies still again."""
    from . import activity
    uses = sorted([[a, now if b is None else b] for a, b in st["screen"]] + [
        [r[0], r[1]] for d in (now - 86400, now) for r in activity._load()["days"].get(activity._day(d), [])])
    last = max(uses[-1][1], st["phone"].get("moved", [None, 0])[1], manners.heard(now))
    if now - last < STILL:
        return False
    used, end = 0.0, now
    for a, b in reversed(uses):
        if end - b >= LONG:
            return used < 300
        used, end = used + b - a, a
    return False


def oversleeps(now):
    """(key, exam): it begins in 75 to 20 minutes, and he is at home and asleep. Nobody would leave him to it."""
    from . import school, where
    st = where._load()
    if not st["on"] or not st["screen"] or not st["at"] or st["at"]["name"] != "home" or now - where._heard(st) > 3 * 3600:
        return None                                                          # where nothing is known, nobody is rung out of bed
    for e in school.upcoming(True):
        if e["days"] == 0 and e.get("timed") and 20 * 60 <= e["ts"] - now <= 75 * 60 and _asleep(st, now):
            return "asleep %s %d" % (e["title"], e["ts"]), e
    return None


def _ring_him(now):
    from . import reminders
    got = oversleeps(now)
    if not got or _told(got[0]) or storage.read_text("phone_off.txt").strip():
        return
    tr = manners.in_turkish()
    reminders._add({"when": datetime.datetime.fromtimestamp(now, config.TZ).isoformat(), "text": "uyan" if tr else "wake up", "call": True,
                    "tr": tr})
    _note(got[0], now)
    log("foresight", "he sleeps, and %s is at %s: his phone rings" % (got[1]["title"], _clock(got[1]["ts"])))


def look(send, now=None):
    """Once a minute."""
    now = now or time.time()
    _ring_him(now)
    _remember_exams(now)
    for kind, job in (("alarm", early), ("battery", empty), ("holiday", shops_closed), ("how", after_exam)):
        got = job(now)
        if got and not _told(got[0]) and manners.say(send, kind, got[1], now, while_he_studies=kind == "alarm"):
            _note(got[0], now)
            return True
    return False


RULE = (
    "WHEN HE GOES TO BED (\"good night\", \"iyi geceler\", \"yatıyorum\"): wish him a good night in a few words, and no list of what "
    "tomorrow brings. Only when something has its hour in the morning and neither an alarm nor a call of yours stands before it under "
    "AHEAD, "
    "say that and offer to ring him; and when his phone is to wake him and its battery is below 25, tell him to plug it in.")


def _loop(ctx):
    time.sleep(70)
    while True:
        try:
            look(ctx.notify)
        except Exception as e:
            log("foresight", "loop error:", repr(e)[:150])
        time.sleep(60)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="foresight").start()
