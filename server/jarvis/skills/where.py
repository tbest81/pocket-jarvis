"""Where he is and what his phone notices: at home or out and since when, walking or in a vehicle, the next alarm, the battery, and how
long he slept. It comes from the Home Assistant app on his phone (home/): Home Assistant runs on this server and only passes on what the
app sends.

  POST 127.0.0.1:8772/phone {"entity", "state", "attributes", "changed"} -> {}

This door is a port of its own, because Home Assistant can be reached from the internet and must not get at anything else of Jarvis's
(home/jarvis-home.service keeps it from the other ports). What comes in is only taken when it is a number, a time or a word known here.

Kept are the places he has named, and when he was where, for two weeks; no track of his ways. "don't follow my phone" stops it and
deletes all of it but the places."""
import datetime
import json
import math
import re
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import config, storage
from ..log import log

PORT = 8772
STATE = "where.json"
NEAR = 120                       # metres around a place that still belong to it
ROUGH = 50                       # he is told when a place is remembered less exactly than this
BLURRED = 400                    # a fix less exact than this says nothing about where he is
KEEP_VISITS, KEEP_SCREEN = 14 * 86400, 2 * 86400
AGAIN = 300                      # seconds: back at a place after less than this, he was never away (his position had jumped)
DOUBT = 20 * 60                  # so long a leap of his position is not believed when his phone notices no movement
SETTLED = 20 * 60                # so long in one spot, and the position tells more exactly where the place he is at really is
SILENT = 3 * 3600                # after so long without a word what the phone said is no longer "now"
MOVES = {"still": "still", "walking": "walking", "on_foot": "walking", "running": "running", "on_bicycle": "on a bicycle",
         "in_vehicle": "in a vehicle"}
PLACES = {"ev": "home", "evim": "home", "yurt": "home", "yurdum": "home", "dorm": "home", "okul": "school", "okulum": "school",
          "uni": "school", "university": "school",
          "üniversite": "school", "salon": "gym", "spor salonu": "gym", "kütüphane": "library", "iş": "work"}
_SAID = (("home", r"ev(?:e|de|den|im\w*|imiz\w*)?|yur[td]\w*|dorm\w*|house|home|my place"), ("work",
        r"i[şs](?:e|te|ten|im|yer\w*)?|work|office|ofis\w*"),
         ("school", r"okul\w*|uni|[üu]ni(?:ye|de|den|versit\w*)?|campus|kamp[üu]s\w*|school|fak[üu]lte\w*"), ("gym", r"gym|(?:spor "
                 r")?salon\w*"),
         ("library", r"k[üu]t[üu]phane\w*|library"))
NAMED = "home|school|gym|library|work|" + "|".join(PLACES)


def _load():
    st = storage.load(STATE, {})
    for key, empty in (("on", True), ("fix", None), ("at", None), ("visits", []), ("places", []), ("phone", {}), ("screen", []),
                       ("stay", None), ("left", None), ("doubt", None), ("steps", {}), ("slept", None),
                       ("moves", [])):
        st.setdefault(key, empty)
    return st


def _change(fn):
    with storage.lock(STATE):
        st = _load()
        out = fn(st)
        storage.save(STATE, st)
    return out


def _metres(a, b):
    la, lb = math.radians(a["lat"]), math.radians(b["lat"])
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(min(1, h)))


def _clock(t, now=None):
    d, today = datetime.datetime.fromtimestamp(t, config.TZ), datetime.datetime.fromtimestamp(now or time.time(), config.TZ)
    return d.strftime("%H:%M" if d.date() == today.date() else "%a %H:%M")


def _long(seconds):
    m = int(seconds / 60 + .5)
    return "%d min" % m if m < 60 else "%d h %02d min" % divmod(m, 60)


# ---------------------------------------------------------------- what the phone says
def _number(v, low, high):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if low <= v <= high else None


def hear(req, now=None):
    """One change of the phone. Everything that is not understood is left out."""
    now = now or time.time()
    entity, state, more = str(req.get("entity")), str(req.get("state")).strip(), req.get("attributes")
    more = more if isinstance(more, dict) else {}
    t = min(now, _number(req.get("changed"), now - 86400, now + 60) or now)
    kind, _, name = entity.partition(".")
    if not _load()["on"]:
        return
    if name.endswith("_next_alarm"):
        return _change(lambda st: _alarm(st, state, more, t))
    if state in ("unknown", "unavailable", "None", "") and "latitude" not in more:
        return
    if kind == "device_tracker":
        lat, lon = _number(more.get("latitude"), -90, 90), _number(more.get("longitude"), -180, 180)
        if lat is not None and lon is not None:
            fix = {"t": t, "lat": lat, "lon": lon, "acc": _number(more.get("gps_accuracy"), 0, 1e5) or 0}
            _change(lambda st: _moved(st, fix))
    elif name.endswith("_interactive"):
        _change(lambda st: _screen(st, state == "on", t))
    else:
        for end, key, value in (("_detected_activity", "move", MOVES.get(state)), ("_battery_level", "battery", _number(state, 0, 100)),
                                ("_steps_sensor", "steps", _number(state, 0, 1e8)), ("_steps", "steps", _number(state, 0, 1e8)),
                                ("_ringer_mode", "ringer", state if state in ("normal", "vibrate", "silent") else None),
                                ("_is_charging", "charging", {"on": True, "off": False}.get(state))):
            if name.endswith(end) and value is not None:
                _change(lambda st: _notices(st, key, value, t))


def _notices(st, key, value, t):
    ph = st["phone"]
    if key == "steps":                                              # it counts from the last start of the phone on
        before, day = ph.get("steps"), config.his_day(t)
        more = 0 if not before else value - before[0] if value >= before[0] else value
        st["steps"] = dict(sorted({**st["steps"], day: st["steps"].get(day, 0) + more}.items())[-14:])
        if more >= 30:
            ph["moved"] = [True, t]
        if more >= 150:
            st["moves"] = st["moves"][-200:] + [t]
    if key == "move" and value != "still":
        ph["moved"] = [True, t]
        st["moves"] = st["moves"][-200:] + [t]
        if value in ("walking", "running"):
            ph["walked"] = [True, t]
    ph[key] = [value, t]


CLOCKS = re.compile(r"clock|alarm", re.I)


def _alarm(st, state, more, t):
    """Android names the next wake-up of any app, and only that one. 1 Jan: "your alarm at 01:06", which some app had set for itself. His
    own come from a clock app. Another app's hides his, but his cannot be earlier than that."""
    ph, when = st["phone"], _time(state)
    if "Package" in more and not more.get("Time in Milliseconds"):
        ph.pop("alarm", None)                                       # no alarm is set at all
    elif when is not None and ("Package" not in more or CLOCKS.search(str(more["Package"]))):
        ph["alarm"] = [when, t]
    elif when is not None and "alarm" in ph and t < ph["alarm"][0] < when:
        ph.pop("alarm")                                             # it would have been the next one: he has switched it off


def _time(text):
    try:
        d = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=config.TZ)).timestamp()
    except ValueError:
        return None


def _screen(st, on, t):
    """[[switched on, switched off], ...]: his nights are the long times between them."""
    rows = [r for r in st["screen"] if (r[1] or t) > t - KEEP_SCREEN]
    if on and (not rows or rows[-1][1] is not None):
        rows.append([t, None])
    elif not on and rows and rows[-1][1] is None:
        rows[-1][1] = max(t, rows[-1][0])
    st["screen"] = rows


def _place(st, fix, wide=1.0):
    """The nearest place he has named, if he can be there."""
    near = sorted((_metres(p, fix), p["name"]) for p in st["places"])
    return near[0][1] if near and near[0][0] <= wide * NEAR + min(fix["acc"], 150) / 2 else None


def _moved(st, fix):
    """A new fix: is he still where he was? Leaving takes a clearer distance than arriving, so a jumping fix does not send him out."""
    last, at = st["fix"], st["at"]
    if fix["acc"] > BLURRED or last and fix["t"] < last["t"]:
        return
    st["fix"] = fix
    _stands(st, fix)
    here = _place(st, fix)
    if at and at["name"] and here != at["name"] and _place(st, fix, 2.0) == at["name"] and not _gone(st, at["name"]):
        here = at["name"]
    if at and at["name"] == here and (here or _metres(at, fix) <= NEAR + min(fix["acc"], 150)):
        at["to"], st["doubt"] = fix["t"], None
        if here:
            _settle(st, here, fix)
        return
    if _jumped(st, last, fix, here):
        return
    left = st["left"]
    if here and left and left["name"] == here and fix["t"] - left["t"] < (AGAIN if _has_moved(st, left["t"]) else 2 * DOUBT):
        st["at"], st["left"] = dict(left["at"], to=fix["t"]), None
        st["visits"] = [v for v in st["visits"] if v["since"] < st["at"]["since"]]
        return
    since = st["doubt"]["t"] if st["doubt"] else fix["t"]
    st["doubt"] = None
    if at and at["name"]:
        st["left"] = {"name": at["name"], "t": since, "at": at}
    if at and (since if at["name"] else at["to"]) - at["since"] >= 300:
        st["visits"] = [v for v in st["visits"] if v["to"] > fix["t"] - KEEP_VISITS] + [at]
    st["at"] = {"name": here, "since": since, "to": fix["t"], "lat": fix["lat"], "lon": fix["lon"]}


def _has_moved(st, since):
    """Has he moved after that moment? True as well when his phone never tells."""
    ph = st["phone"]
    return (not ("move" in ph or "steps" in ph) or ph.get("move", ["still"])[0] != "still"
            or ph.get("moved", [None, 0])[1] > since - 900)


def _jumped(st, last, fix, here):
    """A position that leaps away from a place he is at, faster than anybody walks, while his phone notices neither a step nor a ride: for a
    while it is not believed. What the phone notices can come a quarter of an hour late; then the leaving counts from the first leap."""
    at = st["at"]
    if not at or not at["name"] or here or not last:
        return False
    first = st["doubt"] or ({"t": fix["t"]} if _metres(last, fix) / max(30, fix["t"] - last["t"]) > 3.5 else None)
    if not first or _has_moved(st, at["to"]) or fix["t"] - first["t"] > DOUBT:
        return False
    st["doubt"] = first
    return True


def _stands(st, fix):
    """The spot he stands in: finer than a place, so that the shop around the corner from his home can be told from home."""
    stay = st["stay"]
    if stay and _metres(stay, fix) <= 50 + min(fix["acc"], 60) / 2:
        n = min(stay["n"] + 1, 5)                                    # the mean of the last few, so that it goes with him
        stay.update({k: stay[k] + (fix[k] - stay[k]) / n for k in ("lat", "lon", "acc")}, n=n, to=fix["t"])
    else:
        st["stay"] = {"lat": fix["lat"], "lon": fix["lon"], "acc": fix["acc"], "n": 1, "since": fix["t"], "to": fix["t"]}


def _gone(st, name):
    """He stands outside a place, but not far from it (1 Jan: his supermarket is 190 m from home). A position that jumps does not come
    back to the same wrong spot three times, and he has walked there."""
    stay, ph = st["stay"], st["phone"]
    far = min(_metres(p, stay) for p in st["places"] if p["name"] == name) > NEAR + stay["acc"] / 2
    walks = "move" not in ph or ph.get("walked", [None, 0])[1] > stay["since"] - 1800
    return far and walks and stay["n"] >= 3 and stay["to"] - stay["since"] >= 120


def _weight(acc):
    return min(1.0, (20 / max(acc, 1)) ** 2)


def _settle(st, name, fix):
    """A place is remembered from a single position, which can be a street off (31 Dec: his home was). The ones that come while he stays
    there move it to where it really is: an exact one counts more, and the more it has seen the less a single one changes."""
    if fix["t"] - st["stay"]["since"] < SETTLED:
        return
    for p in st["places"]:
        if p["name"] == name:
            w, n = _weight(fix["acc"]), p.get("n", 1)
            p.update(lat=p["lat"] + (fix["lat"] - p["lat"]) * w / (n + w), lon=p["lon"] + (fix["lon"] - p["lon"]) * w / (n + w),
                     n=min(n + w, 60))


# ---------------------------------------------------------------- what other skills ask
def known(name):
    """The place he means, as it is remembered, or None. A small model gives it with its ending: "eve", "yurda", "at home", "barışlara"."""
    name, own = _plain_place(name), [p["name"] for p in _load()["places"]]
    return name if name in own else next((p for p in sorted(own, key=len, reverse=True) if len(p) > 2 and re.fullmatch(
        r"%s['’]?\w{1,5}" % re.escape(p), name)), None)


def _plain_place(name):
    name = " ".join(str(name).replace("İ", "i").split()).lower()
    name = re.sub(r"^(?:(?:back|at|to|from|the|in|my(?! place)|benim) )+|(?:'?m)? (?:gelince|var[ıi]nca|d[öo]n[üu]nce|[çc][ıi]k[ıi]nca)$",
            "", name)
    return next((x for x, rx in _SAID if re.fullmatch(rx, name)), name)


def came(name, since):
    """Has he come to this place after that moment? (Being there already does not count.)"""
    at = _load()["at"]
    return bool(at) and at["name"] == name and at["since"] > since


def went(name, since):
    """Has he left it after that moment? Believed when a second position says so too, or none has taken it back for three minutes."""
    st = _load()
    at, left = st["at"], st["left"]
    return bool(at and left) and left["name"] == name != at["name"] and left["t"] > since and (
        at["to"] - left["t"] >= 45 or time.time() - left["t"] >= 180)


def away_from(spot, metres=80):
    """Is he somewhere else by now? None: nobody can tell."""
    fix = _load()["fix"]
    return None if not fix else _metres(spot, fix) > metres + min(fix["acc"], 60)


# ---------------------------------------------------------------- his night
GLANCE, TOGETHER = 180, 600       # uses of the phone within ten minutes that make less than three are a look at the clock
REST = 60 * 60                   # so long without a phone or a laptop may be sleep
AWAKE = 90 * 60                  # up for less than this in the night, and then he slept on


def sleep(st=None, now=None):
    """{"from", "to", "asleep": seconds, "up": [[from, to] when he was up in between]} of his last night, or None. It is read from the phone
    and the laptop: the long times in which neither was used. 1 Jan: 03:07 to 11:11, up for 23 minutes at eight."""
    from . import activity
    st, now = st or _load(), now or time.time()
    if st["slept"] and now - st["slept"]["to"] < 20 * 3600:
        return st["slept"]                                          # he has said it himself
    uses = [[a, now if b is None else b] for a, b in st["screen"]]
    laptop = [[s, e] for d in (now - 86400, now) for s, e, *_ in activity._load()["days"].get(activity._day(d), []) if e - s >= 60]
    awake = []
    for a, b in _joined(sorted(uses)):
        if awake and a - awake[-1][1] <= TOGETHER:
            awake[-1] = [awake[-1][0], b, awake[-1][2] + b - a]
        else:
            awake.append([a, b, b - a])
    glances = [a for a, b, used in awake if used < GLANCE]
    often = [[g, h] for g, h in zip(glances, glances[1:]) if h - g <= 45 * 60 and 7 <= _hour(g) < 22]       # by day two of them make one up
    awake = _joined(sorted([[a, b] for a, b, used in awake if used >= GLANCE] + laptop + often))
    rests = []
    for (_, a), (b, _) in zip(awake, awake[1:]):
        a = max([a] + [v["since"] for v in st["visits"] + [st["at"]] if v and v["name"] == "home" and a < v["since"] < min(b,
                a + 3 * 3600)])
        for g in glances if _hour(a) >= 20 or _hour(a) < 5 else ():          # a short look at it soon after the last use: still awake
            a = g if a < g <= a + 65 * 60 and g < b - 4 * 3600 else a
        b = min([g for g in glances if max(a, b - 35 * 60) < g < b] + [b])            # the look at the clock after which he got up
        b = _got_up(st, a, b)
        if b - a >= REST and not _elsewhere(st, a, b):
            rests.append([a, b])
    rests = [r for r in rests if now - r[1] < 20 * 3600]
    main = max((r for r in rests if r[1] - r[0] >= 2 * 3600 and _dark(*r) >= 2 * 3600), key=lambda r: _dark(*r), default=None)
    if not main:
        return None
    k, chain = rests.index(main), [main]
    for c, d in reversed(rests[:k]):                                # he had been up once in the middle of the night
        up = chain[0][0] - d
        if not (d - c >= 2 * 3600 and up <= 20 * 60 or d - c >= 3 * 3600 and up <= AWAKE) or 10 <= _hour(c) < 22.5:
            break                                                   # the evening before, in which he just had the phone aside, is no sleep
        chain.insert(0, [c, d])
    for c, d in rests[k + 1:]:                                      # he had been up in the morning and slept on
        if c - chain[-1][1] > 3600 or d - c < 3600 or not 3 <= _hour(c) < 11:
            break
        chain.append([c, d])
    asleep = sum(d - c for c, d in chain)
    short = asleep < (2 if 5 <= _hour(chain[-1][1]) < 12 else 3) * 3600         # two hours before midnight are an evening without the phone
    return None if short else {
        "from": chain[0][0], "to": chain[-1][1], "asleep": asleep, "up": [[p[1], q[0]] for p, q in zip(chain, chain[1:])]}


LONGEST = 12.5 * 3600


def doubtful(got):
    """So long nobody sleeps: a part of it was an evening or a morning without the phone. (Unless he said so himself.)"""
    return not got.get("said") and got["asleep"] > LONGEST


def _hour(t):
    d = datetime.datetime.fromtimestamp(t, config.TZ)
    return d.hour + d.minute / 60


def _dark(a, b):
    """Seconds of it between eleven at night and ten in the morning."""
    return sum(600 for t in range(int(a), int(b), 600) if not 10 <= _hour(t) < 23)


def _got_up(st, a, b):
    """The end of a time without the phone: when he went out before he took it up, he had been up half an hour before that. At night he may
    walk to the kitchen."""
    went = [v["since"] for v in st["visits"] + [st["at"]] if v and v["name"] != "home"] + [t for t in st["moves"] if 6 <= _hour(t) < 23]
    return min([b] + [max(a, t - 1800) for t in went if a + 1200 < t < b])


def _elsewhere(st, a, b):
    """In a lecture a phone lies still for hours too: was he at school or on his way most of that time, by day?"""
    rows = [v for v in st["visits"] + [st["at"]] if v and v["name"] != "home"]
    away = sum(max(0, min(b, v["to"]) - max(a, v["since"])) for v in rows)
    return 7 <= _hour((a + b) / 2) < 23 and away > (b - a) / 2


def still_up(now=None):
    """After midnight, and he has not slept yet: for him it is still the day before, and his "tomorrow" is the date of today."""
    now = now or time.time()
    d = datetime.datetime.fromtimestamp(now, config.TZ)
    if d.hour >= config.DAY_BEGINS:
        return False
    got = sleep(None, now)
    return not got or got["to"] < d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def night(st=None, now=None):
    """(from, to) of his last sleep, or None."""
    got = sleep(st, now)
    return (got["from"], got["to"]) if got else None


def about_sleep(now=None, st=None):
    """In words, for the prompt."""
    got = sleep(st, now)
    if not got:
        return ""
    if doubtful(got):
        return "From %s to %s he did not touch his phone; how much of it he slept you do not know, so name no number." % (
            _clock(got["from"], now), _clock(got["to"], now))
    up = "; up in between for %s at %s" % (", ".join(_long(b - a) for a, b in got["up"]), ", ".join(_clock(a, now) for a, b in got["up"])) \
        if got["up"] else ""
    return "He slept %s%s to %s, %s in all%s." % ("" if got.get("said") else "about ", _clock(got["from"], now), _clock(got["to"], now),
                                                  _long(got["asleep"]), up)


def i_slept(start: str, end: str) -> str:
    """He tells or corrects when he slept: "I went to bed at one", "saat 10'da kalktım", "no, I slept until nine". start and end:
    YYYY-MM-DDTHH:MM; take what he does not say from what is known of his night."""
    try:
        a, b = (datetime.datetime.fromisoformat(x.strip()).replace(tzinfo=config.TZ).timestamp() for x in (start, end))
    except ValueError:
        return "Error: use YYYY-MM-DDTHH:MM for both."
    if not 600 <= b - a <= 18 * 3600 or not time.time() - 36 * 3600 < b <= time.time() + 60:
        return "Error: that cannot be his last night. Ask him once more."
    _change(lambda st: st.update(slept={"from": a, "to": b, "asleep": b - a, "up": [], "said": True}))
    return "Noted: " + about_sleep()


def _joined(rows):
    out = []
    for a, b in rows:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


# ---------------------------------------------------------------- what Jarvis knows of it
def _now_line(st, now):
    fix, at, ph = st["fix"], st["at"], st["phone"]
    if not fix:
        return ""
    old = now - _heard(st) > SILENT
    move = ph.get("move", [None, 0])
    move = move[0] if now - move[1] < 1800 and move[0] not in (None, "still") else None
    where = ("at %s since %s" % (at["name"], _clock(at["since"])) if at["name"] else
             "out, %s" % move if move else "out, in the same place since %s" % _clock(at["since"]))
    if old:
        return "not heard of since %s; then he was %s" % (_clock(_heard(st)), where)
    out = [where + (" (%s)" % move if at["name"] and move else "")]
    if "battery" in ph:
        out.append("battery %d %%%s" % (ph["battery"][0], ", charging" if ph.get("charging", [False])[0] else ""))
    if ph.get("ringer", ["normal"])[0] != "normal":
        out.append("set to %s" % ph["ringer"][0])
    if ph.get("alarm", [0])[0] > now:
        out.append("next alarm %s" % datetime.datetime.fromtimestamp(ph["alarm"][0], config.TZ).strftime("%a %H:%M"))
    return "; ".join(out)


def NOW():
    st, now = _load(), time.time()
    line = _now_line(st, now) if st["on"] else ""
    if not line:
        return ""
    slept = about_sleep(now, st)
    return "HIS PHONE (so this is where he is): %s.%s" % (line, " " + slept if slept else "")


def _heard(st):
    """When his phone last told anything. At home its position does not change for hours."""
    return max([st["fix"]["t"]] + [v[1] for v in st["phone"].values()])


def rows():
    """For the Today box of his window."""
    st, out = _load(), []
    if not st["on"] or not st["fix"] or time.time() - _heard(st) > 12 * 3600:
        return []
    at = st["at"]
    out.append(("At %s since" % at["name"] if at["name"] else "Out since", _clock(at["since"] if at["name"] else _left(st))))
    slept = sleep(st)
    if slept:
        out.append(("Slept", "%s%g h" % ("" if slept.get("said") else "about ", round(slept["asleep"] / 1800) / 2)))
    steps = st["steps"].get(config.his_day(time.time()), 0)
    if steps >= 100:
        out.append(("Walked", "%s steps" % format(int(round(steps, -1)), ",")))
    return out


def _left(st):
    """When he left the last place he has named."""
    known = [v["to"] for v in st["visits"] if v["name"]]
    return known[-1] if known else st["at"]["since"]


def _street(fix):
    url = "https://nominatim.openstreetmap.org/reverse?" + urllib.parse.urlencode(
        {"format": "jsonv2", "lat": "%.5f" % fix["lat"], "lon": "%.5f" % fix["lon"], "zoom": 18})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "pocket-jarvis/2"}), timeout=6) as r:
        d = json.loads(r.read().decode("utf-8"))
    a = d.get("address") or {}
    street = " ".join(x for x in (a.get("road"), a.get("house_number")) if x)
    return ", ".join(x for x in (d.get("name"), street, a.get("suburb") or a.get("city") or a.get("town")) if x)[:150]


def his_phone() -> str:
    """Where he is right now, since when, the street, whether he is walking or in a vehicle, his phone's battery and next alarm, when he
    slept last, and where he has been today. Use it for every question about where he is or was, his way, his sleep or his phone."""
    st, now = _load(), time.time()
    if not st["on"]:
        return "He has switched this off. He can write: follow my phone."
    if not st["fix"]:
        return "His phone has not told where it is yet: the Home Assistant app on it sends nothing."
    out = [NOW()]
    try:
        what = "The street" if not (st["at"] or {}).get("name") else (          # at home he does not want to hear a street
            "The nearest street on the map, only if he asks for the street")
        out.append("%s: about %s (within %d m)." % (what, _street(st["fix"]), max(10, st["fix"]["acc"])))
    except Exception as e:
        log("where", "no street:", repr(e)[:100])
    seen = [v for v in st["visits"] if config.his_day(v["to"]) == config.his_day(now)][-12:]
    if seen:
        out.append("Before that today: %s." % "; ".join(
            "%s to %s %s" % (_clock(v["since"]), _clock(v["to"]), v["name"] or "a place without a name") for v in seen))
    steps = st["steps"].get(config.his_day(now), 0)
    if steps >= 100:
        out.append("He has walked about %d steps today." % round(steps, -1))
    out.append("Places he has named: %s." % (
        ", ".join(p["name"] for p in st["places"]) or "none; he can write \"this is home\" when he is there"))
    return "\n".join(out)


def name_this_place(name: str) -> str:
    """Remember the place where he is right now under a name (home, school, gym, his friend's name ...), when he says what this place is."""
    name = " ".join(re.sub(r"[^\w' -]", " ", str(name)).split())[:40].lower()
    name = _plain_place(name)
    if not name:
        return "Error: no name."

    def add(st):
        fix = st["fix"]
        if not st["on"] or not fix:
            return "Error: his phone has not told where it is yet."
        if time.time() - fix["t"] > 1800 or fix["acc"] > 150:
            return ("Error: the last position is %s old and exact to %d m, too little to remember it. He should open the Home Assistant "
                    "app for a moment and say it again." % (_long(time.time() - fix["t"]), fix["acc"]))
        st["places"] = [p for p in st["places"] if p["name"] != name] + [
            {"name": name, "lat": fix["lat"], "lon": fix["lon"], "n": _weight(fix["acc"])}]
        if st["at"]:
            st["at"]["name"] = name
        return "Remembered: this place is %s.%s" % (name, "" if fix["acc"] <= ROUGH else (
            " For now only to about %d m; it gets exact by itself while he is there." % fix["acc"]))
    return _change(add)


def forget_place(name: str) -> str:
    """Forget a place he has named."""
    name = known(name) or _plain_place(name)

    def drop(st):
        n = len(st["places"])
        st["places"] = [p for p in st["places"] if p["name"] != name]
        return "Forgotten." if len(st["places"]) < n else "There is no place with that name."
    return _change(drop)


# ---------------------------------------------------------------- what he can write
def _tr(text):
    return bool(re.search(r"buras[ıi]|takip|izle|konum", text, re.I))


def _cmd_here(text, m):
    said, tr = name_this_place(m.group("name")), _tr(text)
    if said.startswith("Error"):
        return ("Telefonunuzdan henüz yeterince net konum almadım efendim. Home Assistant uygulamasını bir kere açıp "
                "tekrar yazın." if tr else
                "I have no exact position from your phone yet, sir. Please open the Home Assistant app for a moment and tell me again.")
    rough = re.search(r"about (\d+) m;", said)
    if tr:
        return "Tamam efendim, burayı “%s” olarak hatırlayacağım.%s" % (m.group("name").strip(), (
            " Konum şu an yaklaşık %s m hata payıyla geliyor, siz buradayken kendim düzelteceğim." % rough.group(1)) if rough else "")
    return "Good, sir. I will remember this place as %s.%s" % (re.search(r" is ([^.]*)\.", said).group(1), (
        " Right now I know it to about %s m; I will correct that by myself while you are here." % rough.group(1)) if rough else "")


def _cmd_off(text, m):
    def off(st):
        st.update(on=False, fix=None, at=None, visits=[], phone={}, screen=[], stay=None, left=None, doubt=None, steps={},
                  slept=None, moves=[])
    _change(off)
    from . import shopping                                          # it asks this module where he is
    shopping.forget()
    return "Tamam efendim, telefonunuzu artık takip etmiyorum. Nerede olduğunuza dair her şeyi sildim." if _tr(text) else \
        "Very well, sir. I no longer follow your phone, and I have deleted where you were."


def _cmd_on(text, m):
    _change(lambda st: st.update(on=True))
    return "Tamam efendim, telefonunuzu takip ediyorum." if _tr(text) else "Very well, sir. I follow your phone again."


_HEY = r"^\W*(?:(?:hey |ok(?:ay)? )?jarvis\W+)?"
COMMANDS = [
    (re.compile(_HEY + r"(?:this (?:place )?is|here is|buras[ıi]) (?:my |the |benim )?(?P<name>%s)\W*$" % NAMED, re.I), _cmd_here),
    (re.compile(_HEY + r"(?:(?:don'?t|do not|stop) (?:follow|track)(?:ing)? (?:my phone|me)|"
                r"(?:telefonumu|beni|konumumu) (?:takip etme|izleme)|konum(?:u)? kapat)\W*$", re.I), _cmd_off),
    (re.compile(_HEY + r"(?:(?:follow|track) (?:my phone|me)(?: again)?|(?:telefonumu|beni|konumumu) (?:tekrar )?(?:takip et|izle)|"
                r"konum(?:u)? a[çc])\W*$", re.I), _cmd_on)]
TOOLS = [his_phone, name_this_place, forget_place, i_slept]
_ASKS = re.compile(r"\bwhere (?:am i|was i|have i been)\b|\bam i (?:at )?(?:home|school)\b|"
                   r"\b(?:when|what time) did i (?:get|come|arrive|leave|go) \w+|"
                   r"\bhow (?:long|much|well) (?:did|have) i (?:sle\w+|been (?:out|here|home))|\b(?:my )?phone'?s? battery\b|"
                   r"\bmy (?:next )?alarm\b|\bnerr?e?deyim\b|\bka[çc] saat uyu\w+|"
                   r"\bka[çc]ta (?:uyu|yat|kalk|[çc][ıi]k|geld)\w+|\b[şs]arj[ıi]m\b|\balarm[ıi]m\b", re.I)
AHEAD = [(lambda text: bool(_ASKS.search(text)), his_phone)]
RULE = ("WHERE HE IS: his phone tells you; it stands below and his_phone knows more. Let it shape what you say without being asked (he "
        "is out, so do not speak of the laptop; he has slept four hours), but do not recite it, and claim nothing that is not there.")


# ---------------------------------------------------------------- the door for Home Assistant
class Door(BaseHTTPRequestHandler):
    timeout = 10

    def do_POST(self):
        code = 200
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if self.path != "/phone" or not 0 < n <= 65536:
                code = 404
            else:
                req = json.loads(self.rfile.read(n).decode("utf-8"))
                if isinstance(req, dict):
                    hear(req)
        except Exception as e:
            log("where", "not understood:", repr(e)[:150])
            code = 400
        self.send_response(code)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def start(ctx):
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Door)
    threading.Thread(target=srv.serve_forever, daemon=True, name="where").start()
