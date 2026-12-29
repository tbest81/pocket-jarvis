"""Does the copying keep old and new trades, and the two chats, apart? A made-up trader whose real positions are known opens, adds,
cuts, closes (or never says how it ended) and starts again on the same coin; half of it is told a second time in the other
chat, minutes to hours later, sometimes with the entry of another account. The real copytrade.auto() decides, a small
exchange carries it out, and every step is compared with the truth. The reading itself is taken as right here.

29 Dec: with the code of that morning 1 step in 71 did something wrong with money; now it is about 1 in 2000."""
import collections
import contextlib
import heapq
import marshal
import os
import random
import sys
import time as real_time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis.skills import autotrade, bingx, copytrade as ct  # noqa: E402

START = 1.79e9


class Memory:
    """storage.py in RAM: the simulation reads and writes the state some ten thousand times."""
    def __init__(self):
        self.kept = {}

    @contextlib.contextmanager
    def lock(self, name):
        yield

    def load(self, name, default=None):
        return marshal.loads(self.kept[name]) if name in self.kept else default

    def save(self, name, data):
        self.kept[name] = marshal.dumps(data)


class World:
    def __init__(self, monkeypatch, seed):
        self.rnd, self.now, self.queue, self.n = random.Random(seed), START, [], 0
        self.coins = ["K%02d" % i for i in range(30)]
        self.price = {c: 10 ** self.rnd.uniform(-3, 3) for c in self.coins}
        self.held, self.did, self.wrong, self.done = {}, [], [], collections.Counter()
        self.trade, self.last, self.passed = {}, {}, {}
        clock = types.ModuleType("time")
        clock.__dict__.update(real_time.__dict__)
        clock.time = lambda: self.now
        for name, value in {"time": clock, "storage": Memory(), "_account": lambda: [], "_equity": lambda: 200.0, "_talk": lambda *a: None,
                            "_contract_rows": lambda: [{"symbol": c + "-USDT"} for c in self.coins],
                            "_prices": lambda: {c + "-USDT": p for c, p in self.price.items()},
                            "_read": lambda *a, **k: [dict(self.reading)]}.items():
            monkeypatch.setattr(ct, name, value)
        for name, value in {"submit": self.submit, "note": lambda: "auto", "mode": lambda: "live", "blocked": lambda s: False,
                            "_load": lambda: {"held": {k: dict(h) for k, h in self.held.items()}, "mode": "live", "closing": {}}}.items():
            monkeypatch.setattr(autotrade, name, value)
        monkeypatch.setattr(bingx, "_get", lambda *a, **k: [])
        for c in self.coins:
            self.at(self.rnd.uniform(0, 5 * 86400), self.open, c)

    def submit(self, actions, notify):
        """What autotrade does with it: open only what is not held, add only to what is held, close and cut only what is held."""
        for a in actions:
            if a[0] in ("open", "again", "add"):
                p, key = a[1], "%s|%s" % (a[1]["symbol"], a[1]["side"])
                kind = a[0] if a[0] != "again" else "add" if key in self.held else "open"
                far = p.get("their_entry") and abs(p["price"] / p["their_entry"] - 1) > autotrade.SLIPPAGE
                if (kind == "add") == (key in self.held) and p.get("stop") and not (kind == "open" and far):
                    self.held.setdefault(key, {"trader": p["trader"]})
                    self.did.append("entry " + p["side"])
            elif "%s|%s" % (a[1], a[2]) in self.held:
                self.did.append(a[0])
                if a[0] == "close":
                    del self.held["%s|%s" % (a[1], a[2])]

    # ------------------------------------------------------------ the trader
    def at(self, seconds, what, *a):
        self.n += 1
        heapq.heappush(self.queue, (self.now + seconds, self.n, what, a))

    def run(self, trades):
        while self.done["open"] < trades:
            t, _, what, a = heapq.heappop(self.queue)
            self.now = max(self.now, t)
            what(*a)

    def pause(self):
        return self.rnd.choice([self.rnd.uniform(1200, 7200), self.rnd.uniform(7200, 4 * 86400)])

    def open(self, c):
        self.price[c] *= 2.718 ** self.rnd.gauss(0, .15)
        t = self.trade[c] = {"coin": c, "side": "short" if self.rnd.random() < .75 else "long", "entry": self.price[c], "open": True,
                             "chat": self.rnd.choice("AB"), "added": False}
        self.tell(t, "open", t["entry"], t["entry"], picture=self.rnd.random() < .8)
        self.at(self.pause(), self.go_on, t)

    def go_on(self, t):
        c, x = t["coin"], self.rnd.random()
        self.price[c] *= 2.718 ** self.rnd.gauss(0, .06)
        if x < .3:
            self.tell(t, "update", t["entry"], self.price[c])
        elif x < .45 and not t["added"]:
            t.update(entry=(t["entry"] + self.price[c]) / 2, added=True)
            self.tell(t, "add", t["entry"], self.price[c], picture=True)
        elif x < .55:
            self.tell(t, "part", t["entry"], None)
        elif x < .85:
            t["open"] = False
            self.tell(t, "close", t["entry"], None)
            return self.at(self.rnd.choice([self.rnd.uniform(600, 7200), self.rnd.uniform(7200, 6 * 86400)]), self.open, c)
        else:                                                 # never told: the copy was stopped out, or it is still there
            t["open"] = False
            self.passed.update({(c, "A"): self.now + 1, (c, "B"): self.now + 1})
            if self.rnd.random() < .7:
                self.held.pop("%s-USDT|%s" % (c, t["side"]), None)
            return self.at(self.rnd.uniform(3600, 10 * 86400), self.open, c)
        self.at(self.pause(), self.go_on, t)

    def tell(self, t, what, entry, seen, picture=None, second=False):
        c, rnd = t["coin"], self.rnd
        chat = t["chat"] if not second else "B" if t["chat"] == "A" else "A"
        picture = rnd.random() < .85 if picture is None or second else picture
        words = {"open": ["%s " + t["side"], "%s " + t["side"] + " açtım"], "add": ["%s ekleme yaptım"],
                 "part": ["%s yarısını kapattım"], "update": ["%s güncelleme, taşımaya devam", "%s güzel gidiyor"],
                 "close": ["%s kapattım", "%s stop oldu"]}[what]
        text = rnd.choice(words) % c + (", ilk buraya yazıyorum" if what == "open" and not second and rnd.random() < .3 else "")
        if second and rnd.random() < .4:
            entry *= rnd.uniform(.997, 1.003) if rnd.random() < .7 else rnd.uniform(.975, 1.025)        # another account
        new = {"open": [True, True, None] if picture else [True], "add": [None, None, False, True]}.get(what, [None, False])
        self.reading = {"name": c + "USDT", "side": t["side"], "closed": what == "close", "trader": "Alfa",
                        "part": .5 if what == "part" else None, "their_entry": entry if picture else None,
                        "seen": seen if picture else None, "new": rnd.choice(new), "leverage": 10.0, "stop": None,
                        "stop_pct": None, "target": None, "reason": "", "size": None, "pnl": None, "misread": False}
        if not second:
            self.done[what] += 1
            self.passed[(c, chat)] = self.now                 # within one chat nobody tells old news after newer ones
        self.did, held = [], "%s-USDT|%s" % (c, t["side"]) in self.held
        ct.auto(["card"] if picture else [], text, "alfa", lambda m: None, src=chat)
        self.compare(t, what, second, held, "%s in chat %s%s, %r" % (what, chat, " again" if second else "", self.did))
        if not second and what != "update" and rnd.random() < .5:
            other = (c, "B" if chat == "A" else "A")
            usual = [(5, 900)] * 16 + [(900, 7200)] * 3 + [(7200, 6 * 3600)]
            wait = rnd.uniform(*rnd.choice(usual))
            when = self.last[other] = max(self.now + wait, self.last.get(other, 0) + 5)
            self.at(when - self.now, self.repeat, t, what, entry, seen, other, self.now)

    def repeat(self, t, what, entry, seen, chat, planned):
        if planned >= self.passed.get(chat, 0):
            self.tell(t, what, entry, seen, second=True)

    def compare(self, t, what, second, held, line):
        entries, live = [d for d in self.did if d.startswith("entry")], self.trade[t["coin"]]["open"]
        if not second:
            t["told " + what] = t.get("told " + what, 0) + 1
        t["entries"], t["cuts"] = t.get("entries", 0) + len(entries), t.get("cuts", 0) + self.did.count("reduce")
        wrong_way = entries and (not live or set(entries) != {"entry " + t["side"]})
        if entries and t["entries"] > 1 + t.get("told add", 0) or wrong_way:
            self.wrong.append("entered: " + line)
        if "close" in self.did and live and (second or what != "close"):
            self.wrong.append("closed a trade that goes on: " + line)
        if "reduce" in self.did and t["cuts"] > t.get("told part", 0):
            self.wrong.append("cut once too often: " + line)
        if what == "close" and not second and "%s-USDT|%s" % (t["coin"], t["side"]) in self.held:
            self.wrong.append("not closed: " + line)
        if what == "open" and not second and not held and not entries:
            self.done["missed"] += 1


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_old_and_new_trades_and_the_two_chats_are_kept_apart(monkeypatch, seed):
    w = World(monkeypatch, seed)
    w.run(500)
    steps = sum(w.done[k] for k in ("open", "add", "part", "close"))
    assert steps > 1000 and len(w.wrong) <= 2, "\n".join(w.wrong)
    assert w.done["missed"] <= 5
