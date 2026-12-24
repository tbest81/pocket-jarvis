"""Virtual copy trading: reading a post (fake model), sizing and filters, and following trades on made-up candles.
No network, no real account: BingX is a small fake here."""
import base64
import json
import os
import sys
import time
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import bingx, copytrade as ct, docs, quiz  # noqa: E402

CONTRACTS = [{"symbol": "UNI-USDT"}, {"symbol": "ZEC-USDT"}, {"symbol": "1000PEPE-USDT"}, {"symbol": "SKYAI-USDT"},
             {"symbol": "NCSKSNDK2USD-USDT", "displayName": "SNDK-USDT"},
             {"symbol": "NCSKANTUS2USD-USDT", "displayName": "ANTUS(ANTHROPIC)-USDT"}] + \
            [{"symbol": "C%d-USDT" % i} for i in range(12)]


class FakeBingx:
    def __init__(self):
        self.price = {c["symbol"]: 100.0 for c in CONTRACTS}
        self.price.update({"UNI-USDT": 4.25, "1000PEPE-USDT": 0.0038, "NCSKSNDK2USD-USDT": 86.0})
        self.candles, self.funding, self.down, self.paths = {}, [], False, []

    def get(self, path, params=None, signed=False):
        assert not signed, "virtual trades must never touch the account key"
        self.paths.append(path)
        if self.down:
            raise RuntimeError("down")
        if path.endswith("/contracts"):
            return CONTRACTS
        if path.endswith("/ticker"):
            rows = [{"symbol": s, "lastPrice": str(p), "priceChangePercent": "4.2", "quoteVolume": "1200000"}
                    for s, p in self.price.items()]
            return [r for r in rows if r["symbol"] == params["symbol"]] if params else rows
        if path.endswith("/premiumIndex"):
            return {"lastFundingRate": "-0.0005"}
        if path.endswith("/klines") and params["interval"] == "1d":
            return [dict(time=i, open=50, high=c * 1.05, low=c * 0.95, close=c)
                    for i, c in enumerate([50] * 30 + [100])][::-1]
        if path.endswith("/klines"):
            return [c for c in self.candles.get(params["symbol"], [])
                    if params["startTime"] <= c["time"] <= params["endTime"]][::-1]        # newest first, like BingX
        if path.endswith("/fundingRate"):
            return self.funding
        raise AssertionError(path)


@pytest.fixture
def bx(monkeypatch):
    registry.load()
    fake = FakeBingx()
    monkeypatch.setattr(bingx, "_get", fake.get)
    ct._contracts.update(t=0.0, rows=[])
    for name in (ct.STATE, quiz.STATE):
        storage.save(name, None)
    storage.save(brain.HIST, [])
    docs.close()
    fake.said, fake.asked = [], []

    def model(contents, **kw):
        fake.asked.append(contents)
        return pytypes.SimpleNamespace(text=json.dumps({"trades": fake.reads}), candidates=[])
    monkeypatch.setattr(llm, "call", model)
    yield fake
    storage.save(ct.STATE, None)
    docs.close()


def card(symbol="UNIUSDT", side="short", **kw):
    return dict({"symbol": symbol, "side": side, "status": "open", "trader": "F777", "entry": None, "price": None,
                 "stop": None, "stop_pct": None, "target": None}, **kw)


def photo(caption="trade", mime="image/jpeg"):
    return docs._route_doc({"data_b64": base64.b64encode(b"jpg").decode(), "mime": mime, "name": "photo.jpg",
                            "caption": caption})["reply"]


def state():
    return ct._load()


def feed(bx, sym, *rows):
    """Candles (open, high, low, close), one per minute, the last one being the current minute; the trades of that
    coin are moved back so that all candles lie after their entry."""
    now = int(time.time() * 1000) // ct.MINUTE * ct.MINUTE
    first = now - (len(rows) - 1) * ct.MINUTE
    bx.candles[sym] = [dict(time=first + i * ct.MINUTE, open=o, high=h, low=low, close=c)
                       for i, (o, h, low, c) in enumerate(rows)]
    st = state()
    for t in st["trades"]:
        if t["symbol"] == sym:
            t["checked"] = first
    ct._save(st)
    ct._cycle(bx.said.append)


def test_photo_is_read_checked_and_saved_only_after_his_yes(bx):
    bx.reads = [card(entry="4.296", price="4.256", stop_pct=20, target="3.60$")]
    out = photo()
    assert "UNI SHORT (F777)" in out and "5.1552" in out and "UYMUYOR: oran 1:0." in out
    assert state()["trades"] == [] and docs.current_doc_part() is None         # nothing saved, card not left attached
    assert "sadece kıyas için" in brain.ask("Kaydet")
    t = state()["trades"][0]
    assert t["symbol"] == "UNI-USDT" and t["entry"] == 4.25 and not t["passed"]
    assert t["stop"] == pytest.approx(4.296 * 1.2)
    assert t["size"] * (t["stop"] - 4.25) / 4.25 == pytest.approx(10)          # 10 USDT lost at the stop
    assert brain.ask("kaydet", store=False) != "" and len(state()["trades"]) == 1   # a second yes saves nothing


def test_a_trade_that_passes_the_filter(bx):
    bx.reads = [card("SNDK", entry="86.12", price="85.99", stop="99$", target="50")]
    assert "✅ KURALLARA UYUYOR" in photo("f777")
    brain.ask("tamam")
    t = state()["trades"][0]
    assert t["symbol"] == "NCSKSNDK2USD-USDT" and t["passed"] and t["rr"] > 2


def test_the_photo_can_be_named_afterwards(bx, monkeypatch):
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "A summary.")
    bx.reads = [card(entry="4.296")]
    assert photo("") == "A summary." and not bx.asked                          # other photos work as before
    assert "UNI SHORT" in brain.ask("İşlem")


def test_other_photos_and_pdfs_never_reach_the_trade_reader(bx, monkeypatch):
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "Answer.")
    assert photo("what is on this slide about trade unions?") == "Answer."
    assert photo("trade", mime="application/pdf") == "Answer."
    assert not bx.asked


def test_short_without_a_stop_gets_a_far_one_and_a_small_position(bx):
    bx.reads = [card("SKYAIUSDT", trader="hirozaki", entry="100", price="100")]
    assert "stop vermemiş" in photo("hiro")
    brain.ask("ok")
    t = state()["trades"][0]
    assert (t["trader"], t["stop"], t["size"]) == ("Hiro", 200.0, pytest.approx(10))


def test_long_without_a_stop_must_get_one_from_him(bx):
    bx.reads = [card("ZECUSDT", "long", entry="100", target="130")]
    assert "stop yok" in photo()
    assert "1:3.0" in brain.ask("stop 90")
    brain.ask("kaydet")
    t = state()["trades"][0]
    assert t["passed"] and t["size"] == pytest.approx(100)


def test_misread_coin_or_number_is_caught(bx):
    bx.reads = [card(entry="42.96", price="42.56")]
    assert "yanlış okunmuş" in photo()
    assert "kaydedilmedi" in brain.ask("kaydet") and not state()["trades"]
    bx.reads = [card(entry="42.96", price="42.56")]
    photo()
    assert "4.2960" in brain.ask("giriş 4.296")
    brain.ask("kaydet")
    assert len(state()["trades"]) == 1


def test_wrong_side_levels_are_refused(bx):
    bx.reads = [card(stop="4.0"), card("ZECUSDT", stop="120", target="105")]
    out = photo()
    assert "stopu (4.0000) çoktan geçmiş" in out and "zaten gelmiş" in out
    brain.ask("kaydet")
    assert state()["trades"] == []


def test_late_entry_tight_stop_and_open_limit(bx):
    bx.reads = [card("ZECUSDT", entry="110", stop="120", target="40")]
    assert "geç kaldın" in photo()
    bx.reads = [card("ZECUSDT", entry="100", stop="101", target="90")]
    assert "Pozisyon: 200 USDT" in photo()
    bx.reads = [card("C%dUSDT" % i, entry="100", stop="120", target="50") for i in range(10)]
    photo()
    brain.ask("kaydet")
    ts = state()["trades"]
    assert len(ts) == 10 and [t["passed"] for t in ts] == [True] * 8 + [False] * 2


def test_ok_after_another_topic_is_not_taken_as_a_yes(bx, monkeypatch):
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "Shall I shut the PC down, sir?")
    bx.reads = [card(entry="4.296")]
    photo()
    brain.ask("shut down my pc")
    assert brain.ask("ok") == "Shall I shut the PC down, sir?" and not state()["trades"]
    assert "Sanal kayıt" in brain.ask("kaydet")


def test_words_are_ordinary_messages_when_nothing_is_pending(bx, monkeypatch):
    monkeypatch.setattr(brain, "answer", lambda *a, **k: "Model.")
    for text in ("ok", "tamam", "evet", "kaydet", "iptal", "stop 99", "2 hedef 5", "trade", "stop it",
                 "how should I trade BTC?", "trade plan for tomorrow", "hiro nasıl trade ediyor?"):
        assert brain.ask(text, store=False) == "Model.", text


def test_cancel(bx):
    bx.reads = [card(entry="4.296")]
    photo()
    assert "kaydetmedim" in brain.ask("iptal")
    assert state()["pending"] is None


def test_typed_trade_needs_no_model(bx):
    out = brain.ask("trade UNI short giriş 4,296 stop %20 hedef 2.5 hiro")
    assert "(Hiro)" in out and "5.1552" in out and "2.5000" in out and not bx.asked
    bx.reads = [card(entry="4.296")]
    brain.ask("trade: Yeni işlem\n$UNI Short\nyüzde 20 üstüne stop")
    assert "$UNI Short" in bx.asked[0][-1]


def open_short(bx, sym="ZECUSDT", stop="120", target="50", **kw):
    bx.reads = [card(sym, entry="100", stop=stop, target=target, **kw)]
    photo()
    brain.ask("kaydet")
    return state()["trades"][-1]["id"]


def test_stop_then_they_win_shows_the_cost_of_the_stop(bx):
    i = open_short(bx)
    feed(bx, "ZEC-USDT", (100, 110, 99, 109), (109, 125, 108, 118))
    t = ct._find(state(), i)
    assert t["rule"]["how"] == "stop" and t["rule"]["exit"] == 120 and t["hold"]["open"]
    assert t["rule"]["pnl"] == pytest.approx(-10 - 50 * 0.0005 * 2.2)
    assert len(bx.said) == 1 and "stop oldu" in bx.said[0]
    ct._cycle(bx.said.append)
    assert len(bx.said) == 1                                                   # told once
    bx.price["ZEC-USDT"] = 60.0
    assert "onlar gibi: +19.96" in brain.ask("trade 1 kapandı")
    out = brain.ask("trade rapor")
    assert "Kurallı: 1 kapandı, %0 kârlı, net -10.05" in out and "Onlar gibi: 1 kapandı, %100 kârlı" in out


def test_gap_target_and_both_in_one_candle(bx):
    a = open_short(bx)
    feed(bx, "ZEC-USDT", (130, 135, 128, 129))
    assert ct._find(state(), a)["rule"]["exit"] == 130                          # jumped over the stop
    b = open_short(bx, "C1USDT")
    feed(bx, "C1-USDT", (100, 101, 45, 48))
    assert ct._find(state(), b)["rule"]["how"] == "hedef" and ct._find(state(), b)["rule"]["exit"] == 50
    c = open_short(bx, "C2USDT")
    feed(bx, "C2-USDT", (100, 121, 49, 100))
    assert ct._find(state(), c)["rule"]["how"] == "stop"


def test_forming_candle_is_looked_at_again_and_an_outage_skips_nothing(bx):
    i = open_short(bx)
    feed(bx, "ZEC-USDT", (100, 110, 99, 109))
    bx.candles["ZEC-USDT"][-1]["high"] = 121                                    # same minute, later
    bx.down = True
    with pytest.raises(RuntimeError):
        ct._cycle(bx.said.append)
    assert ct._find(state(), i)["rule"]["open"]
    bx.down = False
    ct._cycle(bx.said.append)
    assert ct._find(state(), i)["rule"]["how"] == "stop"


def test_long_downtime_is_read_in_pages(bx):
    now = int(time.time() * 1000) // ct.MINUTE * ct.MINUTE
    bx.candles["ZEC-USDT"] = [dict(time=now - k * ct.MINUTE, open=1, high=1, low=1, close=1) for k in range(2500)]
    rows, checked = ct._candles("ZEC-USDT", now - 2499 * ct.MINUTE)
    assert len(rows) == 2500 and rows == sorted(rows) and checked == now


def test_funding_is_paid_to_shorts(bx):
    i = open_short(bx)
    bx.funding = [{"fundingTime": int(time.time() * 1000) + 1, "fundingRate": "0.01"}]
    time.sleep(0.01)
    feed(bx, "ZEC-USDT", (100, 121, 100, 120))
    t = ct._find(state(), i)
    assert t["rule"]["fund"] == pytest.approx(0.5)
    assert ct._funding("ZEC-USDT", "long", 50, 0, 9e15) == pytest.approx(-0.5)


def test_adding_and_liquidation_of_the_stopless_account(bx):
    i = open_short(bx)
    bx.price["ZEC-USDT"] = 200.0
    assert "toplam 300 USDT" in brain.ask("trade 1 ekle 5x")
    t = ct._find(state(), i)
    assert len(t["hold"]["fills"]) == 2 and t["size"] == pytest.approx(50)     # the rule side is unchanged
    ct._check_liquidation(bx.said.append, ct._prices())
    assert ct._find(state(), i)["hold"]["open"]
    bx.price["ZEC-USDT"] = 330.0
    ct._check_liquidation(bx.said.append, ct._prices())
    assert ct._find(state(), i)["hold"]["how"] == "likit" and "likit oldu" in bx.said[-1]
    assert "1 kez likit" in brain.ask("trade rapor")


def test_closing_card_and_repeat_post(bx):
    i = open_short(bx, trader="hirozaki")
    bx.reads = [card("ZECUSDT", trader="hirozaki", entry="108", price="104")]
    assert "Zaten takipte: #1" in photo() and state()["pending"] is None
    bx.price["ZEC-USDT"] = 92.0
    bx.reads = [card("ZECUSDT", trader="hirozaki", status="closed", entry="100", price="92")]
    assert "Kapatmış" in photo()
    brain.ask("kaydet")
    t = ct._find(state(), i)
    assert not t["rule"]["open"] and not t["hold"]["open"] and t["rule"]["exit"] == 92
    assert "bizde açık değil" in photo()


def test_status_delete_help_and_failures(bx):
    assert "Henüz sanal işlem yok" in brain.ask("trade durum")
    open_short(bx)
    bx.price["ZEC-USDT"] = 90.0
    out = brain.ask("Trade durum")
    assert "Kurallı: 204.95 (açık 1/8)" in out and "#1 ZEC short" in out
    bx.down = True
    assert "ulaşamadım" in brain.ask("trade durum") and "ulaşamadım" in brain.ask("trade 1 kapandı")
    assert state()["trades"][0]["rule"]["open"]
    bx.down = False
    assert "silindi" in brain.ask("trade 1 sil") and "#1 diye" in brain.ask("trade 1 kapandı")
    assert "Gerçek emir açılmaz" in brain.ask("trade yardım")


def test_a_misread_digit_is_caught_by_the_cards_own_percentage(bx):
    ok = dict(leverage="200", pnl_pct="+30.18%")
    bx.reads = [card("SNDK", entry="86.12", price="85.99", stop="99", **ok)]
    assert "🟡" in photo()
    bx.reads = [card("SNDK", entry="86.72", price="85.99", stop="99", **ok)]
    assert "bir rakam yanlış" in photo()
    assert "🟡" in brain.ask("giriş 86.12")


@pytest.mark.parametrize("side,entry,price,lev,pct,bad", [
    ("short", 4.296, 4.256, 200, "+186.21%", False), ("short", 141.32, 140.78, 31, "+11.84%", False),
    ("short", 0.06378, 0.12804, 10, "-1007.40%", False), ("short", 0.1728, 0.1696, 200, "+370.37", False),
    ("short", 1.019, 1.019, 200, "+0.00%", False), ("short", 2.234, 2.231, 200, "26.85", False),
    ("long", 4.296, 4.256, 200, "+186.21%", True), ("short", 4.269, 4.256, 200, "+186.21%", True),
    ("short", 4.296, 4.256, None, "+186.21%", False), ("short", 4.296, 4.256, 200, None, False)])
def test_percentages_of_his_real_cards(side, entry, price, lev, pct, bad):
    assert ct._misread(side, entry, price, lev, pct) is bad


# ---------------------------------------------------------------- posts found by telegram_watch
def auto(bx, *cards, sender="trader_F777"):
    bx.reads = list(cards)
    return ct.auto([], "post", sender, bx.said.append)


def test_auto_follows_new_trades_without_asking(bx):
    assert auto(bx, card("ZECUSDT", trader=None, entry="100", stop="120", target="40")) == 1
    t = state()["trades"][0]
    assert t["trader"] == "F777" and t["passed"] and bx.said[0].startswith("🆕 *#1 ZEC SHORT* (F777)\n✅")
    auto(bx, card("ZECUSDT", entry="100", price="99"))
    assert len(state()["trades"]) == 1 and len(bx.said) == 1                   # the same position again: silence
    auto(bx, card("ZECUSDT", entry="105", price="99"))
    auto(bx, card("ZECUSDT", entry="105", price="98"))
    assert len(bx.said) == 2 and "trade 1 ekle" in bx.said[1]                  # a changed average is told once
    bx.price["ZEC-USDT"] = 90.0
    auto(bx, card("ZECUSDT", status="closed", entry="105", price="90"))
    assert not state()["trades"][0]["hold"]["open"] and "kapandı" in bx.said[2]
    auto(bx, card("ZECUSDT", status="closed"), card("UNIUSDT", status="closed"))
    assert len(bx.said) == 3


def test_the_detail_message_says_how_and_measures(bx):
    auto(bx, card("SNDK", entry="86.12", stop="99", leverage="200", reason="Piyasa zayıf."))
    out = bx.said[0]
    assert "🟡 YARIM" in out and "1:2 için fiyat 59.7" not in out and "fiyat 60.0000 olmalı" in out
    assert "Miktar: 66 USDT (teminat yaklaşık 0.33 USDT)" in out and "Cost değil" in out and "200X" in out
    assert "stop loss 99.0000" in out and "take profit" not in out and "Piyasa zayıf." in out
    assert "günlük hareketinin (%10.0) 1.5 katı" in out and "7 gün %+100" in out and "Pump'a karşı short" in out
    assert "beklerken sen ödersin" in out and "hacim düşük" in out and "Hisse/emtia" in out
    bx.price["NCSKSNDK2USD-USDT"] = 80.0
    assert "⚠️ Onların girişine göre %7.1 daha kötü" in brain.ask("trade 1 detay")
    bx.price["NCSKSNDK2USD-USDT"] = 100.0
    assert "çoktan geçmiş" in brain.ask("trade 1 analiz")


def test_a_failing_rule_is_said_first_and_missing_data_is_left_out(bx, monkeypatch):
    monkeypatch.setattr(ct, "_market", lambda sym: {})
    auto(bx, card(entry="4.296", stop_pct=20, target="3.60"))
    assert "❌ KURALLARA UYMUYOR: oran 1:0." in bx.said[0] and "Kuralın girme diyor" in bx.said[0]
    assert "Funding" not in bx.said[0]


def test_a_post_with_many_trades_gets_one_list(bx):
    auto(bx, *[card("C%dUSDT" % i, entry="100", stop_pct=20) for i in range(8)])
    assert len(bx.said) == 1 and bx.said[0].count("#") == 8 and "trade 1 detay" in bx.said[0]
    auto(bx, card("ZECUSDT", entry="100", stop="120"), card("C0USDT", status="closed"))
    assert bx.said[1].startswith("🆕 *#9 ZEC") and "#1 C0 short kapandı" in bx.said[2] and "#9" not in bx.said[2]
    assert "7 açık sanal işlem" in bx.said[1]


def test_a_level_a_short_cannot_reach(bx):
    assert "imkânsız" in ct._level("short", 100, 2) and ct._level("long", 100, 2) == "300.00"


def test_auto_ignores_updates_on_positions_it_never_followed(bx):
    assert auto(bx, card("SKYAIUSDT", entry="50", price="100"), card("ZECUSDT", entry="100", new=False)) == 0
    assert not state()["trades"] and not bx.said
    assert auto(bx, card("SKYAIUSDT", entry="95", price="100", new=True)) == 1


def test_auto_asks_when_it_is_not_sure(bx):
    auto(bx, card("ZECUSDT", "long", entry="100"))
    assert "emin değilim" in bx.said[0] and "stop yok" in bx.said[0] and not state()["trades"]
    assert len(bx.asked) == 1
    auto(bx, card("NOPEUSDT", entry="100"))
    assert len(bx.asked) == 3                                                  # looked at again by the strong models
    assert "kaydetmedim: NOPE" in bx.said[1]                                   # his open question is not replaced
    brain.ask("stop 90")
    assert "Sanal kayıt" in brain.ask("kaydet")


def test_auto_fails_loudly_so_the_post_is_tried_again(bx):
    bx.down = True
    with pytest.raises(RuntimeError):
        auto(bx, card("ZECUSDT", entry="100"))
    assert not state()["trades"] and not bx.said


def test_unreadable_model_answer_and_no_trade(bx, monkeypatch):
    bx.reads = []
    assert "işlem göremedim" in photo()
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytypes.SimpleNamespace(text="sorry", candidates=[]))
    assert "düzgün okuyamadım" in photo()

    def busy(*a, **k):
        raise llm.LLMUnavailable("busy")
    monkeypatch.setattr(llm, "call", busy)
    assert "ulaşamadım" in photo() and not state()["trades"]


@pytest.mark.parametrize("raw,value", [("99$", 99), ("0,0038", 0.0038), ("45,025.1", 45025.1), ("1.234,5", 1234.5),
                                       (4.296, 4.296), (None, None), ("null", None), (0, None), (True, None)])
def test_numbers(raw, value):
    assert ct._number(raw) == (pytest.approx(value) if value else None)


@pytest.mark.parametrize("name,sym", [("UNIUSDT", "UNI-USDT"), ("$PEPE", "1000PEPE-USDT"),
                                      ("SNDK", "NCSKSNDK2USD-USDT"), ("ANTUS(ANTHROPIC)", "NCSKANTUS2USD-USDT"),
                                      ("NOPE", None)])
def test_coin_names(bx, name, sym):
    assert ct._resolve(name) == sym


def test_the_model_can_see_the_virtual_trades_and_the_telegram_reader():
    """24 Dec: asked about Telegram positions, the model said it had no access to Telegram."""
    from jarvis import registry
    from jarvis.skills import copytrade
    registry.load()
    assert "virtual_trades" in [f.__name__ for f in registry.TOOLS]
    out = copytrade.virtual_trades()
    assert "Telegram:" in out
    assert "Never say you cannot read Telegram" in copytrade.RULE
