"""Copy-trade instructions: reading a post (fake model), sizing from his real balance, stops, closes and additions.
No network: BingX is a small fake here, and only its balance endpoint may use the account key."""
import base64
import json
import os
import sys
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import bingx, copytrade as ct, docs, quiz  # noqa: E402

CONTRACTS = [{"symbol": "UNI-USDT"}, {"symbol": "ZEC-USDT"}, {"symbol": "1000PEPE-USDT"},
             {"symbol": "INIT-USDT", "tradeMinUSDT": "5"}, {"symbol": "CLO-USDT"},
             {"symbol": "NCSKSNDK2USD-USDT", "displayName": "SNDK-USDT"},
             {"symbol": "NCSKANTUS2USD-USDT", "displayName": "ANTUS(ANTHROPIC)-USDT"}] + \
            [{"symbol": "C%d-USDT" % i} for i in range(8)]


class FakeBingx:
    def __init__(self):
        self.price = {c["symbol"]: 100.0 for c in CONTRACTS}
        self.price.update({"UNI-USDT": 4.25, "1000PEPE-USDT": 0.0038, "INIT-USDT": 0.2418, "CLO-USDT": 0.0669})
        self.price.update({"C%d-USDT" % i: 1.0 for i in range(8)})
        self.equity, self.down = 124.0, False

    def get(self, path, params=None, signed=False):
        if signed:
            assert "/user/balance" in path, "the account key may only read his balance"
            if self.equity is None:
                raise RuntimeError("no_key")
            return {"balance": {"equity": str(self.equity), "availableMargin": str(self.equity)}}
        if self.down:
            raise RuntimeError("down")
        if path.endswith("/contracts"):
            return CONTRACTS
        if path.endswith("/ticker"):
            return [{"symbol": s, "lastPrice": str(p)} for s, p in self.price.items()]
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
    fake.said, fake.asked, fake.reads = [], [], []

    def model(contents, **kw):
        fake.asked.append(kw.get("models"))
        return pytypes.SimpleNamespace(text=json.dumps({"trades": fake.reads}), candidates=[])
    monkeypatch.setattr(llm, "call", model)
    yield fake
    storage.save(ct.STATE, None)
    docs.close()


def card(symbol="INITUSDT", side="short", **kw):
    return dict({"symbol": symbol, "side": side, "status": "open", "trader": None, "entry": None, "price": None,
                 "stop": None, "stop_pct": None, "target": None, "leverage": None, "pnl_pct": None, "new": None}, **kw)


def auto(bx, *cards, sender="hirozaki"):
    bx.reads = list(cards)
    return ct.auto([], "post", sender, bx.said.append)


def photo(caption="trade", mime="image/jpeg"):
    return docs._route_doc({"data_b64": base64.b64encode(b"jpg").decode(), "mime": mime, "name": "photo.jpg",
                            "caption": caption})["reply"]


# ---------------------------------------------------------------- the instruction
def test_a_new_post_is_sized_from_his_real_balance_with_their_leverage(bx):
    """His rule (24 Dec): their leverage, cross, 10% of his balance as margin, their stop."""
    assert auto(bx, card(entry="0.24182", stop="0.31", leverage="10", reason="pompa sonrası short")) == 1
    msg = bx.said[0]
    assert msg.startswith("🆕 Hiro: INIT SHORT")
    assert "Kaldıraç: 10x Cross" in msg
    assert "Teminat: 12.40 USDT (bakiyen 124.00 USDT) → pozisyon 124.00 USDT" in msg
    assert "Stop: 0.31 (onların)" in msg                     # 28% away at 10x: 28% of the balance, under the cap
    assert "Gerekçe: pompa sonrası short" in msg
    assert "BingX: Vadeli → INIT → Cross 10x → miktar 124.00 USDT (pozisyon değeri) → Short, stop 0.31" in msg
    for advice in ("öneri", "tavsiye", "risk", "dikkat"):     # no extra analysis, as he asked
        assert advice not in msg.lower()


def test_a_stop_that_could_cost_too_much_of_the_balance_is_moved_closer(bx):
    """CLO: stop 34% away at 10x would cost 34% of the balance; capped where one trade costs 30%."""
    auto(bx, card("CLOUSDT", entry="0.06692", stop="0.09", leverage="10"))
    assert "Stop: 0.08697 (onlarınki 0.09; bakiyeni korumak için daha yakın)" in bx.said[0]


def test_no_stop_gets_the_balance_protecting_one_and_no_leverage_takes_10x(bx):
    auto(bx, card("CLOUSDT", entry="0.06692"))
    msg = bx.said[0]
    assert "Kaldıraç: 10x Cross (kartta yok, 10x aldım)" in msg
    assert "Stop: 0.08697 (vermediler; bakiyeni korumak için)" in msg


def test_a_long_gets_its_stop_below(bx):
    auto(bx, card("UNIUSDT", side="long", entry="4.2", stop="3.9", target="5.2", leverage="5"))
    msg = bx.said[0]
    assert "UNI LONG" in msg and "Stop: 3.9000 (onların)" in msg and "Hedef: 5.2000" in msg
    assert msg.rstrip().endswith("→ Long, stop 3.9000, hedef 5.2000")


def test_a_price_already_past_their_stop(bx):
    auto(bx, card(entry="0.20", stop="0.22", leverage="10"))
    assert "⛔ Fiyat (0.2418) onların stopunu (0.22) çoktan geçmiş" in bx.said[0]


def test_balance_zero_or_unreadable_still_gives_the_position(bx):
    """24 Dec: "0'sa 0 bakiyen ama poz bu desin"."""
    bx.equity = 0.0
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10"))
    assert "Bakiyen 0 USDT: para yatırınca teminat bakiyenin %10'i" in bx.said[0]
    assert "Stop: 0.31 (onların)" in bx.said[0] and "miktar" not in bx.said[0]
    bx.equity = None
    auto(bx, card("UNIUSDT", entry="4.3", stop="4.6", leverage="10"))
    assert "Bakiyeni okuyamadım" in bx.said[1]


def test_his_share_can_be_changed(bx):
    assert brain.ask("trade pay 15", store=False) == "Tamam: her işlemde teminat bakiyenin %15'i."
    assert brain.ask("trade pay 80", store=False).startswith("Teminat payı 1 ile 50 arasında")
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10"))
    assert "Teminat: 18.60 USDT (bakiyen 124.00 USDT) → pozisyon 186.00 USDT" in bx.said[0]


def test_a_contract_bingx_does_not_have_gets_a_second_look_and_a_warning(bx):
    auto(bx, card("NOPEUSDT", entry="1", leverage="10"))
    assert "⚠️ BingX'te NOPEUSDT diye bir vadeli kontrat bulamadım" in bx.said[0]
    assert len(bx.asked) == 2                                 # a doubtful read gets a second look


def test_a_misread_card_is_flagged(bx):
    auto(bx, card(entry="0.24182", price="0.2400", leverage="10", pnl_pct="-50.00"))
    assert "⚠️ Kartı tam okuyamadım" in bx.said[0]


# ---------------------------------------------------------------- following the post's life
def test_close_and_addition_are_passed_on_and_repeats_are_quiet(bx):
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10", new=True))
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10"))                # the same card again
    assert len(bx.said) == 1
    auto(bx, card(entry="0.2500", leverage="10"))                              # they added: average moved
    assert bx.said[1] == "ℹ️ Hiro INIT SHORT'a eklemiş: ortalama girişi 0.25 (önce 0.24182)"
    auto(bx, card(status="closed", entry="0.2500", pnl_pct="+12.40", leverage="10"))
    assert bx.said[2] == "✅ Hiro INIT SHORT işlemini kapattı (kart +12.40%). Sende açıksa kapat."
    assert ct._load()["signals"][-1]["open"] is False


def test_old_positions_never_passed_on_are_not_announced_as_new(bx):
    assert auto(bx, card(entry="0.24182", leverage="10", new=False)) == 0
    assert auto(bx, card(status="closed", entry="0.24182", leverage="10")) == 0
    assert bx.said == []


def test_a_failure_raises_so_the_watcher_tries_again(bx):
    bx.down = True
    with pytest.raises(Exception):
        auto(bx, card(entry="0.24182", leverage="10"))
    assert bx.said == []


def test_many_trades_in_one_post_are_capped(bx):
    auto(bx, *[card("C%dUSDT" % i, entry="1", leverage="10") for i in range(8)])
    assert len(bx.said) == ct.MAX_MESSAGES + 1 and bx.said[-1] == "(+3 işlem daha, Telegram'a bak)"


# ---------------------------------------------------------------- by hand
def test_photo_with_trade_caption_gets_the_instruction(bx):
    bx.reads = [card(entry="0.24182", stop="0.31", leverage="10", trader="F777")]
    reply = photo("trade")
    assert reply.startswith("📋 F777: INIT SHORT") and "Teminat: 12.40 USDT" in reply


def test_other_photos_and_pdfs_never_reach_the_trade_reader(bx, monkeypatch):
    called = []
    monkeypatch.setattr(ct, "_reply", lambda *a, **k: called.append(a) or "x")
    docs._route_doc({"data_b64": base64.b64encode(b"%PDF").decode(), "mime": "application/pdf", "name": "a.pdf",
                     "caption": "trade"})
    assert called == []


def test_typed_trade_needs_no_model(bx):
    reply = brain.ask("trade UNI short giriş 4.3 stop 4.6 hedef 3.8 kaldıraç 10", store=False)
    assert bx.asked == []
    assert reply.startswith("📋 Sen: UNI SHORT") and "Stop: 4.6000 (onların)" in reply and "Hedef: 3.8000" in reply
    assert "Kaldıraç: 10x Cross" in reply


def test_status_help_and_ordinary_words(bx):
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10"))
    status = brain.ask("trade durum", store=False)
    assert "Bakiyen: 124.00 USDT" in status and "teminat bakiyenin %10'i" in status
    assert "Hiro INIT SHORT · giriş 0.2418" in status and "Telegram:" in status
    assert "trade pay 15" in brain.ask("trade yardım", store=False)
    for word in ("ok", "tamam", "evet", "kaydet"):                        # no longer commands of this skill
        assert all(not rx.search(word) for rx, _ in ct.COMMANDS)


def test_the_model_can_see_the_copy_trades_and_the_telegram_reader(bx):
    """24 Dec: asked about Telegram positions, the model said it had no access to Telegram."""
    assert "copy_trades" in [f.__name__ for f in registry.TOOLS]
    assert "Telegram:" in ct.copy_trades()
    assert "Never say you cannot read Telegram" in ct.RULE and "without adding risk warnings" in ct.RULE


def test_old_paper_trading_state_is_dropped(bx):
    storage.save(ct.STATE, {"next_id": 9, "trades": [{"id": 1}], "busts": 2})
    st = ct._load()
    assert st["signals"] == [] and st["share"] == ct.SHARE


# ---------------------------------------------------------------- reading helpers
@pytest.mark.parametrize("side,entry,price,lev,pct,bad", [
    ("short", 4.296, 4.256, 200, "+186.21%", False), ("short", 141.32, 140.78, 31, "+11.84%", False),
    ("short", 0.06378, 0.12804, 10, "-1007.40%", False), ("short", 0.1728, 0.1696, 200, "+370.37", False),
    ("short", 1.019, 1.019, 200, "+0.00%", False), ("short", 2.234, 2.231, 200, "26.85", False),
    ("long", 4.296, 4.256, 200, "+186.21%", True), ("short", 4.269, 4.256, 200, "+186.21%", True),
    ("short", 4.296, 4.256, None, "+186.21%", False), ("short", 4.296, 4.256, 200, None, False)])
def test_percentages_of_his_real_cards(side, entry, price, lev, pct, bad):
    assert ct._misread(side, entry, price, lev, pct) is bad


@pytest.mark.parametrize("raw,value", [("99$", 99), ("0,0038", 0.0038), ("45,025.1", 45025.1), ("1.234,5", 1234.5),
                                       (4.296, 4.296), (None, None), ("null", None), (0, None), (True, None)])
def test_numbers(raw, value):
    assert ct._number(raw) == (pytest.approx(value) if value else None)


@pytest.mark.parametrize("name,sym", [("UNIUSDT", "UNI-USDT"), ("$PEPE", "1000PEPE-USDT"),
                                      ("SNDK", "NCSKSNDK2USD-USDT"), ("ANTUS(ANTHROPIC)", "NCSKANTUS2USD-USDT"),
                                      ("NOPE", None)])
def test_coin_names(bx, name, sym):
    assert ct._resolve(name) == sym
