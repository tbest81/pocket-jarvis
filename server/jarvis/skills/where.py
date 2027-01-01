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
SETTLED = 20 * 60                # so long in one spot, and the position tells more exactly where the place he is at really is
SILENT = 3 * 3600                # after so long without a word what the phone said is no longer "now"
MOVES = {"still": "still", "walking": "walking", "on_foot": "walking", "running": "running", "on_bicycle": "on a bicycle",
         "in_vehicle": "in a vehicle"}
PLACES = {"ev": "home", "evim": "home", "yurt": "home", "yurdum": "home", "dorm": "home", "okul": "school", "okulum": "school",
          "uni": "school", "university": "school",
          "üniversite": "school", "salon": "gym", "spor salonu": "gym", "kütüphane": "library", "iş": "work"}
NAMED = "home|school|gym|library|work|" + "|".join(PLACES)


def _load():
    st = storage.load(STATE, {})
    for key, empty in (("on", True), ("fix", None), ("at", None), ("visits", []), ("places", []), ("phone", {}), ("screen", []),
                       ("stay", None), ("left", None)):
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


def _clock(t):
    d, today = datetime.datetime.fromtimestamp(t, config.TZ), datetime.datetime.now(config.TZ)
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
    if state in ("unknown", "unavailable", "None", "") and "latitude" not in more:
        return
    if not _load()["on"]:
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
                                ("_next_alarm", "alarm", _time(state)), ("_steps_sensor", "steps", _number(state, 0, 1e8)),
                                ("_steps", "steps", _number(state, 0, 1e8)),
                                ("_ringer_mode", "ringer", state if state in ("normal", "vibrate", "silent") else None),
                                ("_is_charging", "charging", {"on": True, "off": False}.get(state))):
            if name.endswith(end) and value is not None:
                new = {key: [value, t], **({"walked": [True, t]} if value in ("walking", "running") else {})}
                _change(lambda st: st["phone"].update(new))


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
        at["to"] = fix["t"]
        if here:
            _settle(st, here, fix)
        return
    left = st["left"]
    if here and left and left["name"] == here and fix["t"] - left["t"] < AGAIN:
        st["at"], st["left"] = dict(left["at"], to=fix["t"]), None
        st["visits"] = [v for v in st["visits"] if v["since"] < st["at"]["since"]]
        return
    if at and at["name"]:
        st["left"] = {"name": at["name"], "t": fix["t"], "at": at}
    if at and (fix["t"] if at["name"] else at["to"]) - at["since"] >= 300:
        st["visits"] = [v for v in st["visits"] if v["to"] > fix["t"] - KEEP_VISITS] + [at]
    st["at"] = {"name": here, "since": fix["t"], "to": fix["t"], "lat": fix["lat"], "lon": fix["lon"]}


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
    """The place he means, as it is remembered, or None."""
    name = re.sub(r"^(?:my|the|benim) ", "", " ".join(str(name).split()).lower())
    name = PLACES.get(name, name)
    return name if any(p["name"] == name for p in _load()["places"]) else None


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
def night(st=None, now=None):
    """(from, to) of his last sleep: the longest time from the evening on in which neither the phone nor the laptop was used, where a look
    at the clock does not count. None when there was none, or it is long over."""
    from . import activity
    st, now = st or _load(), now or time.time()
    rows = [r for r in st["screen"] if r[1] is None or r[1] - r[0] >= 180 or r is st["screen"][-1]]
    laptop = [[s, e] for d in (now - 86400, now) for s, e, *_ in activity._load()["days"].get(activity._day(d), []) if e - s >= 60]
    used = sorted([[a, now if b is None else b] for a, b in rows] + laptop)
    best = None
    for (_, a), (b, _) in zip(_joined(used), _joined(used)[1:]):
        hour = datetime.datetime.fromtimestamp(a, config.TZ).hour
        if b - a >= 3 * 3600 and (hour >= 20 or hour < 9) and now - b < 20 * 3600 and (best is None or b - a > best[1] - best[0]):
            best = (a, b)
    return best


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
    old = now - max([fix["t"]] + [v[1] for v in ph.values()]) > SILENT
    move = ph.get("move", [None, 0])
    move = move[0] if now - move[1] < 1800 and move[0] not in (None, "still") else None
    where = ("at %s since %s" % (at["name"], _clock(at["since"])) if at["name"] else
             "out, %s" % move if move else "out, in the same place since %s" % _clock(at["since"]))
    if old:
        return "not heard of since %s; then he was %s" % (_clock(max([fix["t"]] + [v[1] for v in ph.values()])), where)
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
    slept = night(st, now)
    return "HIS PHONE (so this is where he is): %s.%s" % (line, " He slept about %s to %s, %s." % (
        _clock(slept[0]), _clock(slept[1]), _long(slept[1] - slept[0])) if slept else "")


def rows():
    """For the Today box of his window."""
    st, out = _load(), []
    if not st["on"] or not st["fix"] or time.time() - st["fix"]["t"] > 12 * 3600:
        return []
    at = st["at"]
    out.append(("At %s since" % at["name"] if at["name"] else "Out since", _clock(at["since"] if at["name"] else _left(st))))
    slept = night(st)
    if slept:
        out.append(("Slept", "about %g h" % (round((slept[1] - slept[0]) / 1800) / 2)))      # it is told by screens, not by him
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
        out.append("The street: %s (within %d m)." % (_street(st["fix"]), max(10, st["fix"]["acc"])))
    except Exception as e:
        log("where", "no street:", repr(e)[:100])
    today = datetime.datetime.fromtimestamp(now, config.TZ).date()
    seen = [v for v in st["visits"] if datetime.datetime.fromtimestamp(v["to"], config.TZ).date() == today][-12:]
    if seen:
        out.append("Before that today: %s." % "; ".join(
            "%s to %s %s" % (_clock(v["since"]), _clock(v["to"]), v["name"] or "a place without a name") for v in seen))
    out.append("Places he has named: %s." % (
        ", ".join(p["name"] for p in st["places"]) or "none; he can write \"this is home\" when he is there"))
    return "\n".join(out)


def name_this_place(name: str) -> str:
    """Remember the place where he is right now under a name (home, school, gym, his friend's name ...), when he says what this place is."""
    name = " ".join(re.sub(r"[^\w' -]", " ", str(name)).split())[:40].lower()
    name = PLACES.get(name, name)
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
    name = PLACES.get(str(name).strip().lower(), str(name).strip().lower())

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
        return ("Telefonundan henüz yeterince net konum almadım efendim. Home Assistant uygulamasını bir kere açıp tekrar yaz." if tr else
                "I have no exact position from your phone yet, sir. Please open the Home Assistant app for a moment and tell me again.")
    rough = re.search(r"about (\d+) m;", said)
    if tr:
        return "Tamam efendim, burayı “%s” olarak hatırlayacağım.%s" % (m.group("name").strip(), (
            " Konum şu an yaklaşık %s m hata payıyla geliyor, siz buradayken kendim düzelteceğim." % rough.group(1)) if rough else "")
    return "Good, sir. I will remember this place as %s.%s" % (re.search(r" is ([^.]*)\.", said).group(1), (
        " Right now I know it to about %s m; I will correct that by myself while you are here." % rough.group(1)) if rough else "")


def _cmd_off(text, m):
    def off(st):
        st.update(on=False, fix=None, at=None, visits=[], phone={}, screen=[], stay=None, left=None)
    _change(off)
    from . import shopping                                          # it asks this module where he is
    shopping.forget()
    return "Tamam efendim, telefonunu artık takip etmiyorum. Nerede olduğuna dair her şeyi sildim." if _tr(text) else \
        "Very well, sir. I no longer follow your phone, and I have deleted where you were."


def _cmd_on(text, m):
    _change(lambda st: st.update(on=True))
    return "Tamam efendim, telefonunu takip ediyorum." if _tr(text) else "Very well, sir. I follow your phone again."


_HEY = r"^\W*(?:(?:hey |ok(?:ay)? )?jarvis\W+)?"
COMMANDS = [
    (re.compile(_HEY + r"(?:this (?:place )?is|here is|buras[ıi]) (?:my |the |benim )?(?P<name>%s)\W*$" % NAMED, re.I), _cmd_here),
    (re.compile(_HEY + r"(?:(?:don'?t|do not|stop) (?:follow|track)(?:ing)? (?:my phone|me)|"
                r"(?:telefonumu|beni|konumumu) (?:takip etme|izleme)|konum(?:u)? kapat)\W*$", re.I), _cmd_off),
    (re.compile(_HEY + r"(?:(?:follow|track) (?:my phone|me)(?: again)?|(?:telefonumu|beni|konumumu) (?:tekrar )?(?:takip et|izle)|"
                r"konum(?:u)? a[çc])\W*$", re.I), _cmd_on)]
TOOLS = [his_phone, name_this_place, forget_place]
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
