#!/usr/bin/env python3
"""An invented life against the real code, minute by minute: sleep, lectures, the shop, films, a phone that is not always heard of,
WhatsApp or Google that do not answer, restarts, damaged files. What is true is known here, and what Jarvis believes and does is compared
with it.

    python3 tests/simulate.py [seed] [days] [first day] [damage]        (test_simulate.py runs a short one)

It is a program of its own because it turns the clock: nothing else may run beside it. Nobody is written to or called, and no model is
asked: a few rules answer in its place."""
import collections
import datetime as _dt
import json
import os
import random
import re
import socket
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SEED, DAYS = (int(x) for x in (sys.argv[1:3] + ["1", "7"][len(sys.argv[1:3]):]))
START = sys.argv[3] if len(sys.argv) > 3 else "2027-01-04"
DAMAGE = "damage" in sys.argv
rnd = random.Random(SEED)
os.environ.update(JARVIS_DATA=tempfile.mkdtemp(), JARVIS_SECRETS=tempfile.mkdtemp(), JARVIS_TZ="Europe/Rome", JARVIS_HEARTBEAT_URL="",
                  JARVIS_TRADERS="Alfa=alfa;Beta=beta")
sys.path.insert(0, os.path.dirname(HERE))
_find = socket.getaddrinfo


def _only_here(host, *a, **k):
    if host in (None, "", "localhost", "::1") or str(host).startswith("127."):
        return _find(host, *a, **k)
    raise OSError("the story asks nobody outside")


class _Nobody(socket.socket):
    def connect(self, address):
        raise ConnectionRefusedError("and nobody in the house: the real Jarvis may run here")


socket.getaddrinfo, socket.socket = _only_here, _Nobody
for _name in [k for k in os.environ if k.lower().endswith("_proxy")]:
    del os.environ[_name]


# ---------------------------------------------------------------- the clock
class Clock:
    now, real = 0.0, time.time


class Datetime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(Clock.now, tz)


time.time, time.sleep, _dt.datetime = (lambda: Clock.now), (lambda s: None), Datetime
from jarvis import brain, config, llm, notify, registry, storage  # noqa: E402
from jarvis.skills import activity, briefing, foresight, life, mail, manners, mind, phone, reminders, school  # noqa: E402
from jarvis.skills import shopping, spending, telegram_watch, weather, welcome, where, window  # noqa: E402

LOG = []
for mod in [m for name, m in sys.modules.items() if name.startswith("jarvis")]:
    if callable(getattr(mod, "log", None)):
        mod.log = lambda *a: LOG.append(" ".join(map(str, a)))
registry.load()


def at(day, hour):
    """A time on a day of the story; an hour over 24 is the night after it."""
    d = _dt.date.fromisoformat(START) + _dt.timedelta(days=day + int(hour // 24))
    h = hour % 24
    return Datetime(d.year, d.month, d.day, int(h), int(h * 60 % 60), int(h * 3600 % 60), tzinfo=config.TZ).timestamp()


def clock(t):
    return Datetime.fromtimestamp(t, config.TZ).strftime("%a %d %b %H:%M")


# ---------------------------------------------------------------- the world outside
sent, calls, problems, count = [], [], [], collections.Counter()
up = types.SimpleNamespace(whatsapp=True, google=True, calling=False)


def problem(kind, text):
    count[kind] += 1
    if count[kind] <= 5:
        problems.append("%s %s: %s" % (clock(Clock.now), kind, text[:250]))


def _ring(say, why):
    answered = not sleeping(Clock.now) and rnd.random() < .7
    calls.append((Clock.now, why, answered))
    phone._write({"t": Clock.now, "by": "jarvis", "why": why, "say": say, "answered": answered,
            **({} if answered else {"no": "no answer"})})
    return answered, "", True


SHOPS = [{"name": "Supermarket", "kind": "supermarket", "box": [45.003, 7.003, 45.0031, 7.0031], "hours": "", "street": ""}]
notify._post = lambda text: up.whatsapp and (sent.append((Clock.now, text)) or True)
notify.to_pc = lambda text: None
phone.on_the_phone, phone.ring = (lambda: up.calling), _ring
where._street, briefing._brief = (lambda fix: "Main Street 1"), (lambda: "Good morning, sir.")
weather.brief, mail.unread, shopping._fetch = (lambda: (7, "rain", 60)), (lambda: 3), (lambda cell: SHOPS)
ctx = types.SimpleNamespace(notify=notify.whatsapp, sure=notify.sure)
phone.start(ctx)


def tomorrow(hour):
    d = Datetime.fromtimestamp(Clock.now, config.TZ)
    day = d.date() + _dt.timedelta(days=0 if d.hour < config.DAY_BEGINS else 1)
    return Datetime(day.year, day.month, day.day, hour, tzinfo=config.TZ).timestamp()


def iso(t):
    return t and Datetime.fromtimestamp(t, config.TZ).strftime("%Y-%m-%dT%H:%M")


RULES = [(re.compile(rx, re.I), tool, args) for rx, tool, args in (          # what a model would do with his sentences
    (r"(\d+) dk sonra (ara|hat)", "set_reminder", lambda m: {"when": "+" + m[1], "text": "x", "call": m[2] == "ara"}),
    (r"yarın (\d+) da beni uyandır", "set_reminder", lambda m: {          # some look at the calendar: after midnight that is a day late
        "when": iso(tomorrow(int(m[1])) + (86400 if Datetime.fromtimestamp(Clock.now, config.TZ).hour < 5 and rnd.random() < .5 else 0)),
        "text": "uyan", "call": True}),
    (r"her gün (\d+) de", "set_reminder", lambda m: {                     # and some forget that it is to come again
        "when": iso(tomorrow(int(m[1]))), "text": "su iç", **({"repeat": "day"} if rnd.random() < .5 else {})}),
    (r"(\w+) bitmiş", "need_to_buy", lambda m: {"things": m[1]}), (r"hepsini aldım", "bought", lambda m: {"things": "all"}),
    (r"markete (\d+) euro", "spent", lambda m: {"amount": float(m[1]), "what": "market"}),
    (r"sus biraz", "be_quiet", lambda m: {"hours": 3}),
    (r"eve gelince (\w+)", "remind_at", lambda m: {"place": "home", "text": m[1]}),
    (r"görev ekle: (.+)", "add_task", lambda m: {"text": m[1]}))]
plans, prompts = [], []                                                      # [(his sentence, what a model notes of it)], [length of each]


def _reply(text=None, *tools):
    return types.SimpleNamespace(text=text, function_calls=[types.SimpleNamespace(name=n, args=a, id=None) for n, a in tools],
                                 candidates=[types.SimpleNamespace(content=llm.content("model", text or "-"))]), "m"


def _model(contents, *, models, deadline_s, config_obj=None, hedge_after=None):
    if not up.google:
        raise llm.LLMUnavailable("down")
    if isinstance(contents[0], str):
        talk = contents[0].split("What he said (")[-1]
        return _reply("oops" if rnd.random() < .03 else json.dumps({"new": [x for said, x in plans if said in talk], "over": []}))
    parts = contents[-1].parts
    if getattr(parts[-1], "function_response", None):
        return _reply("Tamam, sir.")
    prompts.append(len(config_obj.system_instruction))
    for rx, tool, args in RULES:
        m = rx.search(parts[0].text or "")
        if m:
            return _reply(None, (tool, args(m)))
    return _reply("Anladım, sir.")


llm.race = _model

# ---------------------------------------------------------------- his days
HOME, SCHOOL, PARK, SHOP = (45.0, 7.0), (45.012, 7.02), (45.02, 6.99), (45.00305, 7.00305)
WALK = 12 * 60
SCREENS = [("study", "lecture, integrals", 300), ("video", "YouTube", 200), ("jarvis", "code", 60), ("video", "a film or series", 9999),
           ("study", "exercises", 120), ("chat", "WhatsApp", 60), ("trading", "BingX", 60)]


def _day(n):
    weekday = (_dt.date.fromisoformat(START) + _dt.timedelta(days=n)).weekday()
    d = types.SimpleNamespace(wake=at(n, rnd.uniform(7, 9.5) if weekday < 5 and rnd.random() < .5 else rnd.uniform(9.5, 12.8)), out=[])
    d.bed = at(n, rnd.choice([rnd.uniform(22.8, 25), rnd.uniform(25, 28.3), rnd.uniform(26, 28)]))
    t = (d.wake - at(n, 0)) / 3600 + rnd.uniform(.6, 1.6)
    if weekday < 5 and rnd.random() < .8:
        d.out.append((at(n, t), at(n, t + rnd.uniform(2.5, 6)), SCHOOL))
        t = (d.out[-1][1] - at(n, 0)) / 3600 + rnd.uniform(.5, 2)
    if rnd.random() < .5:
        d.out.append((at(n, t + .2), at(n, t + .2 + rnd.uniform(.25, .5)), SHOP))
        t += 1.2
    if rnd.random() < .25 and t < 20:
        d.out.append((at(n, max(t, 19.5)), at(n, rnd.uniform(22, 24.5)), PARK))
    return d


days = [_day(n) for n in range(DAYS + 1)]
ways = [(a, b, spot) for d in days for a, b, spot in d.out]
again = {}                                                                   # nights in which he is up once in the morning and sleeps on
for n in range(DAYS):
    a = days[n + 1].wake - rnd.uniform(2, 3.2) * 3600
    if rnd.random() < .2 and days[n + 1].wake - days[n].bed > 6.5 * 3600 and Datetime.fromtimestamp(a, config.TZ).hour >= 5:
        again[n] = (a, a + rnd.uniform(10, 35) * 60)


def sleeping(t):
    for n in range(DAYS):
        if days[n].bed <= t < days[n + 1].wake:
            return not (n in again and again[n][0] <= t < again[n][1])
    return t < days[0].wake


def moving(t):
    return any(a - WALK <= t < a or b <= t < b + WALK for a, b, _ in ways)


def spot(t):
    for a, b, there in ways:
        if a <= t < b:
            return there
        share = (t - a + WALK) / WALK if a - WALK <= t < a else 1 - (t - b) / WALK if b <= t < b + WALK else None
        if share is not None:
            return tuple(h + (x - h) * share for h, x in zip(HOME, there))
    return HOME


def _laptop():
    """[(from, to, what is in front, is the app open)]: in the evening, at home."""
    out = []
    for n in range(DAYS):
        t = max([b + WALK for _, b, _ in days[n].out] + [days[n].wake + 3600]) + rnd.uniform(5, 60) * 60
        end, app = min(days[n].bed - rnd.uniform(5, 40) * 60, at(n, 28)), rnd.random() < .85
        while t < end - 1800:
            what = rnd.choice(SCREENS)
            till = min(t + rnd.uniform(20, 170 if what[2] == 9999 else 70) * 60, end)
            out.append((t, till, what, app))
            t = till + (rnd.uniform(20, 120) * 60 if rnd.random() < .25 else 0)
    return out


laptop = _laptop()


def _phone():
    """[[from, to]]: when its screen is on."""
    out, t, ends = [], days[0].wake + 120, sorted([d.bed for d in days] + [b for _, b in again.values()])
    while t < at(DAYS, config.DAY_BEGINS):
        if sleeping(t):
            n = next(n for n in range(DAYS) if days[n].bed <= t < days[n + 1].wake)
            t = again[n][0] + 30 if n in again and t < again[n][0] else days[n + 1].wake + rnd.uniform(0, 12) * 60
            continue
        till, bed = t + rnd.choice([40, 90, 200, 400, 900]), next(x for x in ends if x > t)
        out.append([t, min(till, bed)])
        busy = spot(t) == SCHOOL or any(a <= t < b for a, b, *_ in laptop)
        t = till + rnd.uniform(2, 90 if busy else 35) * 60
        if t >= bed and till < bed - 600:                                     # it goes to bed with him
            out.append([bed - rnd.uniform(1, 8) * 60, bed - 20])
    for n in range(DAYS):                                                     # and in some nights he looks at the clock
        t = rnd.uniform(days[n].bed + 1800, days[n + 1].wake - 1800)
        if rnd.random() < .35 and sleeping(t):
            out.append([t, t + rnd.uniform(5, 60)])
    merged = []
    for a, b in sorted(x for x in out if x[1] > x[0]):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return merged


screen = _phone()
SAYS = ["selam naber", "hava nasıl", "süt bitmiş", "ekmek bitmiş", "hepsini aldım", "markete 12 euro verdim", "20 dk sonra hatırlat",
        "15 dk sonra ara beni", "görev ekle: çamaşır yıka", "redoks konusunu bitirdim", "bugün ne yaptım", "what should i study",
                "ben geldim",
        "i'm back", "teşekkürler", "eve gelince ödevi hatırlat", "what is the weather like tomorrow", "bu ay ne kadar harcadım",
        "kaç saat uyudum", "yarın 9 da beni uyandır", "çok yoruldum ya", "how was my day", "what did i miss", "sus biraz ya"]
WILL = [("dişçiye gidiyorum", "Dişçi"), ("arkadaşlarla sinemaya gidiyoruz", "Sinema"), ("berbere gidicem", "Berber"), ("maça gidiyoruz",
        "Maç")]
asked_for = []                                                               # [(when, is it a call)]: reminders in so many minutes
every_day = []                                                               # from when on he wants to drink water at eleven


def talk():
    said = rnd.choice(SAYS) if every_day or not up.google else "her gün 11 de su içmeyi hatırlat"
    if rnd.random() < .12:
        said, what = rnd.choice(WILL)
        when = tomorrow(rnd.randint(13, 21))
        said = "yarın saat %d gibi %s" % (Datetime.fromtimestamp(when, config.TZ).hour, said)
        plans.append((said, {"what": "%s, %s" % (what, clock(when)), "when": iso(when), "ask": iso(when + 7200),
                             "question": "%s nasıl geçti, sir?" % what}))
    reply = brain.ask(said, via=rnd.choice([None, None, None, "pc-voice", "call", "pc"]))
    if "went wrong" in reply or "çalışmadı" in reply or reply in (brain.HONEST_FAIL, brain.HONEST_FAIL_TR):
        problem("answer", "%r -> %r" % (said, reply))
    m = re.match(r"(\d+) dk sonra (\w+)", said)
    if m and up.google:
        asked_for.append((Clock.now + 60 * int(m[1]), m[2] == "ara"))
    if said.startswith("yarın 9") and up.google:
        asked_for.append((tomorrow(9), True))
    if said.startswith("her gün") and up.google:
        every_day.append(tomorrow(11))


# ---------------------------------------------------------------- what his phone and his laptop send
class Phone:
    on, move, steps, battery, told, arrives, leap, next = False, "still", 5000, 90.0, 0.0, 0.0, 0.0, 0

    def says(self, entity, state, t=None):
        now = Clock.now
        Clock.now = t or now
        where.hear({"entity": entity, "state": state, "attributes": {}, "changed": Clock.now}, Clock.now)
        Clock.now = now

    def fix(self, off=0):
        acc, here = rnd.choice([8, 12, 15, 20, 40]), spot(Clock.now)
        self.told = Clock.now
        where.hear({"entity": "device_tracker.phone", "state": "not_home", "changed": Clock.now, "attributes": {
            "latitude": here[0] + (rnd.gauss(0, acc / 2.5) + off) / 111195, "longitude": here[1] + rnd.gauss(0, acc / 2.5) / 78600,
            "gps_accuracy": acc}}, Clock.now)

    def minute(self, now, n):
        while self.next < len(screen) and screen[self.next][0] <= now:
            a, b = screen[self.next]
            if not self.on:
                self.says("binary_sensor.phone_interactive", "on", a)
                self.on = True
            if b > now:
                break
            self.says("binary_sensor.phone_interactive", "off", b)
            self.on, self.next = False, self.next + 1
        move = "walking" if moving(now) else "still"
        if move != self.move:
            self.move, self.arrives = move, now + rnd.uniform(1, 4) * 60 if move == "still" else 0.0
            self.says("sensor.phone_detected_activity", move)
        self.steps += rnd.randint(80, 120) if move == "walking" else 0
        steps[config.his_day(now)] = steps.get(config.his_day(now), 0) + (100 if move == "walking" else 0)
        self.battery = max(3, min(100, self.battery + (1.0 if sleeping(now) else -.09)))
        if n % 10 == 0:
            self.says("sensor.phone_steps_sensor", str(self.steps))
            self.says("sensor.phone_battery_level", str(int(self.battery)))
            self.says("binary_sensor.phone_is_charging", "on" if sleeping(now) else "off")
        if self.leap and now > self.leap:
            self.leap = 0.0
            self.fix()
        elif not self.leap and move == "still" and rnd.random() < .0008:       # its position jumps away for some minutes
            self.leap = now + rnd.uniform(3, 9) * 60
            self.fix(rnd.choice([-1, 1]) * rnd.uniform(300, 900))
        elif move == "walking" and n % 2 == 0 or self.arrives and now > self.arrives or now - self.told > rnd.uniform(5, 40) * 60:
            self.arrives = 0.0 if now > self.arrives else self.arrives
            self.fix()


steps, at_laptop, studied = {}, collections.Counter(), collections.Counter()


class Laptop:
    """What laptop/activity.py makes of a day (it has tests of its own)."""
    next, began, done, now_ = 0, None, [], None

    def minute(self, now):
        while self.next < len(laptop) and laptop[self.next][1] <= now:
            self.next += 1
        row = laptop[self.next] if self.next < len(laptop) else None
        here = row if row and row[0] <= now else None
        if here and here[3] and self.began is None:
            self.began = now
        if self.began is None:
            return
        if self.now_ and (not here or self.now_[2:] != list(here[2][:2])):
            self.done, self.now_ = self.done + [self.now_], None
        if here:
            self.now_ = self.now_ or [now - 60, now, *here[2][:2]]
            self.now_[1] = now
            day = config.his_day(now)
            at_laptop[day] += 60
            studied[day] += 60 * (here[2][0] == "study")
        activity._route_activity({"spans": self.done + ([self.now_] if self.now_ else []), "since": self.began})
        self.done = []
        if not here and (not row or row[0] - now > 3 * 3600):
            self.began = None


# ---------------------------------------------------------------- Jarvis's own threads
briefed = {"learned": None, "tries": 0}


def _follow():
    for item in storage.load(reminders.REM, []):
        if item.get("sent_at") and not item.get("over"):
            what = phone.next_ring(item, Clock.now)
            if what == "over":
                reminders._mark(item["id"], over=item.get("told", True) or reminders._unanswered(item))
            elif what == "ring":
                reminders._ringing.acquire(blocking=False)
                return reminders._ring(item, Clock.now)


def _shop():
    if where._load()["fix"]:
        shopping._learn(where._load()["fix"], Clock.now)
    shopping.look(ctx.notify)


THREADS = [("reminders", reminders._places), ("reminders", lambda: reminders._tick(ctx)), ("calls", _follow), ("shopping", _shop),
           ("activity", lambda: activity._tick(ctx, Clock.now)), ("mind", mind.read), ("mind", lambda: mind.ask(ctx.notify)),
           ("mind", lambda: mind._tidy(Clock.now)), ("foresight", lambda: foresight.look(ctx.notify)),
           ("briefing", lambda: briefing._tick(ctx, briefed, Datetime.now(config.TZ)))]


PLAIN = ("yarın ne var", "bugün ne var", "bu hafta ne var", "hatırlatmalarım", "görevlerim", "ne almam lazım", "sınavlarım",
         "kaç saat uyudum", "neredeyim", "alarmım kaçta", "aklında ne var", "bugün ne yaptım", "what's tomorrow",
         "what did i do today")                                                                             # skills/known.py


def _look_at_everything():
    "".join(registry.rules())
    for part in (life.NOW, window._day, welcome.while_away, welcome.welcome, spending.spending, where.his_phone):
        part()
    for said in PLAIN:
        reply = brain.ask(said, store=False)
        if "çalışmadı" in reply or not reply.strip():
            problem("plain", "%s -> %s" % (said, reply))


def _restart():
    for kept in (manners._last_why, shopping._next_try):
        kept.clear()
    welcome._shown.update(start=None, line=None)
    brain._talk.update(at=None, rows=[])


def _damage():
    names = [x for x in os.listdir(config.DATA) if x.endswith(".json") and x not in (where.STATE, school.FILE)]
    storage.write_text(rnd.choice(names), rnd.choice(["", "{", "[1,", "\0\0"]))


# ---------------------------------------------------------------- is it true?
nights, checked = [], set()


def _check_night(now):
    for n in range(DAYS):
        bed, wake = days[n].bed, days[n + 1].wake
        if n in checked or now < wake + 5400:
            continue
        checked.add(n)
        got = where.sleep(None, now)
        hidden = any(not app and a < bed and b > (got or {"from": bed})["from"] for a, b, _, app in laptop)       # nobody could know it
        if not hidden:
            off = max(abs(got["from"] - bed), abs(got["to"] - wake)) / 60 if got else 999
            nights.append(off)
            if off > 90:
                problem("sleep", "true %s to %s, he says %s" % (clock(bed), clock(wake), got and (clock(got["from"]), clock(got["to"]))))


def _check_place(now):
    believed = where._load()["at"]
    if believed and not his_phone.leap and not any(moving(now - 60 * k) for k in range(0, 31, 3)):
        count["places looked at"] += 1
        if (believed["name"] == "home") != (spot(now) == HOME):
            problem("place", "he is %s, and Jarvis says %s" % ("at home" if spot(now) == HOME else "out", believed["name"]))


def _check_the_end():
    mine = [(t, kind) for t, kind, _ in spoken_up]
    for day, n in collections.Counter(config.his_day(t) for t, _ in mine).items():
        if n > manners.MOST:
            problem("too often", "%s: %d times" % (day, n))
    for (a, _), (b, kind) in zip(mine, mine[1:]):
        if b - a < manners.GAP - 60 and config.his_day(a) == config.his_day(b):
            problem("too close together", kind)
    for t, kind in mine:
        hour = Datetime.fromtimestamp(t, config.TZ).hour
        if hour < 9 or hour >= (24 if kind == "evening" else 23):
            problem("at night", "%s %s" % (kind, clock(t)))
        if kind != "alarm" and any(a <= t < b and t - a > 300 and what[0] == "study" and app for a, b, what, app in laptop):
            problem("while he studies", "%s %s" % (kind, clock(t)))
    for line in LOG:
        if re.search(r"loop error|failed|left out|no state from|no note from|not read ahead", line) and not re.search(
                r"WhatsApp send failed|briefing failed", line):
            problem("log", line)
    for when, call in [x for x in asked_for if x[0] < Clock.now - 600]:
        told = [t for t, *_ in calls] if call else [t for t, x in sent if x.startswith(("Reminder", "Hatırlatıyorum"))]
        count["reminders"] += 1
        count["reminders late"] += not any(-61 <= t - when <= 120 for t in told)
    for n in range(DAYS) if every_day and not DAMAGE else ():          # (a damaged list of reminders is lost)
        want, came = at(n, 11), [t for t, x in sent if x.endswith(": su iç") and at(n, 0) <= t < at(n, 24)]
        if every_day[0] - 60 <= want < Clock.now - 7200 and (len(came) != 1 or not want - 60 <= came[0] <= want + 7200):
            problem("daily", "%s: %s" % (clock(want), ", ".join(map(clock, came)) or "nothing came"))
    for day, n in list(steps.items())[-13:]:
        got = where._load()["steps"].get(day, 0)
        if n > 300 and abs(got - n) > .15 * n + 250:
            problem("steps", "%s: %d, and Jarvis says %d" % (day, n, got))
    for day in list(at_laptop)[-activity.KEEP_DAYS:]:
        tot = activity.totals(activity.spans(day))
        if abs(sum(tot.values()) - at_laptop[day]) > .05 * at_laptop[day] + 400 or abs(tot.get("study", 0) - studied[day]) > 900:
            problem("laptop", "%s: %d min, %d studied; Jarvis says %s" % (day, at_laptop[day] / 60, studied[day] / 60, tot))


# ---------------------------------------------------------------- the story
his_phone, his_laptop, spoken_up = Phone(), Laptop(), []
_say = manners.say


def _noted(send, kind, text, now=None, **k):
    said = _say(send, kind, text, now, **k)
    if said:
        spoken_up.append((now or Clock.now, kind, text))
    return said


def main():
    began = Clock.real()
    manners.say = _noted
    telegram_watch._info["state"] = ""
    first = _dt.date.fromisoformat(START)
    storage.save(school.FILE, [{"title": "Chemistry exam", "date": str(first + _dt.timedelta(days=5)), "note": "09:00"},
                               {"title": "Calculus exam", "date": str(first + _dt.timedelta(days=11)), "note": "14:30"}])
    Clock.now = days[0].wake - 3600
    his_phone.fix()
    where.name_this_place("home")
    talks, no_whatsapp, no_google, n = days[0].wake + 1800, 0.0, 0.0, 0
    while Clock.now < at(DAYS, 4):
        Clock.now += 60
        now, n = Clock.now, n + 1
        his_phone.minute(now, n)
        his_laptop.minute(now)
        no_whatsapp = now + rnd.uniform(2, 90) * 60 if now > no_whatsapp and rnd.random() < .0004 else no_whatsapp
        no_google = now + rnd.uniform(2, 60) * 60 if now > no_google and rnd.random() < .0004 else no_google
        up.whatsapp, up.google, up.calling = now > no_whatsapp, now > no_google, rnd.random() < .002
        if rnd.random() < .0006:
            _restart()
        if DAMAGE and rnd.random() < .0004:
            _damage()
        if now >= talks and not sleeping(now) and up.whatsapp:
            for _ in range(rnd.choice([1, 1, 2, 3])):
                talk()
                Clock.now += 15
            talks = now + rnd.uniform(10, 240) * 60
        for name, job in THREADS:
            try:
                job()
            except Exception as e:
                problem("crash", "%s: %r" % (name, e))
        if n % 20 == 0:
            try:
                _look_at_everything()
            except Exception as e:
                problem("crash", "looking at everything: %r" % e)
            _check_night(now)
        if n % 7 == 0:
            _check_place(now)
    _check_the_end()
    print("seed %d, %d days in %.0f s: %d messages, %d calls, said by himself %s" % (
        SEED, DAYS, Clock.real() - began, len(sent), len(calls), dict(collections.Counter(k for _, k, _ in spoken_up))))
    print("nights right within half an hour: %d of %d; places wrong: %d of %d; reminders late: %d of %d; the longest prompt: %d letters" % (
        sum(x <= 30 for x in nights), len(nights), count["place"], count.pop("places looked at", 0), count.pop("reminders late", 0),
        count.pop("reminders", 0), max(prompts, default=0)))
    print("PROBLEMS: %s" % (json.dumps(count) if count else "none"))
    print("\n".join("  " + x for x in problems))


if __name__ == "__main__":
    main()
