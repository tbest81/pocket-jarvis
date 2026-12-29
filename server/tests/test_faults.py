"""What if BingX is busy, silent or answers nonsense, or the server dies in the middle of a job? A small exchange fails at random:
a call is not answered, is carried out but its answer lost, is refused as "busy", the list of positions comes back empty, or the
process ends right there and starts again. When it is calm again everything must be where it belongs.

29 Dec, 14400 steps: before that day a stop larger than the position after every cut, now nothing of this list."""
import os
import random
import sys
import time as real_time
import types
import urllib.error

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_autotrade as exchange  # noqa: E402
from jarvis import storage  # noqa: E402
from jarvis.skills import autotrade as at, bingx, copytrade  # noqa: E402

SYM, KEY, POS = "INJ-USDT", "INJ-USDT|short", ("INJ-USDT", "short")


class Died(BaseException):
    """The process ended here."""


class World:
    def __init__(self, monkeypatch, seed, rate=.08):
        self.rnd, self.rate, self.calm, self.trouble = random.Random(seed), rate, True, 0
        self.ex, self.now, self.said, self.restarts = exchange.Ex(hedge=seed % 2 == 0), 1.8e9, [], 0
        clock = types.ModuleType("time")
        clock.__dict__.update(real_time.__dict__)
        clock.time, clock.sleep = lambda: self.now, self.wait
        for name, value in {"time": clock, "_call": self.call, "_creds": lambda: ("k", "s"), "WAIT": 6,
                            "_book": lambda s: (self.ex.prices[s] * .999, self.ex.prices[s])}.items():
            monkeypatch.setattr(at, name, value)
        monkeypatch.setattr(bingx, "_positions", self.positions)
        monkeypatch.setattr(copytrade, "_equity", lambda: 200.0)
        monkeypatch.setattr(copytrade, "_contract_rows", lambda: [exchange.INJ])
        storage.save(at.STATE, {"mode": "live"})
        self.restart()

    def wait(self, seconds):
        self.now += seconds

    def restart(self):
        self.restarts += 1
        for memory in (at._missing, at._bare, at._stops, at._fitted, at._locks):
            memory.clear()

    def fault(self, *kinds):
        if self.calm:
            return None
        if self.trouble:                                          # it often lasts for some calls
            self.trouble -= 1
            return "busy"
        if self.rnd.random() > self.rate:
            return None
        self.trouble = self.rnd.randrange(1, 12) if self.rnd.random() < .3 else 0
        return self.rnd.choice(kinds)

    def call(self, method, path, params=None):
        for last in (False, False, True) if method == "GET" else (True,):
            f = self.fault("silent", "lost", "busy", "died")
            if f == "busy":
                raise at.BingXError(110500, "Order system busy")
            if f == "lost" or f == "died" and self.rnd.random() < .5:
                self.ex.call(method, path, params)
            if f == "died":
                raise Died()
            if not f:
                return self.ex.call(method, path, params)
            if last:
                raise urllib.error.URLError("timed out")

    def positions(self):
        f = self.fault("silent", "empty", "empty")
        if f and f != "empty":
            raise RuntimeError("no answer")
        return [] if f else self.ex.positions()

    def job(self, fn, *a):
        try:
            at._run(fn, SYM, self.said.append, *a)
        except Died:
            self.restart()

    def rounds(self, n):
        for _ in range(n):
            for look in (at._recover, at._reclose, at._sync):
                try:
                    look(self.said.append)
                except Died:
                    self.restart()
                except Exception:
                    pass
            self.now += 30

    def step(self, i, seed):
        """One thing the trader does, in trouble; then ten calm minutes; then what is wrong."""
        ex, rnd = self.ex, self.rnd
        before = ex.pos.get(POS, 0)
        price = ex.prices[SYM] = round(ex.prices[SYM] * rnd.uniform(.93, 1.07), 3)
        what, most, stop = rnd.choice(["stopped", "add", "cut", "close"]) if before else "open", before, round(price * 1.9 + i / 10, 3)
        ex.fill, self.calm, self.said[:] = rnd.random() < .6, False, []
        if what in ("open", "add"):
            most += 200 * .12 / price * at.SLACK * 1.03 + .05
            plan = exchange.plan(kind=what, entry=price, stop=stop, weight=.12, cap=9, post="%d-%d" % (seed, i))
            self.job(at._open, plan, self.said.append)
        elif what == "cut":
            self.job(at._reduce, SYM, "short", .5, self.said.append)
        elif what == "close":
            at._wish(SYM, "short", "Alfa kapattı")
            self.job(at._close, SYM, "short", self.said.append, "Alfa kapattı")
        else:
            ex.stopped()
        self.rounds(rnd.randrange(4))
        self.calm, self.trouble = True, 0
        self.rounds(20)
        now, held = ex.pos.get(POS, 0), KEY in at.held()
        return what, [text for text, wrong in (
            ("an entry order was left waiting", any(o["type"] == "LIMIT" and o["status"] == "NEW" for o in ex.orders.values())),
            ("larger than planned", now > most),
            ("a position nobody looks after", now and not held),
            ("taken for open", held and not now),
            ("not closed", now and what in ("close", "stopped")),
            ("no stop", now and not at._covers(at._guards(SYM, "short", ex.hedge), now)),
        ) if wrong]


@pytest.mark.parametrize("start", [0, 1, 2])
def test_after_any_trouble_everything_is_where_it_belongs(monkeypatch, start):
    wrong, done, restarts = [], [], 0
    for seed in range(start, 150, 3):
        with monkeypatch.context() as m:
            w = World(m, seed)
            for i in range(12):
                what, found = w.step(i, seed)
                done.append(what)
                wrong += ["seed %d step %d %s: %s %s" % (seed, i, what, f, w.said) for f in found]
            restarts += w.restarts - 1
    storage.save(at.STATE, None)
    assert not wrong, "\n".join(wrong[:10])
    assert restarts > 40 and min(done.count(x) for x in ("open", "add", "cut", "close", "stopped")) > 40
