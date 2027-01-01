"""Whatever Jarvis tells him to write must do what was said when he writes it at once. Random trades of both traders, positions he
opens and closes by hand, his own commands; every "trade gir ..." and "trade kapat ..." in a message, in "trade durum" and in the
line the model gets is then tried on a copy of the world. Until 29 Dec "trade gir COIN" stood under trades it refused."""
import copy
import os
import random
import re
import subprocess
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_autotrade as exchange  # noqa: E402
from jarvis import brain, registry, storage  # noqa: E402
from jarvis.skills import autotrade as at, bingx, copytrade as ct, market  # noqa: E402

COINS = {"INJ": 20.0, "INIT": .2418, "ETH": 3000.0}          # one ETH order is more than his trade size: never possible
RULES = {"INJ": exchange.INJ, "INIT": exchange.CHEAP, "ETH": exchange.ETH}
SUGGESTED = re.compile(r"trade (gir|kapat) (%s)((?: (?:long|short|alfa|beta))*)" % "|".join(COINS))
FILES = (at.STATE, ct.STATE, ct.DIARY)


class World:
    def __init__(self, m, seed):
        self.rnd, self.ex, self.now, self.said, self.jobs, self.theirs, self.n = random.Random(seed), exchange.Ex(
            hedge=bool(seed % 2)), 1.8e9, [], [], {}, 0
        self.ex.prices = {c + "-USDT": p for c, p in COINS.items()}
        clock = types.SimpleNamespace(**{k: getattr(at.time, k) for k in ("strftime", "localtime")}, time=lambda: self.now,
                                      time_ns=lambda: int(self.now * 1e9) + self.rnd.randrange(10**6), sleep=self.sleep)
        for mod in (at, ct, market):
            m.setattr(mod, "time", clock)
        m.setattr(at, "_call", lambda *a: self.ex.call(*a))
        m.setattr(at, "_creds", lambda: ("key", "secret"))
        m.setattr(at, "_book", lambda sym: (self.ex.prices[sym], self.ex.prices[sym]))
        m.setattr(at, "_spawn", lambda fn, sym, notify, *a: self.jobs.append((fn, sym, notify) + a))
        m.setattr(at, "_notify_later", [self.said.append])
        m.setattr(bingx, "_positions", lambda: self.ex.positions())
        m.setattr(bingx, "_get", lambda *a, **k: [])
        m.setattr(ct, "_equity", lambda: 200.0)
        m.setattr(ct, "_contract_rows", lambda: list(RULES.values()))
        m.setattr(ct, "_prices", lambda: dict(self.ex.prices))
        m.setattr(ct, "_read", lambda *a, **k: [dict(self.item)] if self.item else [])
        for name, st in zip(FILES, ({"mode": "live"}, {"signals": []}, [])):
            storage.save(name, st)

    def sleep(self, seconds):
        self.now += seconds

    def work(self):
        while self.jobs:
            at._run(*self.jobs.pop(0))
        for job in (at._recover, at._reclose, at._sync) * 5:
            job(self.said.append)
            self.now += 10
        while self.jobs:
            at._run(*self.jobs.pop(0))

    def post(self, who, coin, what):
        """One post of a trader."""
        rnd, price = self.rnd, self.ex.prices[coin + "-USDT"]
        his = self.theirs.setdefault((who, coin), {"side": rnd.choice(["long", "short"]), "entry": price})
        far, card = float("%.5g" % (price * (1.4 if his["side"] == "short" else .6))), True
        self.item = {"name": coin, "side": his["side"], "closed": False, "trader": who, "their_entry": None, "seen": price, "stop": None,
                     "stop_pct": None, "target": None, "leverage": 10.0, "reason": "", "new": None, "size": None, "part": None,
                     "pnl": None, "misread": False, "model": "x"}
        if what in ("açtım", "tekrar açtım"):
            his["entry"] = price
            self.item.update(their_entry=price, new=True, stop=far)
        elif what == "ekleme yaptım":
            his["entry"] = float("%.5g" % ((his["entry"] + price) / 2))
            self.item.update(their_entry=his["entry"])
        elif what == "güzel gidiyor":                                                       # nothing to read in it
            card = self.item = None
        else:
            card = False
            self.item.update(closed=True, part=.3 if "%" in what else None)
            if not self.item["part"]:
                del self.theirs[who, coin]
        self.n += 1
        ct.auto(["card"] if card else [], "$%s %s %s" % (coin, his["side"], what), "trader_" + who.lower(), self.said.append,
                src=who, uid="%s/%d" % (who, self.n))
        self.work()

    def step(self):
        """Something happens; gives back everything he can read then."""
        rnd = self.rnd
        self.now += rnd.choice([60, 4000, 20000, 50000])
        self.said.clear()
        self.ex.fill = rnd.random() < .7
        for sym in self.ex.prices:
            self.ex.prices[sym] = float("%.5g" % (self.ex.prices[sym] * rnd.uniform(.985, 1.015)))
        coin, who, mode = rnd.choice(list(COINS)), rnd.choice(["Alfa", "Beta"]), rnd.random()
        if mode < .1:                                                                        # his own hand
            side = rnd.choice(["long", "short"])
            if "%s-USDT|%s" % (coin, side) not in at.held():
                self.ex.pos[coin + "-USDT", side] = 0 if self.ex.pos.get((coin + "-USDT", side)) else 50
        elif mode < .4:
            command = rnd.choice(["trade gir", "trade gir " + coin, "trade gir " + coin, "trade kapat " + coin, "trade unut " + coin])
            self.said.append(brain.ask(command, store=False))
            self.work()
        else:
            self.post(who, coin, rnd.choice(["ekleme yaptım", "%30 kapattım", "kapattım", "tekrar açtım", "güzel gidiyor"]) if (
                who, coin) in self.theirs else "açtım")
        bingx._last.update(positions=(self.now, self.ex.positions()), balance=(self.now, {"equity": 200.0}))
        market._board.update(crypto={s[:-5]: (p, 0.0) for s, p in self.ex.prices.items()}, crypto_t=self.now)
        return self.said + ([brain.ask("trade durum", store=False), ct.NOW()] if rnd.random() < .3 else [])

    def tried(self, verb, coin, more):
        """Writes the command and gives back whether it did it; then everything is as before."""
        kept = copy.deepcopy(self.ex.__dict__), [storage.load(f, None) for f in FILES], self.now
        self.said, answers = [], self.said
        at._notify_later[0] = self.said.append

        def coins():
            return sum(q for (sym, _), q in self.ex.pos.items() if sym == coin + "-USDT")
        before = coins()
        self.said.append(brain.ask("trade %s %s%s" % (verb, coin, more), store=False))
        self.work()
        done = coins() > before if verb == "gir" else coins() < before
        said, self.said = self.said, answers
        at._notify_later[0] = self.said.append
        self.ex.__dict__.update(kept[0])
        for name, st in zip(FILES, kept[1]):
            storage.save(name, st)
        self.now = kept[2]
        for memory in (at._missing, at._bare, at._stops, at._fitted):
            memory.clear()
        return done, said


@pytest.mark.parametrize("start", [0, 1, 2])
def test_every_command_he_is_told_to_write_does_it(monkeypatch, start):
    registry.load()
    tried, wrong = {"gir": 0, "kapat": 0}, []
    for seed in range(start, 75, 3):
        with monkeypatch.context() as m:
            w = World(m, seed)
            for _ in range(16):
                for text in w.step():
                    for verb, coin, more in dict.fromkeys(SUGGESTED.findall(text)):
                        done, said = w.tried(verb, coin, more)
                        tried[verb] += 1
                        if not done and "uzaklaşmış" not in said[-1]:                       # (just at the 3% limit)
                            wrong.append("seed %d: %s\n  -> trade %s %s%s: %s" % (seed, text, verb, coin, more, said))
    assert not wrong, "\n".join(wrong[:5])
    assert tried["gir"] > 40 and tried["kapat"] > 5, tried


@pytest.fixture
def asked(monkeypatch):
    """What reaches the model; a command never does."""
    reached = []
    registry.load(["market", "bingx", "autotrade", "copytrade", "reminders"])
    monkeypatch.setattr(brain, "answer", lambda text, *a: reached.append(text) or "the model")
    monkeypatch.setattr(at, "_creds", lambda: ("k", "s"))
    storage.save(at.STATE, {"mode": "live"})
    yield reached
    registry.load()                                          # the other tests want all of them


@pytest.mark.parametrize("text", ["trade dur", "jarvis trade dur", "Hey Jarvis, trade dur", "lütfen trade dur", "hemen trade dur",
                                  "ok kanka trade dur!"])
def test_his_name_or_a_please_in_front_changes_nothing(asked, text):
    assert "durdu" in brain.ask(text, store=False) and at.mode() == "off" and not asked


def test_what_only_looks_like_a_command_does_nothing(asked):
    for text in ("alo burda trade dur", "bence artık trade kapat ZEC", "trade dur ya kardeşim yeter artık"):
        assert "Bu komutu anlamadım, hiçbir şey" in brain.ask(text, store=False) and at.mode() == "live" and not asked
    for text in ("Jarvis'le uğraşıyorum", "trade dur ne demek?", "Jarvis nasılsın"):
        assert brain.ask(text, store=False) == "the model"
    assert asked == ["Jarvis'le uğraşıyorum", "trade dur ne demek?", "nasılsın"]


def test_a_full_disk_does_not_keep_a_position_open(asked, monkeypatch):
    """Until 30 Dec "trade kapat" answered "I cannot reach my brain" then, and nothing was closed."""
    storage.save(at.STATE, {"mode": "live", "held": {
        "INJ-USDT|short": {"entries": 1, "notional": 20, "trader": "Alfa", "stop": 40, "risk": 1}}})
    jobs = []
    monkeypatch.setattr(at, "_spawn", lambda fn, sym, *a: jobs.append((fn, sym)))

    def full(name, text):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(storage, "write_text", full)
    monkeypatch.setattr(storage, "append_line", full)
    assert "Kapatıyorum: INJ SHORT" in brain.ask("trade kapat") and jobs == [(at._close, "INJ-USDT")]
    at.submit([("close", "INJ-USDT", "short", "Alfa")], print)
    assert jobs == [(at._close, "INJ-USDT")] * 2


def test_a_trader_is_known_by_his_short_name_too(tmp_path):
    """The names are read at the start, so this needs a Jarvis of its own: one whose traders' accounts are called differently."""
    code = """import sys; sys.path.insert(0, %r)
from jarvis import registry
from jarvis.skills import copytrade as ct
for said in ("trade takip beta", "trade takip Alfa", "trade takip beta_77", "trade kasa beta 2m", "trade takip gamma"):
    print(*[fn(said, rx.search(said)) for rx, fn in ct.COMMANDS if rx.search(said)][:1])
print(ct._load()["follow"], ct._load()["bank"])""" % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, JARVIS_DATA=str(tmp_path), JARVIS_TRADERS="Alfa=alfa_the_first;Beta=beta_77")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60).stdout.strip().split("\n")
    assert ["sadece %s" % who in line for who, line in zip(("Beta", "Alfa", "Beta"), out)] == [True] * 3
    assert "Beta'nun kasasını 2.000.000" in out[3] and out[4] == "" and out[5] == "['Beta'] {'Beta': 2000000.0}"
