"""The history tool: downloading, reading with a budget, rebuilding positions, and the simulation on made-up candles
whose results can be worked out by hand. No network."""
import datetime
import json
import os
import shutil
import sys
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import trader_history as th  # noqa: E402
from jarvis import llm  # noqa: E402
from jarvis.skills import copytrade as ct  # noqa: E402

T0 = 1_790_000_000_000 // th.HOUR * th.HOUR
H = th.HOUR


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    shutil.rmtree(th.DIR, ignore_errors=True)
    th._memo.clear()
    monkeypatch.setattr(th.time, "sleep", lambda s: None)
    yield
    shutil.rmtree(th.DIR, ignore_errors=True)


def item(name="AUSDT", side="short", trader="Alfa", **kw):
    return dict({"name": name, "side": side, "closed": False, "trader": trader, "their_entry": 100.0, "seen": None,
                 "stop": None, "stop_pct": None, "target": None, "leverage": 10.0, "reason": "", "new": None, "size": None,
                 "part": None, "pnl": None, "misread": False}, **kw)


def reads(*rows):
    return [{"id": str(i), "t": T0 + h * H, "items": [it]} for i, (h, it) in enumerate(rows)]


def resolve(name):
    return name.replace("USDT", "-USDT")


def candles(*closes, high=None):
    """Hourly candles from T0; high: {index: a spike}."""
    return [[T0 + i * H, c, (high or {}).get(i, c), c, c] for i, c in enumerate(closes)]


def built(ps, rows, now):
    for p in ps:
        assert th.measure(p, rows, now)
    return ps


# ---------------------------------------------------------------- positions
def test_posts_become_positions_with_additions_cuts_and_closes():
    ps = th.positions(reads((0, item(size=1000.0)), (1, item(size=1010.0)), (2, item(their_entry=110.0, size=3000.0, seen=120.0)),
                            (3, item(their_entry=110.0, size=1500.0)), (3, item(part=0.5)),
                            (4, item(closed=True)), (5, item(closed=True)), (6, item(size=500.0))), resolve)
    assert [k for _, k, _ in ps[0]["events"]] == ["open", "add", "cut", "close"]          # the cut told twice counts once
    assert ps[0]["peak"] == 3000 and ps[0]["closed"] == T0 + 4 * H and len(ps) == 2


def test_misread_cards_other_traders_and_unknown_coins_are_left_out():
    assert th.positions(reads((0, item(misread=True)), (1, item(trader="Ali")), (2, item(closed=True))), resolve) == []
    assert th.positions(reads((0, item())), lambda n: None) == []


def test_a_close_read_the_wrong_way_round_and_a_second_entry():
    ps = th.positions(reads((0, item(seen=100.1)), (5, item(their_entry=130.0, seen=130.1, stop=150.0)),
                            (6, item(their_entry=160.0, seen=90.0)), (9, item(side="long", closed=True))), resolve)
    assert len(ps) == 1 and [k for _, k, _ in ps[0]["events"]] == ["open", "again", "close"] and ps[0]["plans"][T0 + 5 * H] == (150, 130)


def test_the_reader_is_told_what_is_open(monkeypatch):
    monkeypatch.setattr(th, "_resolve", resolve)
    rs = reads((0, item()), (1, item("BUSDT")), (2, item("BUSDT", closed=True)))
    text = th._open_now(rs, T0 + 9 * H)
    assert "- Alfa: A short, entry 100.00" in text and ": B " not in text and th._open_now(rs, T0) == ""


# ---------------------------------------------------------------- measurements
def test_a_trade_ends_where_the_stop_they_named_was_reached():
    """24 Dec: a long they had stopped out in July was counted as still open and 80% down."""
    rows = candles(100, 110, 100, 300, high={1: 125})
    (p,) = built(th.positions(reads((0, item(stop=120.0))), resolve), rows, T0 + 3 * H)
    assert p["hit"] == T0 + H and p["result"] == pytest.approx(-0.2) and p["hours"] == 1


def test_every_entry_is_measured_from_its_own_price():
    """24 Dec: Alfa's two worst shorts were compared with their LAST entry and dropped as misread."""
    rows = candles(100, 300, 600, 500, 400)
    ps = th.positions(reads((0, item()), (2, item(their_entry=600.0, seen=600.0, stop=700.0, size=50.0)), (4, item(closed=True))), resolve)
    a, b = built(th.legs(built(ps, rows, T0 + 4 * H)), rows, T0 + 4 * H)
    assert ps[0]["first"] == 100 and a["result"] == pytest.approx(-3) and a["against"] == pytest.approx(5) and not a["again"]
    assert b["result"] == pytest.approx(1 / 3) and b["again"] and b["stop"] == 700 and b["events"][0][2] == 50 and a["stop"] is None


def test_a_stop_named_later_counts_only_from_then_on():
    rows = candles(100, 130, 110, 100, 125)
    rs = reads((0, item()), (3, item(stop=120.0)))
    (p,) = built(th.legs(th.positions(rs, resolve)), rows, T0 + 4 * H)
    assert p["hit"] == T0 + 4 * H


def test_what_they_took_off_on_the_way_counts_at_its_price():
    rows = candles(100, 50, 200)
    (p,) = built(th.positions(reads((0, item()), (1, item(part=0.8)), (2, item(closed=True))), resolve), rows, T0 + 2 * H)
    assert p["result"] == pytest.approx(0.8 * 0.5 - 0.2 * 1.0)


def test_the_market_comparison():
    p = {"t": T0, "hit": None, "closed": T0 + H, "side": "short"}
    assert th._market(p, candles(100, 90), T0 + H) == pytest.approx(0.1)
    assert th._market(p, candles(100, 90, 80, 70), T0 + 3 * H) == pytest.approx(0.1)          # only until it was closed


def test_an_addition_belongs_to_the_entry_before_it():
    rs = reads((0, item()), (1, item(their_entry=600.0, seen=600.0)), (2, item(part=0.5)))
    a, b = th.legs(th.positions(rs, resolve))
    assert [k for _, k, _ in a["events"]] == ["open"] and [k for _, k, _ in b["events"]] == ["open", "cut"]


def test_a_price_that_does_not_fit_leaves_the_trade_out():
    rows = candles(3, 3)
    (p,) = th.positions(reads((0, item())), resolve)
    assert not th.measure(p, rows, T0 + H) and "first" not in p


def test_result_and_worst_move_against_a_short():
    rows = candles(100, 110, 150, 90, high={2: 160})
    (p,) = built(th.positions(reads((0, item()), (3, item(closed=True))), resolve), rows, T0 + 3 * H)
    assert p["against"] == pytest.approx(0.6) and p["result"] == pytest.approx(0.1) and p["hours"] == 3


def test_the_entry_hour_itself_is_not_counted_against_the_trade():
    rows = candles(100, 90, high={0: 200})
    (p,) = built(th.positions(reads((0, item()), (1, item(closed=True))), resolve), rows, T0 + H)
    assert p["against"] == 0


def test_the_account_must_have_survived_the_deepest_fall():
    rows = candles(100, 90, 150, 80)
    ps = built(th.positions(reads((0, item(size=1000.0)), (3, item(closed=True))), resolve), rows, T0 + 3 * H)
    low, peak = th.account_needed(ps, {"A-USDT": rows}, T0 + 3 * H)
    assert low == pytest.approx(600) and peak == pytest.approx(1500)                       # +100 -> -500


def test_an_addition_is_bought_at_its_own_price():
    rows = candles(100, 200, 200, 150)
    ps = built(th.positions(reads((0, item(size=1000.0)), (1, item(their_entry=150.0, size=3000.0, seen=200.0)),
                                  (3, item(closed=True))), resolve), rows, T0 + 3 * H)
    path = list(th._replay(ps[0], rows, T0 + 3 * H))                                       # 10 coins at 100, 10 at 200
    assert path[2][1] == pytest.approx(-1000) and path[3][1] == pytest.approx(0) and path[3][2] == 0


# ---------------------------------------------------------------- the simulation
def sim(rs, rows, funds=None, **kw):
    now = rows[-1][0]
    ps = built(th.positions(rs, resolve), rows, now)
    kw = dict(dict(balance=200.0, bank=None, risk=0.05, far=0.5), **kw)
    return th.simulate(ps, {"A-USDT": rows}, {"A-USDT": funds or []}, now, **kw)


def test_a_winning_short_by_hand():
    r = sim(reads((0, item(stop=120.0)), (2, item(closed=True))), candles(100, 95, 80))
    # half of 5% / 20% = 12.5% of 200 = 25 USDT; +20% = 5; costs 25 and 20 USDT at 0.15%
    assert r["end"] == pytest.approx(200 + 5 - 25 * th.COST - 20 * th.COST) and r["stops"] == 0 and r["n"] == 1


def test_their_share_of_their_account_is_copied_up_to_the_limit():
    small = sim(reads((0, item(stop=120.0, size=5000.0)), (1, item(closed=True))), candles(100, 80), bank=100000.0)
    assert small["end"] == pytest.approx(200 + 2, abs=0.05)                                # 5% of 200 = 10 USDT
    big = sim(reads((0, item(stop=120.0, size=90000.0)), (1, item(closed=True))), candles(100, 80), bank=100000.0)
    assert big["end"] == pytest.approx(200 + 10, abs=0.2)                                  # 25% of 200, not 90%


def test_after_a_stop_a_second_entry_is_copied_again():
    rs = reads((0, item(stop=120.0, size=90.0)), (3, item(their_entry=80.0, seen=80.0, stop=96.0, size=90.0)), (4, item(closed=True)))
    r = sim(rs, candles(100, 110, 90, 80, 72, high={1: 125}), bank=100.0)
    assert r["stops"] == 1 and r["n"] == 2 and r["end"] == pytest.approx(190 + 190 * 0.25 * 0.1, abs=0.5)


def test_an_entry_the_price_has_left_is_not_copied():
    assert sim(reads((0, item(their_entry=110.0)), (1, item(closed=True))), candles(100, 50)) is None


def test_a_stop_costs_the_risk_and_a_jump_costs_more():
    full = dict(bank=100.0)
    rs = reads((0, item(stop=120.0, size=90.0)), (3, item(closed=True)))
    r = sim(rs, candles(100, 110, 60, 50, high={1: 125}), **full)
    assert r["stops"] == 1 and r["end"] == pytest.approx(190, abs=0.3)                     # the later fall is missed
    r = sim(rs, [[T0, 100, 100, 100, 100], [T0 + H, 140, 145, 140, 140], [T0 + 2 * H, 50, 50, 50, 50],
                 [T0 + 3 * H, 50, 50, 50, 50]], **full)
    assert r["end"] == pytest.approx(180, abs=0.3)                                         # filled at the open, 140


def test_without_any_stop_a_big_squeeze_takes_the_account():
    rs = reads(*[(0, item("AUSDT", trader=t, side="short", size=100.0)) for t in ("Alfa", "Beta")])
    r = sim(rs, candles(100, 6000), bank=100.0, far=None)
    assert r["end"] == 0 and r["fall"] == 1.0


def test_the_old_settings_lose_almost_a_third_per_stop():
    r = sim(reads((0, item(stop=120.0)), (3, item(closed=True))), candles(100, 101, 90, 80, high={1: 102}), old=True)
    assert r["stops"] == 1 and 125 < r["end"] < 141                                       # -30% and the costs of 20x


def test_funding_is_paid_to_a_short_when_positive():
    rs, rows = reads((0, item(stop=120.0)), (2, item(closed=True))), candles(100, 100, 100)
    a, b = sim(rs, rows), sim(rs, rows, funds=[[T0 + H, 0.01]])
    assert b["end"] - a["end"] == pytest.approx(0.25)


def test_the_first_target_can_close_everything_and_the_stop_comes_first():
    rs = reads((0, item(stop=120.0, target=90.0)), (3, item(closed=True)))
    rows = [[T0 + i * H, c, c, c, c] for i, c in enumerate((100, 90, 60, 50))]
    assert sim(rs, rows, tp=True)["end"] == pytest.approx(202.5, abs=0.1) and sim(rs, rows)["end"] > 212
    rows[1] = [T0 + H, 100, 121, 89, 100]
    assert sim(rs, rows, tp=True)["stops"] == 1


def test_the_exact_copy_uses_their_share_and_a_typical_size_when_none_is_shown():
    rows = candles(100, 95, 50)
    known = sim(reads((0, item(size=50000.0)), (2, item(closed=True))), rows, bank=100000.0, typical=20000)
    assert known["end"] == pytest.approx(250, abs=0.5) and known["gross"] == pytest.approx(0.5, abs=0.02)
    unknown = sim(reads((0, item()), (2, item(closed=True))), rows, bank=100000.0, typical=20000)
    assert unknown["end"] == pytest.approx(220, abs=0.3)


def test_an_order_below_bingx_minimum_is_not_placed():
    rs, rows = reads((0, item(stop=120.0)), (2, item(closed=True))), candles(100, 95, 80)       # 25 USDT, 0.25 coins
    assert sim(rs, rows, least={"A-USDT": (0.0, 26.0)}) is None and sim(rs, rows, least={"A-USDT": (0.26, 2.0)}) is None
    assert sim(rs, rows, least={"A-USDT": (0.24, 24.0)})["n"] == 1


def test_all_open_copies_stay_under_the_common_limit():
    rs = [{"id": str(i), "t": T0, "items": [item("C%dUSDT" % i, stop=120.0, size=100.0)]} for i in range(12)]
    rows = candles(100, 119, 119)
    ps = th.positions(rs, resolve)
    data = {p["symbol"]: rows for p in ps}
    built(ps, rows, rows[-1][0])
    r = th.simulate(ps, data, {}, rows[-1][0], 200.0, 100.0, 0.05, 0.5)
    assert r["n"] == 8 and r["end"] == pytest.approx(200 - 8 * 9.5, abs=1)                 # 8 x 5% = 40%


def test_all_positions_together_stay_under_three_times_the_balance():
    rs = [{"id": str(i), "t": T0, "items": [item("C%dUSDT" % i, stop=102.0, size=1000.0)]} for i in range(10)]
    rows = candles(100, 101, 101)
    ps = th.positions(rs, resolve)
    r = th.simulate(built(ps, rows, rows[-1][0]), {p["symbol"]: rows for p in ps}, {}, rows[-1][0], 200.0, 100.0, 0.05, 0.5)
    assert r["n"] <= 3


def test_positions_first_seen_late_are_not_copied():
    assert sim(reads((0, item(new=False)), (1, item(closed=True))), candles(100, 50)) is None


# ---------------------------------------------------------------- download and reading
def message(i, text="", photo=False, topic=40, days=1, group=None, reply=None):
    return pytypes.SimpleNamespace(
        id=i, message=text, photo=photo or None, document=None, file=None, grouped_id=group, post_author=None,
        sender=pytypes.SimpleNamespace(username="trader_Beta", first_name="F"), web_preview=None,
        date=datetime.datetime.fromtimestamp(th.time.time() - days * 86400, datetime.timezone.utc),
        reply_to=pytypes.SimpleNamespace(forum_topic=True, reply_to_top_id=topic if reply else None,
                                         reply_to_msg_id=reply or topic))


class Client:
    def __init__(self, *messages):
        self.messages, self.asked = messages, []

    def iter_dialogs(self):
        return [pytypes.SimpleNamespace(id=-100, entity="E")]

    def iter_messages(self, entity, reply_to=None):
        self.asked.append(reply_to)
        return sorted(self.messages, key=lambda m: -m.id)

    def download_media(self, m, file):
        return b"jpg"

    def disconnect(self):
        pass


LOGIN = {"chats": [{"id": -100, "title": "Group", "topics": [40]}]}


def test_fetch_keeps_only_the_chosen_topic_and_continues_where_it_stopped():
    c = Client(message(1, "$OLD short", days=400), message(2, "$UNI Short", photo=True), message(3, "günaydın"),
               message(4, "$X short", topic=50), message(5, "a", True, group=9), message(6, "", True, group=9),
               message(7, "kapattım", reply=2))
    assert th.fetch(180, c, LOGIN) == 3 and c.asked == [40]
    rows = th._rows(th.POSTS)
    assert sorted((r["id"], len(r["files"])) for r in rows) == [("-100_2", 1), ("-100_5", 2), ("-100_7", 0)]
    assert next(r for r in rows if r["id"] == "-100_7")["parent"] == "-100_2"
    assert th.fetch(180, c, LOGIN) == 0 and len(th._rows(th.POSTS)) == 3


def test_reading_is_saved_as_it_goes_and_stops_when_the_quota_is_used_up(monkeypatch):
    for i in range(8):
        th._add(th.POSTS, {"id": str(i), "t": i, "text": "p%d" % i, "files": [], "mime": [], "sender": "trader_Beta",
                           "parent": "0" if i == 1 else None})
    seen = []

    def model(parts, text, models, known):
        seen.append((text, tuple(models)))
        if len(seen) == 2:
            raise ValueError("not json")
        if len(seen) > 3:
            raise llm.LLMUnavailable("429")
        return [item(trader="Group Account")]
    monkeypatch.setattr(ct, "_read", model)
    monkeypatch.setattr(ct, "_resolve", resolve)
    assert th.read(100) == 5
    rows = th._rows(th.READS)
    assert [r["id"] for r in rows] == ["0", "1", "2"] and rows[0]["items"][0]["trader"] == "Beta" and rows[1]["items"] == []
    assert "earlier post: p0" in seen[1][0] and len(seen) == 7 and len(seen[0][1]) == 1
    monkeypatch.setattr(ct, "_read", lambda *a, **k: [])
    assert th.read(2) == 3 and th.read(100) == 0


def test_a_busy_model_is_asked_again_at_the_end_and_knows_the_open_positions(monkeypatch):
    for i in range(3):
        th._add(th.POSTS, {"id": str(i), "t": T0 + i * H, "text": "p%d" % i, "files": [], "mime": [], "sender": "alfa",
                           "parent": None})
    seen = []

    def model(parts, text, models, known):
        seen.append((text, known))
        if len(seen) == 2:
            raise llm.LLMUnavailable("busy")
        return [item("C%sUSDT" % text[1])]
    monkeypatch.setattr(ct, "_read", model)
    monkeypatch.setattr(ct, "_resolve", resolve)
    assert th.read(100) == 0 and [t for t, _ in seen] == ["p0", "p1", "p2", "p1"]
    assert "C0 short" in seen[2][1] and "C2" not in seen[3][1]                 # only what was open before that post


def test_the_whole_report_runs(monkeypatch, capsys):
    now = T0 + 60 * H
    for i in range(12):
        c = "C%dUSDT" % i
        th._add(th.READS, {"id": "o%d" % i, "t": T0 + i * H, "items": [item(c, size=1000.0 * (i + 1), stop=150.0)]})
        if i < 9:
            th._add(th.READS, {"id": "c%d" % i, "t": T0 + (i + 20) * H, "items": [item(c, closed=True)]})
    start = T0 - 15 * th.DAY
    rows = [{"time": start + k * H, "open": 100, "high": 103, "low": 97, "close": 100 - 0.01 * (k % 50)} for k in range(500)]
    monkeypatch.setattr(ct, "_resolve", resolve)
    monkeypatch.setattr(ct, "_contract_rows", lambda: [])
    th._memo.clear()

    def bingx(path, params=None):
        if path.endswith("klines"):
            return [r for r in rows if params["startTime"] <= r["time"] <= params["endTime"]]
        return [{"fundingTime": T0, "fundingRate": "0.0001"}]
    monkeypatch.setattr(th.bingx, "_get", bingx)
    text = th.report(200.0, now)
    assert "Alfa: 12 giriş (12 pozisyon)" in text and "kapanışını paylaştığı: 9" in text and "Stop yazdığı: 12/12" in text
    assert "eski ayar" in text and "her işlem %11 (likidasyon 10x)" in text
    assert "onların oranı, işlem başı %5, stop yoksa %100" in text and "şans olabilir" in text
    assert "RAPOR EKSİK" not in text and "İşlem listesi" in text and text.count("kapandı") >= 9
    assert "sakin coinler" in text and "Kasa tahmini" in text
    assert json.load(open(th._path("k1h_C0-USDT.json")))["rows"]
    monkeypatch.setattr(th.bingx, "_get", lambda *a: pytest.fail("the prices were saved"))
    assert th.report(200.0, now) == text


def test_too_many_requests_is_waited_out_not_skipped(monkeypatch):
    """24 Dec: 42 coins were dropped with "BingX error 100410: Too many requests"."""
    answers, waits = ["100410: Too many requests", "100410: Too many requests", None], []
    monkeypatch.setattr(th.time, "sleep", waits.append)

    def busy(path, params=None):
        a = answers.pop(0)
        if a:
            raise RuntimeError("BingX error " + a)
        return [1]
    monkeypatch.setattr(th.bingx, "_get", busy)
    assert th._bingx("/x") == [1] and 30 in waits and 60 in waits
    answers[:] = ["80014: bad symbol"]
    with pytest.raises(RuntimeError):
        th._bingx("/x")
    answers[:] = ["100410: x"] * 20
    with pytest.raises(RuntimeError):
        th._bingx("/x")
    assert len(answers) == 20 - len(th.WAITS) - 1


def test_a_report_with_missing_coins_says_so(monkeypatch):
    for c in ("AUSDT", "BUSDT"):
        th._add(th.READS, {"id": c, "t": T0, "items": [item(c)]})
    monkeypatch.setattr(ct, "_resolve", resolve)

    def bingx(path, params=None):
        if (params or {}).get("symbol") == "B-USDT":
            raise RuntimeError("no such market")
        return [{"time": T0 + k * H, "open": 1, "high": 1, "low": 1, "close": 1} for k in range(-24, 3)] \
            if path.endswith("klines") else []
    monkeypatch.setattr(th.bingx, "_get", bingx)
    text = th.report(200.0, T0 + 2 * H)
    assert "RAPOR EKSİK" in text and "verisi olmayanlar B" in text


def test_every_line_the_model_saw_is_accounted_for():
    rs = reads((0, item()), (1, item(closed=True)), (2, item(closed=True)), (3, item(misread=True)), (4, item(trader="Ali")),
               (5, item("NOPE"))) + [{"id": "e", "t": T0, "items": []}]
    text = "\n".join(th.coverage(rs, lambda n: None if n == "NOPE" else resolve(n), 9))
    assert "9 gönderiden 7 okundu, 1 tanesinde işlem yok, toplam 6" in text
    assert "1 şüpheli okuma, 1 başka isim (Ali×1), 1 BingX'te olmayan coin (NOPE×1)" in text
    assert "görmediğimiz kapanış: 1" in text


def test_nothing_read_yet():
    assert th.report() is None


def test_it_cannot_place_orders():
    src = open(th.__file__, encoding="utf-8").read()
    assert "_place" not in src and "trade/order" not in src and "submit" not in src and "_call(" not in src
