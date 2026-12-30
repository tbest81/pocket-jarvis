"""Everything in one go: a post in one or both chats, the watcher, the decision, the order, the exchange; with failures at any call and
the process ending anywhere, also at every write to disk. What the trader really has is known, and so it can be said afterwards
whether the copies follow him. The reading of the posts is taken as right.

29 Dec: each part had passed its own test; together they still showed two trades he was told of ("Giriyorum") and that were never
entered: the same words as weeks before, and a restart just before the order went out."""
import asyncio
import datetime
import os
import re
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_autotrade as exchange  # noqa: E402
import test_faults as faults  # noqa: E402
from jarvis import llm, storage  # noqa: E402
from jarvis.skills import autotrade as at, bingx, copytrade as ct, telegram_watch as tw  # noqa: E402

COINS = {"INJ": exchange.INJ, "INIT": exchange.CHEAP}
CHATS = ("-1", "-2")
TOLD = re.compile("yarıda kaldım|açmadım|girmedim|hata|açılamadı|okuyamadım|eklemedim|kapatılamadı|kapatmadım|yapmadım|elle kapat|"
                  "kopyalamıyorum|yeni değil|dokunmadım|doğrulayamadım|hakkında yazdı")


class Chain(faults.World):
    def __init__(self, monkeypatch, seed, rate):
        self.jobs, self.posts, self.read, self.truth, self.current = [], {c: [] for c in CHATS}, {}, {}, 0
        self.write = storage.save
        super().__init__(monkeypatch, seed, rate)
        monkeypatch.setattr(ct, "time", at.time)
        monkeypatch.setattr(tw, "time", at.time)
        monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: self.jobs.append((fn, sym, notify, *a)))
        monkeypatch.setattr(bingx, "_get", lambda *a, **k: [])
        for name, value in {"_contract_rows": lambda: list(COINS.values()), "_prices": self.prices, "_read": self.reading,
                            "_talk": lambda *a: None}.items():
            monkeypatch.setattr(ct, name, value)
        ct._contracts.update(t=0.0, rows=[])
        monkeypatch.setattr(tw, "_sender", self.sender)

        async def now(fn, *a, **k):
            return fn(*a, **k)
        monkeypatch.setattr(tw.asyncio, "to_thread", now)
        for name, value in ((ct.STATE, {"signals": []}), (tw.STATE, dict.fromkeys(CHATS, 0)), (ct.DIARY, [])):
            self.write(name, value)
        monkeypatch.setattr(storage, "save", self.save)

    def restart(self):
        super().restart()
        tw._tries.clear()
        at._tried.clear()
        at._told_cut.clear()
        self.jobs.clear()
        self.now += 3
        at._born[0] = self.now

    def save(self, name, data):
        if name in (at.STATE, ct.STATE, tw.STATE) and not self.trouble and self.fault("died", "", "") == "died":
            if self.rnd.random() < .5:
                self.write(name, data)
            raise faults.Died()
        self.write(name, data)

    def prices(self):
        if self.fault("silent"):
            raise RuntimeError("no prices")
        return dict(self.ex.prices)

    def reading(self, parts, text, *a, **k):
        if self.fault("silent"):
            raise llm.LLMUnavailable("no model")
        return [dict(self.read[self.current])]

    def sender(self, m, chat):
        self.current = m.id
        return "alfa " + chat["title"]

    async def iter_messages(self, chat, min_id, limit):
        for m in sorted((m for m in self.posts[chat] if m.id > min_id), key=lambda m: -m.id)[:limit]:
            yield m

    async def download_media(self, m, file):
        return b"jpg"

    def post(self, chat, text, item):
        i = len(self.read) + 1
        self.read[i] = dict({"trader": "Alfa", "closed": False, "their_entry": None, "seen": None, "stop": None, "stop_pct": None,
                             "target": None, "leverage": None, "reason": "", "new": None, "size": None, "part": None, "pnl": None,
                             "misread": False, "model": "x"}, **item)
        self.posts[chat].append(types.SimpleNamespace(
            id=i, message=text, photo=bool(item.get("leverage")) or None, document=None, file=None, grouped_id=None, sender_id=7,
            chat_id=int(chat), is_reply=False, reply_to=None, date=datetime.datetime.fromtimestamp(self.now, datetime.timezone.utc)))

    def look(self, n=1):
        for _ in range(n):
            for chat in CHATS:
                try:
                    asyncio.run(tw._check(self, {"id": int(chat), "title": "group"}, chat, None, self.said.append))
                except faults.Died:
                    self.restart()
            while self.jobs:
                fn, sym, notify, *a = self.jobs.pop(0)
                try:
                    at._run(fn, sym, notify, *a)
                except faults.Died:
                    self.restart()
            try:
                at._cut_off(self.said.append)
            except faults.Died:
                self.restart()
            self.rounds(1)

    def follow(self):
        """The trader does one thing and tells it, in trouble; then a calm quarter of an hour; then: do the copies follow him?"""
        rnd, ex = self.rnd, self.ex
        coin = rnd.choice(list(COINS))
        sym, side = coin + "-USDT", self.truth.get(coin)
        price = ex.prices[sym] = float("%.4g" % (ex.prices[sym] * rnd.uniform(.95, 1.05)))
        what = rnd.choice(["part", "close", "close"]) if side else "open"
        side = side or rnd.choice(["short", "long"])
        pos, before = (sym, side), ex.pos.get((sym, side), 0)
        if what == "open":
            text = "$%s %s" % (coin, side)                         # the same words every time
            item = dict(new=True) if rnd.random() < .4 else dict(new=True, their_entry=price, seen=price, leverage=10.0)
        else:
            text = coin + (" yarısını kapattım" if what == "part" else " kapattım")
            item = dict(closed=True, part=.5 if what == "part" else None)
        self.truth[coin] = None if what == "close" else side
        ex.fill, self.said[:], self.calm = rnd.random() < .7, [], False
        for n, chat in enumerate(rnd.sample(CHATS, 2)):            # told in both; the second time later
            self.now += n * rnd.choice([20, 200, 1000])
            self.post(chat, text, dict(item, name=coin + "USDT", side=side))
            self.look(1 + n * rnd.randrange(3))
        self.calm, self.trouble = True, 0
        self.look(30)
        now, held, told = ex.pos.get(pos, 0), "%s|%s" % pos in at.held(), bool(TOLD.search(" ".join(self.said)))
        self.now += rnd.choice([4000, 20000, 90000, 900000])
        return what, bool(now), [text for text, wrong in (
            ("he closed, the copy is open", what == "close" and now),
            ("not entered and not told", what == "open" and not now and not told),
            ("not cut and not told", what == "part" and before and now > before * .75 and not told),
            ("too big", now * price > 200 / 9 * 1.1),
            ("a position nobody looks after", now and not held),
            ("no stop", now and not at._covers(at._guards(sym, side, ex.hedge), now)),
        ) if wrong]


@pytest.mark.parametrize("rate, seeds", [(0, 15), (.04, 45)])
def test_the_copies_follow_the_trader_whatever_happens(monkeypatch, rate, seeds):
    wrong, opened, done = [], 0, 0
    for seed in range(seeds):
        with monkeypatch.context() as m:
            w = Chain(m, seed, rate)
            for i in range(14):
                what, inside, found = w.follow()
                done += what == "open"
                opened += what == "open" and inside
                wrong += ["seed %d step %d %s: %s %s" % (seed, i, what, f, w.said) for f in found]
    storage.save(at.STATE, None)
    storage.save(ct.STATE, None)
    assert not wrong, "\n".join(wrong[:8])
    assert opened == done if not rate else opened > done * .5
