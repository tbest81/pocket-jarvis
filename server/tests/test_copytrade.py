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
             {"symbol": "PAXG-USDT", "displayName": "PAXG(GOLD)-USDT"}, {"symbol": "龙虾-USDT"},
             {"symbol": "NCCOHEATINGOIL2USD-USDT", "displayName": "HEATING OIL-USDT"},
             {"symbol": "NCCOWTIOIL2USD-USDT", "displayName": "Oil WTI-USDT"}, {"symbol": "EVAA-USDT"},
             {"symbol": "NCCOGOLD2USD-USDT", "displayName": "GOLD(XAU)-USDT"},
             {"symbol": "NCSISP5002USD-USDT", "displayName": "SP500-USDT"},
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
    storage.save(quiz.STATE, None)
    storage.save(ct.STATE, {"signals": [], "liq": None})          # most tests are about the other two size rules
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


def auto(bx, *cards, sender="alfa"):
    bx.reads = list(cards)
    return ct.auto(["a card"], "post", sender, bx.said.append)


def photo(caption="trade", mime="image/jpeg"):
    return docs._route_doc({"data_b64": base64.b64encode(b"jpg").decode(), "mime": mime, "name": "photo.jpg",
                            "caption": caption})["reply"]


# ---------------------------------------------------------------- the instruction
def test_a_new_post_copies_their_share_of_their_account(bx):
    """24 Dec: he opens some trades big and some small; the same share of the balance is used here."""
    assert brain.ask("trade kasa alfa 1m", store=False).startswith("Tamam: Alfa'nun kasasını 1.000.000 USDT")
    assert auto(bx, card(entry="0.24182", price="0.2400", stop="0.31", leverage="10", pnl_pct="+7.53", pnl_usdt="+75.3",
                         reason="pompa sonrası short")) == 1
    msg = bx.said[0]
    assert msg.startswith("🆕 Alfa: INIT SHORT") and "Kaldıraç: 10x Cross" in msg
    assert "Onların pozisyonu ~10.000 USDT" in msg
    assert "Pozisyon: 1.24 USDT, teminat 0.12 (bakiyen 124.00; onlarla birebir oran)" in msg        # 1% of theirs
    assert "Stop: 0.31 (onların) → stopta -0.35 USDT" in msg and "BingX'in en küçük emri 5 USDT" in msg
    assert "Gerekçe: pompa sonrası short" in msg
    assert "Cross 10x → miktar 1.24 USDT (pozisyon değeri) → Short, stop 0.31" in msg
    for advice in ("öneri", "tavsiye", "risk", "dikkat"):     # no extra analysis, as he asked
        assert advice not in msg.lower()


def test_a_big_share_is_cut_where_the_stop_costs_five_percent(bx):
    brain.ask("trade pay 5", store=False)
    brain.ask("trade kasa beta 100.000", store=False)
    auto(bx, card("SNDK", trader="Beta", entry="100", price="99", stop="120", leverage="200", pnl_pct="+200", pnl_usdt="900"),
         sender="trader_Beta")
    assert bx.said[0].startswith("🆕 Beta: SNDK SHORT") and "Vadeli → SNDK" in bx.said[0]
    assert "Onların pozisyonu ~90.000 USDT" in bx.said[0]
    assert "Pozisyon: 31.00 USDT, teminat 0.15 (bakiyen 124.00; oranları %90, sınırda kestim)" in bx.said[0]
    assert "stopta -6.20 USDT" in bx.said[0]                  # 5% of 124; their stop stays where they put it


def test_an_exact_copy_is_not_cut_for_the_stop(bx, monkeypatch):
    """25 Dec: "oran orantısını, kaldıracı aynı tutarak"."""
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    brain.ask("trade kasa alfa 2m", store=False)
    auto(bx, card("ZECUSDT", entry="100", price="99", leverage="10", pnl_pct="+10", pnl_usdt="+10000"))      # 1M of 2M, no stop
    p = acts[0][1]
    assert p["weight"] == pytest.approx(0.5) and p["total"] and p["exact"] and p["lev"] == 10
    assert "Pozisyon: 62.00 USDT" in bx.said[0] and "onlarla birebir oran" in bx.said[0]
    auto(bx, card("UNIUSDT", entry="4.25", new=True))                                         # no size on the card
    q = acts[1][1]
    assert q["weight"] == pytest.approx(0.065) and not q["total"] and "ortalama boyutu" in bx.said[1]
    auto(bx, card("INITUSDT", entry="0.2418", price="0.2394", leverage="10", pnl_pct="+10", pnl_usdt="+100000"))
    assert acts[2][1]["weight"] == ct.EXACT_MAX and "sınırda kestim" in bx.said[2]            # 10M: a misread card
    assert "En fazla".lower() not in brain.ask("trade durum", store=False).lower()
    brain.ask("trade pay 5", store=False)
    auto(bx, card("SNDK", entry="100", price="99", leverage="10", pnl_pct="+10", pnl_usdt="+10000"))
    assert acts[3][1]["weight"] == pytest.approx(0.05) and "exact" not in acts[3][1]
    assert "%5'i" in brain.ask("trade durum", store=False)
    assert brain.ask("trade birebir", store=False).startswith("Tamam: birebir kopya") and ct._load()["exact"]


@pytest.mark.parametrize("it, text, signs", [
    (dict(side="short"), "#openai short", [True]), (dict(side="long"), "#openai short", [False]),
    (dict(side="long"), "$link longladım", [True]), (dict(side="short"), "longu kapattım, short açtım", []),
    (dict(side="short"), "", []), (dict(side="short"), None, []),
    (dict(side="short", their_entry=100, seen=95, pnl="+50"), "", [True]),
    (dict(side="long", their_entry=100, seen=95, pnl="+50"), "", [False]),
    (dict(side="long", their_entry=100, seen=95, pnl="-50"), "", [True]),
    (dict(side="short", their_entry=100, seen=100.1, pnl="+1"), "", []),
    (dict(side="short", their_entry=100, stop=120), "", [True]), (dict(side="long", seen=100, stop=120), "", [False]),
    (dict(side="long", seen=100, stop=90), "long", [True, True])])
def test_what_else_tells_long_from_short(it, text, signs):
    assert ct._side_signs(it, text) == signs


def test_nothing_is_opened_until_its_side_is_sure(bx, monkeypatch):
    acts, second = [], []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    first = llm.call

    def model(contents, **kw):
        if bx.asked:
            assert "gemini-3.6-flash" not in kw["models"] and "gemini-3.8-flash" in kw["models"]      # it read first
            bx.asked.append("second")
            if second[0] is None:
                raise RuntimeError("no model")
            return pytypes.SimpleNamespace(text=json.dumps({"trades": second[0]}), candidates=[])
        resp = first(contents, **kw)
        resp.model_version = "gemini-3.6-flash"
        return resp
    monkeypatch.setattr(llm, "call", model)

    def post(text, *cards, again=None):
        bx.asked.clear()
        second[:] = [again]
        bx.reads = list(cards)
        ct.auto(["a card"], text, "alfa", bx.said.append)
        return acts[-1][1]["doubt"], "second" in bx.asked
    assert post("$ZEC short", card("ZECUSDT", entry="100", new=True)) == (False, False)              # his word: no need to ask
    assert post(" ", card("UNIUSDT", entry="4.25", new=True)) == (True, True)                        # nobody could be asked
    assert post(" ", card("C1USDT", entry="1", new=True), again=[card("C1USDT")]) == (False, True)
    assert post(" ", card("C2USDT", entry="1", new=True), again=[card("C2USDT", side="long")]) == (True, True)
    assert post(" ", card("C3USDT", entry="1", new=True), again=[card("C4USDT")]) == (True, True)
    assert post("long", card("C5USDT", entry="1", new=True), again=[card("C5USDT", side="long")]) == (True, True)
    assert post("long", card("C6USDT", entry="1", new=True), again=[card("C6USDT")]) == (False, True)
    assert post("$C7 short", card("C7USDT", entry="1", stop="0.9", new=True)) == (True, True)         # a stop on the wrong side


def test_the_names_come_from_the_settings(bx, monkeypatch):
    t = ct.config._traders
    assert t("Ada = ada_l ;Bob=bob99") == {"Ada": "ada_l", "Bob": "bob99"} and list(t("B=bbb;A=aaa")) == ["B", "A"]
    assert t("") == t(None) == t("x") == t("Ada=") == t("Ada=a;=bob") == {}                    # one letter would fit everybody
    monkeypatch.setattr(ct.config, "TRADERS_SET", False)
    assert "Trader adları ayarlı değil" in brain.ask("trade durum", store=False)
    monkeypatch.setattr(ct.config, "TRADERS_SET", True)
    assert "ayarlı değil (JARVIS" not in brain.ask("trade durum", store=False)


def test_his_own_size_rule_is_the_default(bx, monkeypatch):
    """Alfa, 25 Dec: never mind my account, open them so that the liquidation price is 10x away."""
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    storage.save(ct.STATE, {"signals": [], "bank": {"Alfa": 2e6}, "exact": True})             # what he has on the server
    auto(bx, card("ZECUSDT", entry="100", price="99", leverage="50", pnl_pct="+50", pnl_usdt="+10000"))      # 1M of 2M
    p = acts[0][1]
    assert p["weight"] == pytest.approx(1 / 9) and p["cap"] == pytest.approx(2 / 9) and p["exact"] and not p["total"]
    assert p["lev"] == 50 and "Pozisyon: 13.78 USDT" in bx.said[0] and "likidasyon 10x uzakta" in bx.said[0]
    status = brain.ask("trade durum", store=False)
    assert "her işlem bakiyenin %11'i (likidasyon 10x uzakta)" in status and "Kasaları" not in status
    assert "%25'i" in brain.ask("trade liq 5", store=False) and ct._load()["liq"] == 5
    assert "3 ile 50" in brain.ask("trade liq 1", store=False)
    bx.reads = [card("UNIUSDT", entry="4.25", new=True)]
    ct.auto(["a card"], "UNI short, bakiyemin 20'de 1'i ile açtım", "alfa", bx.said.append)
    assert acts[1][1]["weight"] == pytest.approx(0.05) and acts[1][1]["exact"]                # what he says of one trade wins
    brain.ask("trade birebir", store=False)
    status = brain.ask("trade durum", store=False)
    assert ct._load()["liq"] is None and "birebir" in status and "Kasaları: Alfa 2.000.000 USDT" in status
    brain.ask("trade liq 10x", store=False)
    brain.ask("trade pay 5", store=False)
    assert ct._load()["liq"] is None and not ct._load()["exact"]


@pytest.mark.parametrize("text, share", [
    ("0.62$ stoplu $dot longladım. Bakiyemin 20’de 1’i ile işlem açtım.\n\nhttps://x.com/a", 0.05),
    ("$link long $8 stop. Bakiyenin 8’de 1’i ile açtım. 9.6$ tp1.", 0.125),
    ("kasamın %10'u ile girdim", 0.1), ("Kasanın yüzde 2,5'iyle shortladım", 0.025), ("bakiyemin yarısıyla girdim", 0.5),
    ("bakiyemin 10da biri ile ekledim", 0.1), ("Bakiyenizin %5'i ile girin", None), ("bakiyenin %5'inden fazlasıyla girmeyin", None),
    ("kasanın %90'ı ile girdim", None), ("bakiyemin 0'da 1'i ile girdim", None), ("pozisyonun %80'ini kapattım", None),
    ("Bakiyemin 8'de 1'i ile açtım. Bakiyemin 20'de 1'i ile açtım.", None), ("stopsuz açarsanız tüm kasanızı likit eder", None),
    ("", None), (None, None)])
def test_the_share_he_writes_himself(text, share):
    assert ct._share(text) == (pytest.approx(share) if share else None)


def test_his_own_words_beat_the_guessed_account(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    says = "Bakiyenin 8’de 1’i ile açtım."
    bx.reads = [card("UNIUSDT", entry="4.25", price="4.25", stop="5", leverage="31", new=True)]
    ct.auto(["a card"], says, "alfa", bx.said.append)                                             # no account set at all
    p = acts[0][1]
    assert p["weight"] == pytest.approx(0.125) and p["exact"] and not p["total"]
    assert "Pozisyon: 15.50 USDT" in bx.said[0] and "kendi yazdığı oran %12.5" in bx.said[0]
    bx.reads = [card("ZECUSDT", entry="100", new=True), card("INITUSDT", entry="0.2418", new=True)]
    ct.auto(["a card"], says, "alfa", bx.said.append)                                             # two trades: whose is it?
    assert "kendi yazdığı" not in bx.said[1]
    brain.ask("trade pay 5", store=False)
    bx.reads = [card("SNDK", entry="100", new=True)]
    ct.auto(["a card"], says, "alfa", bx.said.append)                                             # no stop: 5% is the limit
    assert acts[-1][1]["weight"] == pytest.approx(0.05) and "exact" not in acts[-1][1] and "sınırda kestim" in bx.said[-1]


def test_unknown_size_or_account_takes_half_of_what_is_allowed(bx):
    auto(bx, card("ZECUSDT", entry="100", stop="120", leverage="50"))
    assert "Pozisyon: 15.50 USDT" in bx.said[0] and "boyutları kartta yok" in bx.said[0]
    auto(bx, card("UNIUSDT", entry="4.25", stop="5.1", leverage="50", price="4.20", pnl_usdt="100", pnl_pct="58.8"))
    assert "Pozisyon: 15.50 USDT" in bx.said[1] and "kasaları ayarlı değil" in bx.said[1]


def test_no_stop_gets_a_far_one_and_a_small_position(bx):
    auto(bx, card("ZECUSDT", entry="100"))
    msg = bx.said[0]
    assert "Kaldıraç: 10x Cross (kartta yok, 10x aldım)" in msg
    assert "Stop: 200.00 (vermediler; %100 uzağa koydum)" in msg and "Pozisyon: 3.10 USDT" in msg
    auto(bx, card("UNIUSDT", side="long", entry="4.25"))
    assert "Stop: 2.1250 (vermediler; %50 uzağa koydum)" in bx.said[1]


def test_a_very_close_stop_does_not_make_a_huge_position(bx):
    auto(bx, card("ZECUSDT", entry="100", stop="100.5", leverage="200"))
    assert "Pozisyon: 62.00 USDT" in bx.said[0]                # half of MAX_WEIGHT, not 5% / 0.5% = 10x the balance


def test_a_long_gets_its_stop_below(bx):
    auto(bx, card("UNIUSDT", side="long", entry="4.2", stop="3.9", target="5.2", leverage="5"))
    msg = bx.said[0]
    assert "UNI LONG" in msg and "Stop: 3.9000 (onların)" in msg and "Hedef: 5.2000" in msg
    assert msg.rstrip().endswith("→ Long, stop 3.9000, hedef 5.2000")


def test_a_price_already_past_their_stop(bx):
    auto(bx, card(entry="0.20", stop="0.22", leverage="10"))
    assert "⛔ Fiyat (0.2418) onların stopunu (0.22) çoktan geçmiş" in bx.said[0] and "miktar" not in bx.said[0]


def test_balance_zero_or_unreadable_still_gives_the_position(bx):
    """24 Dec: "0'sa 0 bakiyen ama poz bu desin"."""
    bx.equity = 0.0
    auto(bx, card(entry="0.24182", stop="0.31", leverage="10"))
    assert "Bakiyen 0 USDT: pozisyon bakiyenin %8.9'i" in bx.said[0]
    assert "Stop: 0.31 (onların)" in bx.said[0] and "miktar" not in bx.said[0]
    bx.equity = None
    auto(bx, card("UNIUSDT", entry="4.3", stop="4.6", leverage="10"))
    assert "Bakiyeni okuyamadım" in bx.said[1]


def test_his_limit_and_their_account_can_be_changed(bx):
    assert brain.ask("trade pay 10", store=False) == "Tamam: bir işlem stop olursa en fazla bakiyenin %10'i gider."
    assert brain.ask("trade pay 80", store=False).startswith("0,5 ile 20 arasında")
    auto(bx, card("ZECUSDT", entry="100", stop="120", leverage="50"))
    assert "Pozisyon: 31.00 USDT" in bx.said[0]
    assert "Örnek" in brain.ask("trade kasa alfa 5", store=False)
    brain.ask("Trade kasa Beta 250k", store=False)
    assert ct._load()["bank"] == {"Beta": 250000.0} and "Beta 250.000 USDT" in brain.ask("trade durum", store=False)


@pytest.mark.parametrize("r,size", [
    (dict(pnl_usdt="+135.8411", pnl_pct="+30.18%", leverage="200"), 90021),
    (dict(pnl_usdt="+2,291.36", pnl_pct="+11.84", leverage="31"), 599950),
    (dict(pnl_usdt="-10,068.93", pnl_pct="-1007.40", leverage="10"), 9995),
    (dict(pnl_usdt="-7,832.98", entry="0.09733", price="0.11", leverage="10"), 60172),
    (dict(pnl_usdt="+18,819.28", entry="755.08", price="700.41", leverage="31"), 259923),
    (dict(size_usd="631000"), 631000), (dict(pnl_usdt="5", pnl_pct="0.05", leverage="200", entry="1.0190", price="1.0190"), None),
    (dict(pnl_usdt="-5", pnl_pct="+20", leverage="10"), None), ({}, None)])
def test_their_size_from_their_real_cards(r, size):
    assert ct._size(r) == (pytest.approx(size, rel=1e-3) if size else None)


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
    bx.price["INIT-USDT"] = 0.26
    auto(bx, card(entry="0.2500", leverage="10"))                              # they added: average moved
    assert bx.said[1] == "ℹ️ Alfa INIT SHORT'a eklemiş: ortalama girişi 0.25 (önce 0.24182)"
    auto(bx, card(status="closed", entry="0.2500", pnl_pct="+12.40", leverage="10"))
    assert bx.said[2] == "✅ Alfa INIT SHORT işlemini kapattı (kart +12.40%). Sende açıksa kapat."
    assert ct._load()["signals"][-1]["open"] is False


def test_a_bigger_or_smaller_card_is_an_addition_or_a_cut(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    brain.ask("trade pay 5", store=False)
    brain.ask("trade kasa alfa 100k", store=False)
    sized = lambda entry, price, usd: card("ZECUSDT", entry=entry, price=price, leverage="10", pnl_usdt=usd)   # noqa: E731
    auto(bx, sized("100", "90", "1000"))                                       # 10,000
    auto(bx, sized("100", "80", "2050"))                                       # 10,250: rounding, nothing happened
    assert len(bx.said) == 1 and acts[0][1]["weight"] == pytest.approx(0.05)    # 10%, cut at the far stop's 5%
    bx.price["ZEC-USDT"] = 120.0
    auto(bx, sized("110", "120", "-2727.3"))                                   # 30,000 at a higher average
    assert "eklemiş" in bx.said[1] and acts[1][0] == "add" and acts[1][1]["total"]
    auto(bx, sized("110", "90", "2727.3"))                                     # 15,000 at the same average
    assert "%50 küçültmüş" in bx.said[2] and acts[2][:3] == ("reduce", "ZEC-USDT", "short") and acts[2][4] == "Alfa"
    assert acts[2][3] == pytest.approx(0.5, abs=0.01)
    auto(bx, card("ZECUSDT", closed_pct="50"))                                 # the same cut told in the other topic
    assert "ikinci kez kapatmadım" in bx.said[3] and len(acts) == 3
    monkeypatch.setattr(ct, "SAME_CUT", 0)
    auto(bx, card("ZECUSDT", closed_pct="50"))
    assert acts[3] == ("reduce", "ZEC-USDT", "short", 0.5, "Alfa")
    auto(bx, sized("110", "90", "1363.6"))                                     # the card after that cut: 7,500
    assert len(acts) == 4


def test_what_counts_as_a_change():
    old = {"entry": 100.0, "size": 1000.0}

    def change(entry, size, misread=False, seen=110.0, new=None):
        return ct._change(old, {"their_entry": entry, "size": size, "misread": misread, "seen": seen, "new": new})
    assert change(100.0, 500.0) == ("cut", 0.5) and change(100.0, 950.0) is None and change(100.0, None) is None
    assert change(100.0, 500.0, misread=True) is None
    assert change(100.5, 500.0) is None                          # a cut never moves the average entry
    assert change(100.5, 1500.0) == ("add", None) and change(102.0, None) == ("add", None)
    assert change(105.0, None, seen=80.0) == ("late", None)      # averaged up long ago, the price is gone
    assert change(105.0, None, seen=None) == ("late", None)
    assert change(130.0, None, seen=130.2) == ("again", None) and change(130.0, None, seen=None, new=True) == ("again", None)


def test_whose_trade_it_is():
    assert ct._who("GroupAccount", "x https://x.com/alfa2020/status/1", "trader_Beta trader_Beta Group") == "Alfa"
    assert ct._who("Group Account", "https://x.com/groupaccount/status/1", "trader_Beta Group") == "Beta"
    assert ct._who("alfa", "", "trader_Beta") == "Alfa" and ct._who("AKE", "", "alfa_tg") == "Alfa"
    assert ct._who("someone", "SUI short", "someone Group") == "?"
    assert ct._who("Beta", "77$ stoplu HYPE long", "alfa_tg") == "Alfa"       # the model had copied an old name


def test_only_the_followed_trader_is_copied_the_other_is_reported(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    monkeypatch.setattr(ct.autotrade, "note", lambda: "BEN AÇIYORUM")
    auto(bx, card("ZECUSDT", entry="100", new=True), sender="trader_Beta")
    auto(bx, card("ZECUSDT", entry="100", leverage="20", new=True), sender="alfa_tg")
    assert [a[1]["trader"] for a in acts] == ["Alfa"]
    assert "Beta: ZEC SHORT" in bx.said[0] and "BEN AÇIYORUM" not in bx.said[0] and "BEN AÇIYORUM" in bx.said[1]
    auto(bx, card("ZECUSDT", entry="104", price="104.1"), sender="trader_Beta")              # nor an addition, nor again
    auto(bx, card("ZECUSDT", entry="102", price="100"), sender="trader_Beta")
    assert len(acts) == 1
    auto(bx, card("ZECUSDT", status="closed"), sender="trader_Beta")
    assert acts[1] == ("close", "ZEC-USDT", "short", "Beta")
    assert "sadece Beta" in brain.ask("trade takip beta", store=False)
    auto(bx, card("UNIUSDT", entry="4.25", new=True), sender="trader_Beta")
    assert acts[2][1]["trader"] == "Beta" and "Kopyalanan: *Beta*" in brain.ask("trade durum", store=False)
    assert "Alfa ve Beta" in brain.ask("trade takip ikisi", store=False) and ct._load()["follow"] == ["Alfa", "Beta"]


def test_a_thousands_point_is_not_a_decimal_point():
    (it,) = ct._items(json.dumps({"trades": [card("BTCUSDT", entry="84631.9", price="84.634", stop="87.500", target="81.500",
                                                  leverage="10", pnl_pct="-0.02")]}))
    assert (it["seen"], it["stop"], it["target"], it["misread"]) == (84634, 87500, 81500, False)
    (it,) = ct._items(json.dumps({"trades": [card("SP500", entry="7.643", price="7719.43", pnl_usdt="-10000")]}))
    assert it["their_entry"] == 7643 and it["size"] == pytest.approx(1e6, rel=1e-3)
    (it,) = ct._items(json.dumps({"trades": [card("X", entry="1.2", price="0.9", stop="1.5")]}))
    assert (it["their_entry"], it["seen"], it["stop"]) == (1.2, 0.9, 1.5)


def test_a_position_whose_stop_was_reached_is_no_longer_offered(bx, monkeypatch):
    get, asked = bingx._get, []

    def candles(path, params=None, signed=False):
        if path.endswith("klines"):
            asked.append(params["symbol"])
            return [{"time": params["startTime"] - 1, "high": "999", "low": "1"}, {"time": params["startTime"] + 9, **bar}]
        return get(path, params, signed)
    monkeypatch.setattr(bingx, "_get", candles)
    auto(bx, card("ZECUSDT", entry="100", stop="120", new=True))
    auto(bx, card("UNIUSDT", entry="4.25", new=True))
    bar = {"high": "119", "low": "80"}
    ct._expire()
    assert not asked                                                                      # both only just opened
    st = ct._load()
    for s in st["signals"]:
        s["t"] -= 7200
    ct._save(st)
    ct._expire()
    assert asked == ["ZEC-USDT"] and all(s["open"] for s in ct._load()["signals"])
    bar = {"high": "120", "low": "80"}
    ct._expire()
    assert [s["open"] for s in ct._load()["signals"]] == [False, True]
    st = ct._load()
    st["signals"][0]["open"] = True
    ct._save(st)
    bx.reads = []
    ct.auto(["a card"], "günaydın", "alfa_tg", bx.said.append)                                # checked before every reading
    assert [s["open"] for s in ct._load()["signals"]] == [False, True]
    monkeypatch.setattr(bingx, "_get", lambda *a, **k: 1 / 0)
    st = ct._load()
    st["signals"][0]["open"] = True
    ct._save(st)
    ct._expire()                                                                          # BingX down: nothing happens
    assert ct._load()["signals"][0]["open"]


def test_the_strong_models_read_first_and_others_look_again(bx):
    auto(bx, card("ZECUSDT", entry="100", new=True))
    assert bx.asked[0][0] == ct.config.STRONG_MODELS[0]
    auto(bx, card("NOSUCHUSDT", entry="100", new=True))
    assert bx.asked[-2][0] == ct.config.STRONG_MODELS[0] and ct.config.STRONG_MODELS[0] not in bx.asked[-1]


def test_a_members_card_in_the_topic_is_ignored(bx):
    assert auto(bx, card("ZECUSDT", trader="ali", entry="100", new=True), sender="ali veli Group") == 0
    assert bx.said == [] and ct._load()["signals"] == []


def test_a_close_without_a_coin_is_understood_from_the_open_positions(bx, monkeypatch):
    prompts = []

    def model(contents, **kw):
        prompts.append(contents[-1])
        return pytypes.SimpleNamespace(text=json.dumps({"trades": bx.reads}), candidates=[])
    monkeypatch.setattr(llm, "call", model)
    auto(bx, card("ZECUSDT", entry="100", new=True), sender="trader_Beta")
    assert "known to be open" not in prompts[0]
    del prompts[1:]                                                            # the second look at its direction
    bx.reads = [card("ZEC", status="closed")]
    ct.auto(["a card"], "Stop oldu, yeniden giriş için takipteyiz.", "trader_Beta", bx.said.append)
    assert "- Beta: ZEC short, entry 100.00" in prompts[1] and "newest" in prompts[1]
    assert "işlemini kapattı" in bx.said[-1] and not ct._load()["signals"][0]["open"]
    bx.reads = []
    ct.auto(["a card"], "Stop oldu.", "trader_Beta", bx.said.append)
    assert "known to be open" not in prompts[-1]                               # a closed one is not offered again


def test_a_close_read_with_the_wrong_direction_still_closes(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    auto(bx, card("ZECUSDT", entry="100", new=True))
    auto(bx, card("ZECUSDT", side="long", status="closed"))
    assert acts[1] == ("close", "ZEC-USDT", "short", "Alfa") and "ZEC SHORT işlemini kapattı" in bx.said[-1]


def test_after_an_outage_closes_count_and_new_trades_are_only_told(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    bx.reads = [card("UNIUSDT", entry="4.25", new=True)]
    assert ct.auto(["a card"], "x", "alfa_tg", bx.said.append, late=ct.LATE + 1) == 0 and not bx.asked   # too old: not even read
    auto(bx, card("ZECUSDT", entry="100", new=True))
    bx.reads = [card("UNIUSDT", entry="4.25", new=True), card("ZECUSDT", status="closed")]
    ct.auto(["a card"], "x", "alfa_tg", bx.said.append, late=3 * 3600)
    assert [a[:2] for a in acts[1:]] == [("close", "ZEC-USDT")] and len(ct._load()["signals"]) == 2
    assert "UNI SHORT (3 saat önce atmış, o an okuyamadım)" in bx.said[-2]                        # 28 Dec: it was dropped without a word
    ct.auto(["a card"], "x", "alfa_tg", bx.said.append, late=ct.LATE + 1)
    assert len(bx.said) == 3


def test_going_in_again_and_old_additions(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    auto(bx, card("ZECUSDT", entry="80", price="80.1", new=True, leverage="10"))
    auto(bx, card("ZECUSDT", entry="100", price="100.2", leverage="10"))
    assert acts[1][0] == "again" and "yeniden girmiş" in bx.said[1]
    bx.price["ZEC-USDT"] = 70.0
    auto(bx, card("ZECUSDT", entry="110", price="70"))
    assert len(acts) == 2 and "Ekleme eski" in bx.said[2]
    auto(bx, card("ZECUSDT", entry="110", price="69"))
    assert len(bx.said) == 3


def test_a_card_whose_price_does_not_fit_the_contract_is_not_traded(bx, monkeypatch):
    acts = []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))
    auto(bx, card("ZECUSDT", entry="9", price="9.1", new=True))
    assert not acts and "uymuyor, işlem yapmadım" in bx.said[0] and not ct._load()["signals"]


def test_a_typo_in_the_stop_is_not_a_stop(bx):
    auto(bx, card("ZECUSDT", entry="100", stop="1000", leverage="10"))
    assert "Stop: 200.00 (vermediler" in bx.said[0]


def test_a_smaller_card_closes_nothing_until_a_second_reading_confirms_it(bx, monkeypatch):
    acts, reads = [], []
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: acts.extend(actions))

    def show(usd):
        return ct._items(json.dumps({"trades": [card("ZECUSDT", trader="alfa", entry="100", price="90", leverage="10",
                                                     pnl_usdt=usd)]}))
    monkeypatch.setattr(ct, "_read", lambda parts, text, hint="", models=None, known="": reads.pop(0))
    reads[:] = [show("1000")]
    ct.auto(["a card"], "", "alfa", bx.said.append)
    reads[:] = [show("100"), show("1000")]                       # one digit lost, the strong model sees it
    ct.auto(["a card"], "", "alfa", bx.said.append)
    assert len(acts) == 1 and len(bx.said) == 1 and ct._load()["signals"][0]["size"] == pytest.approx(10000)
    reads[:] = [show("500"), []]
    ct.auto(["a card"], "", "alfa", bx.said.append)
    assert len(acts) == 1
    reads[:] = [show("500"), show("500")]
    ct.auto(["a card"], "", "alfa", bx.said.append)
    assert acts[1][0] == "reduce" and acts[1][3] == pytest.approx(0.5)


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
    bx.reads = [card(entry="0.24182", stop="0.31", leverage="10", trader="Beta")]
    reply = photo("trade")
    assert reply.startswith("📋 Beta: INIT SHORT") and "Pozisyon: 10.99 USDT" in reply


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
    assert "Bakiye: *124.00 USDT*" in status and "birebir onların oranı" in status and "ayarlı değil" in status
    assert "📰" in status and "Alfa INIT SHORT · onun girişi 0.24182 · *ben girmedim*" in status and "Telegram:" in status
    assert "trade kasa alfa" in brain.ask("trade yardım", store=False)
    for word in ("ok", "tamam", "evet", "kaydet"):                        # no longer commands of this skill
        assert all(not rx.search(word) for rx, _ in ct.COMMANDS)


def test_the_model_can_see_the_copy_trades_and_the_telegram_reader(bx):
    """24 Dec: asked about Telegram positions, the model said it had no access to Telegram."""
    assert "copy_trades" in [f.__name__ for f in registry.TOOLS]
    assert "Telegram:" in ct.copy_trades()
    assert "Never say you cannot read Telegram" in ct.RULE and "without adding risk warnings" in ct.RULE


def test_the_model_knows_how_it_trades_from_the_real_settings(bx, monkeypatch):
    brain.ask("trade liq 10", store=False)
    monkeypatch.setattr(ct.autotrade, "mode", lambda: "live")
    how = ct.copy_trades()
    assert "LIVE: you place real orders by yourself" in how and "only Alfa's NEW trades; Beta you only report" in how
    assert "worth 11% of the balance (13.78 USDT now)" in how and "at most 22% of the balance (27.56 USDT now)" in how
    assert "at most 65%" in how and "2 minutes" in how and "3% away" in how and "3 entries" in how and "3 times" in how
    assert "that YOU opened: NONE" in how
    monkeypatch.setattr(ct.autotrade, "held", lambda: {"SOL-USDT|short"})
    assert "that YOU opened: SOL short (stop not looked at lately (that does not mean there is none), call" in ct.copy_trades()
    monkeypatch.setattr(ct.autotrade, "WAIT", 300)
    brain.ask("trade liq 5", store=False)
    monkeypatch.setattr(ct.autotrade, "mode", lambda: "off")
    how = ct.copy_trades()
    assert "OFF: you only tell him" in how and "25% of the balance" in how and "5 minutes" in how


def test_old_paper_trading_state_is_dropped(bx):
    storage.save(ct.STATE, {"next_id": 9, "trades": [{"id": 1}], "busts": 2})
    st = ct._load()
    assert st["signals"] == [] and st["risk"] == ct.RISK
    storage.save(ct.STATE, {"signals": [], "share": 0.10})     # the margin setting of 24 Dec is not a stop limit
    assert ct._load()["risk"] == ct.RISK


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
                                       (4.296, 4.296), ("185-190$", 185), ("45 025.1", 45025.1), ("0.4$.", 0.4),
                                       (None, None), ("null", None), (0, None), (True, None)])
def test_numbers(raw, value):
    assert ct._number(raw) == (pytest.approx(value) if value else None)


@pytest.mark.parametrize("name,sym", [("UNIUSDT", "UNI-USDT"), ("$PEPE", "1000PEPE-USDT"),
                                      ("SNDK", "NCSKSNDK2USD-USDT"), ("ANTUS(ANTHROPIC)", "NCSKANTUS2USD-USDT"),
                                      ("NOPE", None), ("龙虾USDT", "龙虾-USDT"), ("牛USDT", None),
                                      ("Oil WTI", "NCCOWTIOIL2USD-USDT"), ("USOIL", "NCCOWTIOIL2USD-USDT"),
                                      ("GOLD(XAU)", "NCCOGOLD2USD-USDT"), ("XAUUSD", "NCCOGOLD2USD-USDT"),
                                      ("SP500 Perpetual", "NCSISP5002USD-USDT"), ("USDT", None),
                                      ("EVAUSDT", "EVAA-USDT"), ("$EVA", "EVAA-USDT"), ("OILWTI", "NCCOWTIOIL2USD-USDT")])
def test_coin_names(bx, name, sym):
    assert ct._resolve(name) == sym


# ---------------------------------------------------------------- a post about an older trade is no new trade
CARRY = ("$ZEC işlemi 135$ stop yazıp paylaştım ama kendim stop koymadığımdan ekside taşımaya devam ediyorum. "
         "Umarım daha da fazla tırmanmaz.")


@pytest.fixture
def past(bx, monkeypatch):
    """Alfa and Beta each shorted ZEC at 96 with a stop at 135 yesterday; the price ran to 286 and nobody closed."""
    get, bx.orders = bingx._get, []
    monkeypatch.setattr(bingx, "_get", lambda path, params=None, signed=False: [
        {"time": params["startTime"] + 9, "high": "286", "low": "90"}] if path.endswith("klines") else get(path, params, signed))
    monkeypatch.setattr(ct.autotrade, "submit", lambda actions, notify: bx.orders.extend(actions))
    monkeypatch.setattr(ct.autotrade, "note", lambda: "auto")
    monkeypatch.setattr(ct, "_talk", lambda *a: None)
    bx.price["ZEC-USDT"] = 286.0
    storage.save(ct.STATE, dict(ct._load(), signals=[
        {"trader": who, "symbol": "ZEC-USDT", "side": "short", "open": True, "entry": 96.0, "size": None, "t": ct.time.time() - 21 * 3600,
         "stop": 135.0, "src": "", "told": [""]} for who in ("Alfa", "Beta")]))

    def post(text, *cards, who="trader_Beta", pictures=()):
        bx.reads, bx.said[:], bx.orders[:] = list(cards), [], []
        ct.auto(list(pictures), text, who, bx.said.append)
        return "\n".join(bx.said)
    bx.post = post
    return bx


def _open(who):
    return [(s["side"], s["open"]) for s in ct._load()["signals"] if s["trader"] == who]


@pytest.mark.parametrize("sender, who", [("trader_Beta", "Beta"), ("alfa", "Alfa")])
@pytest.mark.parametrize("new", [None, True, False])
def test_carrying_a_trade_past_its_stop_is_no_new_trade(past, sender, who, new):
    """29 Dec 16:04: this post about yesterday's short was told as a new LONG. From the copied trader it could have been
    opened with real money, had a second model made the same guess."""
    said = past.post(CARRY, card("ZECUSDT", side="long", stop="135", new=new), who=sender)
    assert past.orders == [] and "🆕" not in said and "LONG" not in said
    if new is not False:                                      # (the model saying "not new" was always enough)
        assert "ZEC SHORT işleminden bahsetmiş" in said and "yeni işlem değil" in said and "ekside taşımaya devam" in said
        assert _open(who) == [("short", True)]                # he still has it, so his close will be understood ...
        ct._expire()
        assert _open(who) == [("short", True)]                # ... and the old stop does not take it off the list again
        said = past.post("ZEC kapattım", card("ZECUSDT", status="closed"), who=sender)
        assert who + " ZEC SHORT işlemini kapattı" in said and past.orders == [("close", "ZEC-USDT", "short", who)]


def test_talk_does_not_open_a_finished_trade_again(past):
    said = past.post("ZEC ne saçma coin", card("ZECUSDT"))                    # its stop was reached; he does not say he holds it
    assert "ZEC SHORT işleminden bahsetmiş" in said and _open("Beta") == [("short", False)]
    past.post(CARRY, card("ZECUSDT"))
    past.post("ZEC kapattım", card("ZECUSDT", status="closed"))
    assert "ZEC hakkında yazmış" in past.post(CARRY, card("ZECUSDT")) and _open("Beta") == [("short", False)]     # he closed it himself


def test_a_post_without_a_picture_must_say_that_a_trade_is_opened(past):
    for text, new, orders in [
            ("UNI short", True, 1), ("UNI shortladım", None, 1), ("uni ahort açtım", None, 1), ("UNI shortu taşımaya devam", None, 0),
            ("UNI short açmıştım, hâlâ tutuyorum", None, 0), ("UNI çok düşer bence", True, 0), ("UNI long", True, 0), ("UNI", None, 0)]:
        storage.save(ct.STATE, dict(ct._load(), signals=[]))
        said = past.post(text, card("UNIUSDT", new=new), who="alfa")
        assert len(past.orders) == orders and ("🆕" in said) == bool(orders), text
        assert orders or "UNI hakkında yazmış, *yeni işlem değil*" in said and text in said and not ct._load()["signals"], text


def test_a_picture_with_an_older_trade_on_it(past):
    old = card("ZECUSDT", entry="96", price="286")
    said = past.post("Güncelleme", old, who="alfa", pictures=["card"])                       # the same card, far in the red
    assert past.orders == [] and "yeni işlem değil" in said and _open("Alfa") == [("short", True)]
    storage.save(ct.STATE, dict(ct._load(), signals=[dict(s, open=True, stop=135.0) for s in ct._load()["signals"]]))
    past.post("", card("ZECUSDT", side="long"), who="alfa", pictures=["chart"])             # nothing on it tells the direction
    assert past.orders == []


def test_going_in_again_after_the_stop_is_a_new_trade(past):
    past.post("ZEC short 320 stop", card("ZECUSDT", entry="285.5", price="286", stop="320"), who="alfa", pictures=["card"])
    assert [a[0] for a in past.orders] == ["open"] and past.orders[0][1]["side"] == "short"


def test_the_other_way_round_is_a_new_trade_when_the_post_says_so(past):
    past.post("ZEC long", card("ZECUSDT", side="long", entry="285.5", price="286"), who="alfa", pictures=["card"])
    assert [(a[0], a[1]["side"]) for a in past.orders] == [("open", "long")]


def test_a_direction_nobody_confirmed_is_said_on_the_card(past, monkeypatch):
    monkeypatch.setattr(ct, "_confirm_sides", lambda items, parts, text: [it.update(doubt=True) for it in items])
    assert "Yönünden (long/short) emin değilim" in past.post("", card("UNIUSDT", entry="4.25"), pictures=["card"])


def test_status_does_not_say_he_closed_what_only_reached_its_stop(past):
    ct._expire()
    assert brain.ask("trade durum", store=False).count("fiyat stopuna değdi") == 2


def test_a_wrong_report_can_be_taken_off_the_list(past, monkeypatch):
    ct._expire()
    st = ct._load()
    st["signals"].append({"trader": "Beta", "symbol": "ZEC-USDT", "side": "long", "open": True, "entry": 286.0, "t": ct.time.time()})
    ct._save(st)
    assert "Beta ZEC LONG kaydını" in brain.ask("trade unut zec", store=False)
    assert _open("Beta") == [("short", False)]
    assert "kaydı yok" in brain.ask("trade unut ZEC", store=False)
    st["signals"][-1].update(side="short")
    ct._save(st)
    monkeypatch.setattr(ct.autotrade, "held", lambda: {"ZEC-USDT|short"})                   # a copy that is open is never forgotten
    assert "kaydı yok" in brain.ask("trade unut ZEC", store=False) and _open("Beta")[-1] == ("short", True)


# ---------------------------------------------------------------- updates (29 Dec: 287 real posts held against what was done)
@pytest.fixture
def mine(past, monkeypatch):
    """Alfa's and Beta's trades of `past` are gone; he holds a copy of Alfa's UNI short and of Beta's CLO short."""
    held = {"UNI-USDT|short": {"trader": "Alfa", "entries": 1}, "CLO-USDT|short": {"trader": "Beta", "entries": 1}}
    monkeypatch.setattr(ct.autotrade, "_load", lambda: {"held": held, "mode": "live", "closing": {}})
    monkeypatch.setattr(ct, "_expire", lambda: None)
    old = ct.time.time() - 3 * 86400
    past.price.update({"UNI-USDT": 4.25, "CLO-USDT": 0.0669})
    storage.save(ct.STATE, dict(ct._load(), signals=[
        {"trader": who, "symbol": sym, "side": "short", "open": True, "entry": e, "size": None, "t": old, "stop": None, "src": "",
         "told": [""]}
        for who, sym, e in (("Alfa", "UNI-USDT", 5.0), ("Beta", "CLO-USDT", 0.08), ("Alfa", "ZEC-USDT", 200.0))]))
    past.held = held
    return past


def test_closing_the_rest_is_a_close_not_a_cut(mine):
    """12 Nov: "I close the remaining 30% completely" closed 30% of the copy and left the rest open."""
    done = dict(status="closed", closed_pct=30)
    mine.post("UNI pozisyonumun kalan %30'unu da tamamen kapatıyorum.", card("UNIUSDT", **done), who="alfa")
    assert mine.orders == [("close", "UNI-USDT", "short", "Alfa")]
    mine.post("CLO güncelleme, komple kapattım", card("CLOUSDT", **done))
    assert mine.orders == [("close", "CLO-USDT", "short", "Beta")]


@pytest.mark.parametrize("text", ["UNI yarısını kapattım", "UNI yarısını kapattım, kalanını taşıyorum",
                                  "UNI kalan yarısı duruyor. %50 kapattım"])
def test_a_part_stays_a_part(mine, text):
    mine.post(text, card("UNIUSDT", status="closed", closed_pct=50), who="alfa")
    assert mine.orders == [("reduce", "UNI-USDT", "short", 0.5, "Alfa")]


def test_a_turned_trade_told_twice_is_not_closed_again(mine):
    """9 Sep: "I close the long and go short", posted twice; the second one closed the new short."""
    turned = card("ZECUSDT", status="closed"), card("ZECUSDT", side="long", entry="286", price="286", new=True)
    mine.post("ZEC shortu kapatıp long açtım", *turned, who="alfa", pictures=["card"])
    assert [a[0] for a in mine.orders] == ["close", "open"]
    mine.post("ZEC shortu kapatıp long açtım", *turned, who="alfa", pictures=["card"])
    assert mine.orders == [] and _open("Alfa")[-1] == ("long", True)


def test_a_first_target_with_the_rest_still_open_closes_nothing(mine):
    """19 Aug: one card closed, one open, "I carry the rest to TP2": the whole copy was closed."""
    said = mine.post("UNI TP1 geldi. Kalan pozisyonu TP2'ye kadar taşıyacağım.", card("UNIUSDT", entry="5"),
                     card("UNIUSDT", entry="4.9", status="closed"), who="alfa", pictures=["a", "b"])
    assert mine.orders == [] and "işlem sürüyor saydım, kapatmadım" in said and "trade kapat UNI" in said
    mine.post("UNI kapattım, tekrar shortladım", card("UNIUSDT", status="closed"), card("UNIUSDT", entry="4.25", price="4.25", new=True),
              who="alfa", pictures=["a", "b"])
    assert [a[0] for a in mine.orders] == ["close", "open"]            # closed and opened anew is both


def test_a_new_call_is_not_lost_behind_an_old_trade(mine):
    """23 Dec: "INJ short, I write it here first" was passed over: an INJ short of November had never been told closed."""
    said = mine.post("ZEC short arkadaşlar ilk buraya yazıyorum birazdan tweet atarım", card("ZECUSDT", new=True), who="alfa")
    assert [(a[0], a[1]["symbol"]) for a in mine.orders] == [("open", "ZEC-USDT")] and "🆕" in said
    assert _open("Alfa").count(("short", True)) == 2 and len(_open("Alfa")) == 3
    mine.post("$zec short", card("ZECUSDT", new=True), who="alfa")                       # minutes later: the same call again
    assert mine.orders == []
    said = mine.post("UNI short, ilk size yazıyorum", card("UNIUSDT", new=True), who="alfa")
    assert mine.orders == [] and "sende zaten açık, hiçbir şey yapmadım" in said          # the copy is still there: not doubled


def test_talk_or_a_new_card_of_an_old_trade_goes_the_usual_way(mine):
    mine.post("ZEC hakkında ilk buraya yazıyorum", card("ZECUSDT", new=True), who="alfa")        # no direction: not a call
    assert mine.orders == [] and _open("Alfa").count(("short", True)) == 2
    said = mine.post("", card("ZECUSDT", entry="285.5", price="286", new=True), who="alfa", pictures=["card"])
    assert [a[0] for a in mine.orders] == ["open"] and "🆕" in said and _open("Alfa").count(("short", True)) == 2


def test_the_copy_of_the_other_trader_is_not_his_business(mine):
    st = ct._load()
    st["signals"].append(dict(st["signals"][0], trader="Beta"))                # both are short UNI, the copy is Alfa's
    ct._save(st)
    assert mine.post("UNI güzel gidiyor", card("UNIUSDT")) == ""


def test_what_he_announces_is_new_whatever_the_reader_says(mine):
    """14 Oct: "HYPE long with a stop at 77, I post it on X in a moment", with the entry of July from the list, "new": false."""
    mine.post("240$ stoplu ZEC long. Birazdan X'te paylaşacağım.",
              card("ZECUSDT", side="long", entry="200", stop="240", new=False), who="alfa")
    (kind, p), = mine.orders
    assert (kind, p["side"], p["stop"], p["their_entry"]) == ("open", "long", 240.0, None)
    st = ct._load()
    st["signals"][-1]["t"] -= 20 * 3600
    st["signals"][-1]["moved"] -= 20 * 3600
    ct._save(st)
    mine.price["ZEC-USDT"] = 282.0
    mine.held["ZEC-USDT|long"] = {"trader": "Alfa"}
    mine.post("#zec long stop 230$", card("ZECUSDT", side="long", entry="282.5", price="282"), who="alfa", pictures=["card"])
    assert mine.orders == []                                             # its card, a day later: no second position


@pytest.mark.parametrize("text, cards, part", [
    ("UNI stopunu girişe çekiyorum", [card("UNIUSDT", new=False)], "Stopunu değiştirdiyse ben değiştirmem"),
    ("UNI güzel gidiyor", [card("UNIUSDT")], "Kapatma, küçültme ya da ekleme görmedim"),
    ("UNI'ye ekleme yaptım", [card("UNIUSDT")], "ne kadar eklediği belli değil"),
    ("$uni ne güzel düştü", [], "UNI SHORT hakkında yazdı"),
    ("ZEC taşıyorum. UNI de öyle", [card("ZECUSDT")], "UNI SHORT hakkında yazdı"),
    ("Bu işlem stop oldu, diğerleri devam", [], "bir şey kapatmış olabilir ama hangisi, anlayamadım")])
def test_he_hears_it_when_a_post_about_an_open_copy_changed_nothing(mine, text, cards, part):
    said = mine.post(text, *cards, who="alfa", pictures=["x"] if "ekleme" in text else ())
    assert mine.orders == [] and part in said and text in said and "trade kapat UNI" in said and "CLO" not in said


def test_he_is_not_told_what_does_not_concern_his_copies(mine):
    assert mine.post("UNI güzel gidiyor", card("UNIUSDT"), who="alfa") and not mine.post("UNI güzel gidiyor", card("UNIUSDT"), who="alfa")
    for text in ("$BTC stop oldu, piyasa kötü", "günaydın", "I go home", "Stop olmadan işlem almayın"):
        assert mine.post(text, who="alfa") == "", text
    assert mine.post("", card("UNIUSDT", entry="5"), who="alfa", pictures=["card"]) == ""              # the same card without a word


def test_more_words_of_a_close_are_read_at_all(mine):
    from jarvis.skills import telegram_watch as tw
    for text in ("stoplandım", "TP1 geldi", "hedef geldi", "pozdan çıktım", "kârı aldım", "patladık", "likit oldum", "zararına sattım"):
        assert tw.WORTH.search(text), text
    assert not tw.WORTH.search("günaydın arkadaşlar") and ct.concerns("CLO ne yapıyor") and ct.concerns("#uni")
    assert not ct.concerns("yakın clo") and not ct.concerns("BTC")


# ---------------------------------------------------------------- old and new trades, told in two chats (see also test_two_chats.py)
@pytest.fixture
def chats(mine, monkeypatch):
    """post(chat, text, hours=…, **card): one post of Alfa about ZEC; copies are opened and closed as ordered. No trades to begin with."""
    clock, real = [0.0], ct.time.time
    monkeypatch.setattr(ct.time, "time", lambda: real() + clock[0])
    storage.save(ct.STATE, dict(ct._load(), signals=[]))
    mine.held.clear()

    def post(chat, text, hours=0.0, price=None, card_=True, portrait=False, **kw):
        clock[0] += hours * 3600
        mine.price["ZEC-USDT"] = price or mine.price["ZEC-USDT"]
        if card_ and "entry" in kw and not portrait:
            kw.setdefault("price", str(mine.price["ZEC-USDT"]))
            kw.setdefault("leverage", "20")                   # every card of six months shows it
        mine.reads, mine.said[:], mine.orders[:] = [card("ZECUSDT", **kw)], [], []
        ct.auto(["card"] if card_ else [], text, "alfa", mine.said.append, src=chat)
        for a in mine.orders:
            key = "ZEC-USDT|" + (a[1]["side"] if isinstance(a[1], dict) else a[2])
            if a[0] == "close":
                mine.held.pop(key, None)
            else:
                mine.held.setdefault(key, {"trader": "Alfa"})
        return [a[0] for a in mine.orders]
    chats_ = pytypes.SimpleNamespace(post=post, said=mine.said, held=mine.held)
    return chats_


def test_a_late_second_telling_of_a_close_spares_the_new_trade(chats):
    done = dict(status="closed")
    assert chats.post("A", "ZEC short", price=300, entry="300", new=True) == ["open"]
    assert chats.post("B", "ZEC short", hours=.1, entry="300", new=True) == []
    assert chats.post("A", "ZEC kapattım", hours=5, price=280, **done) == ["close"]
    assert chats.post("A", "ZEC short", hours=1, price=290, entry="290", new=True) == ["open"]
    assert chats.post("B", "ZEC kapattım", hours=1, card_=False, **done) == [] and "yeni işleme dokunmadım" in chats.said[0]
    assert "trade kapat ZEC" in chats.said[0] and chats.held
    assert chats.post("B", "ZEC kapattım", hours=1, card_=False, **done) == ["close"]                  # its second one is the new trade's


def test_a_close_with_the_card_of_the_new_trade_closes_it(chats):
    done = dict(status="closed")
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.post("A", "ZEC kapattım", hours=5, price=280, **done)
    chats.post("A", "ZEC short", hours=1, price=290, entry="290", new=True)
    assert chats.post("B", "ZEC kapattım", hours=1, entry="300", **done) == []
    chats.post("B", "ZEC short", entry="290", new=True)
    assert chats.post("B", "ZEC kapattım", hours=1, entry="290", **done) == ["close"]


@pytest.mark.parametrize("told, kw", [(True, dict(card_=False)), (False, dict(entry="290.5"))])
def test_a_close_only_told_in_the_other_chat_closes_the_new_trade(chats, told, kw):
    """The chat has told the new trade already, or the card shows its entry: then it is not the old close told late."""
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.post("A", "ZEC kapattım", hours=5, price=280, status="closed")
    chats.post("A", "ZEC short", hours=1, price=290, entry="290", new=True)
    if told:
        assert chats.post("B", "ZEC short", hours=.2, entry="290", new=True) == []
    assert chats.post("B", "ZEC kapattım", hours=1, status="closed", **kw) == ["close"]


def test_an_addition_told_only_in_the_other_chat(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    assert chats.post("B", "ZEC ekleme yaptım", hours=2, price=307, entry="303.5") == ["add"]


def test_an_addition_near_the_price_is_no_new_trade(chats):
    """5 Nov: "I added a little", the average half a percent beside the price, was taken for going in anew."""
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    assert chats.post("A", "ZEC ekleme yaptım", hours=2, price=305.5, entry="304.5") == ["add"]
    chats.held.clear()                                        # without a copy it would have been opened
    assert chats.post("A", "ZEC ekleme yaptım", hours=2, price=311, entry="310") == ["add"]


def test_going_in_anew_forgets_who_told_the_trade_before(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.post("B", "ZEC short", hours=.1, entry="300", new=True)
    assert chats.post("A", "ZEC short", hours=50, price=350, entry="350", new=True) == ["again"]
    assert chats.post("A", "ZEC kapattım", hours=1, status="closed") == ["close"]
    assert chats.post("B", "ZEC short", hours=.5, price=340, entry="350", new=True) == []


def test_a_close_ends_every_record_of_the_trade(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    st = ct._load()
    st["signals"].append(dict(st["signals"][0]))
    ct._save(st)
    assert chats.post("A", "ZEC kapattım", hours=1, status="closed") == ["close"]
    assert not any(s["open"] for s in ct._load()["signals"])


@pytest.mark.parametrize("hours, entry", [(.1, "306"), (3, "293"), (20, "300"), (3, None)])
def test_the_same_opening_hours_later_with_the_numbers_of_his_other_account(chats, hours, entry):
    """Until 29 Dec half an hour was the limit: after that a card 2% away doubled the position."""
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    assert chats.post("B", "ZEC short", hours=hours, new=True, **({"entry": entry, "price": entry} if entry else {})) == []


def test_an_addition_told_in_both_chats_is_one(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    assert chats.post("A", "ZEC ekleme yaptım", hours=2, price=320, entry="310") == ["add"]
    assert chats.post("B", "ZEC short", hours=3, entry="300.5") == []                                  # the opening, late
    assert chats.post("B", "ZEC ekleme yaptım", entry="309") == []                                     # and the addition
    assert chats.post("A", "ZEC ekleme yaptım", hours=30, price=322, entry="311") == ["add"]           # a small step, but he says so


def test_an_addition_to_a_trade_that_is_over_opens_nothing(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    for new in (None, True):
        assert chats.post("B", "ZEC ekleme yaptım", hours=1, entry="300", new=new) == [] and "açık değil, girmedim" in chats.said[0]
    assert chats.post("B", "Yeni işlem ZEC short, bunu da ekledim", hours=30, price=350, entry="350", new=True) == ["open"]


def test_two_halves_told_twice_are_two_halves(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    half = dict(closed_pct=50, card_=False)
    assert chats.post("A", "ZEC yarısını kapattım", hours=1, **half) == ["reduce"]
    assert chats.post("A", "ZEC yarısını kapattım", hours=1, **half) == ["reduce"]
    assert [chats.post("B", "ZEC yarısını kapattım", hours=8, **half) for _ in range(3)] == [[], [], ["reduce"]]


@pytest.mark.parametrize("text, kw, orders", [
    ("ZEC short", dict(entry="301", price=280), []), ("ZEC short", dict(entry="306", price=280), []),
    ("ZEC short", dict(card_=False, new=True), []), ("ZEC tekrar short", dict(card_=False, new=True), ["open"]),
    ("ZEC short", dict(entry="280", price=280, new=True), ["open"])])
def test_a_closed_trade_told_late_in_the_other_chat(chats, text, kw, orders):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    assert chats.post("B", text, hours=1, **kw) == orders
    if not orders:
        assert "yeni değil" in chats.said[0] or "girmedim" in chats.said[0]


def test_a_card_with_the_old_numbers_long_after_is_not_passed_over_in_silence(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.held.clear()                                        # the copy was stopped out, he never wrote how his ended
    assert chats.post("A", "", hours=90, price=300.5, entry="300.4") == [] and "yeni mi eski mi belli değil" in chats.said[0]
    chats.held["ZEC-USDT|short"] = {"trader": "Alfa"}
    assert chats.post("A", "", hours=90, price=300.5, entry="300.4") == [] and not chats.said


def test_what_was_told_last_stays_in_the_memory(chats):
    st = ct._load()
    now = ct.time.time()
    st["signals"] = [{"symbol": "S%d" % i, "side": "short", "trader": "Alfa", "open": i == 0, "t": now - 9000 + i, "entry": 1.0,
                      "over": now if i == 1 else None} for i in range(ct.KEEP + 20)]
    ct._save(st)
    kept = [s["symbol"] for s in ct._load()["signals"]]
    assert len(kept) == ct.KEEP and kept[:2] == ["S0", "S1"] and kept[-1] == "S%d" % (ct.KEEP + 19) and "S2" not in kept


def test_a_trade_put_back_without_its_entry_does_not_break_the_reading(chats):
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    st = ct._load()
    st["signals"][-1].update(entry=None, at={"A": 300.0})
    ct._save(st)
    chats.post("A", "ZEC ekleme yaptım", hours=2, price=320, entry="310")
    assert "önce ?" in chats.said[0]


# ---------------------------------------------------------------- a portrait is no card
def test_the_portrait_of_a_shared_link_is_no_card(chats):
    """9 of the 69 pictures in six months were the trader's portrait, from the preview of a link. A post with only that is a
    post without a picture: it opens nothing unless its words do."""
    chats.post("A", "ZEC short", price=300, entry="300", new=True)
    chats.held.clear()                                                    # over here; the side below is a guess of the model
    for kw in (dict(), dict(entry="300"), dict(entry="1.35")):
        assert chats.post("A", "bu coinin stopunu 1.35 diye attım, zararda taşıyorum", hours=1, side="long",
                          portrait=True, new=True, **kw) == [], kw
        assert "yeni işlem değil" in chats.said[0]
    assert chats.post("A", "zec tekrar shortladım 310$ dan", hours=1, price=310, entry="310", portrait=True, new=True) == ["open"]
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    chats.post("A", "zec tekrar shortladım", hours=30, price=350, entry="310", portrait=True, new=True)
    assert "310" not in chats.said[0] and ct._load()["signals"][-1]["entry"] == 350             # 310 was copied from the older trade


def test_a_real_card_without_words_still_opens(chats):
    assert chats.post("A", "", price=300, entry="299.8", new=True) == ["open"]
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    assert chats.post("A", "", hours=30, price=350, entry="350", leverage=None, pnl_pct="-0.4", new=True) == ["open"]
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    assert chats.post("A", "", hours=30, price=400, entry="400", leverage=None, new=True) == ["open"]      # a price that is new
    chats.held.clear()
    chats.post("A", "", hours=90, price=400.5, entry="400", leverage=None, pnl_pct="-0.2")                 # the profit shows: a card
    assert "yeni mi eski mi belli değil" in chats.said[0]


# ---------------------------------------------------------------- the diary
def test_the_diary_shows_what_was_read_and_decided(chats):
    storage.save(ct.DIARY, [])
    assert "Günlük boş" in brain.ask("trade günlük", store=False)
    chats.post("A", "ZEC short", price=300, entry="300", stop="330", new=True)
    chats.post("B", "günaydın", hours=1, card_=False)
    chats.post("A", "ZEC yarısını kapattım", hours=1, status="closed", closed_pct="50")
    chats.post("A", "ZEC kapattım", hours=1, status="closed")
    rows = storage.load(ct.DIARY, [])
    assert rows[0]["read"][0]["stop"] == 330 and rows[0]["src"] == "A" and rows[0]["pictures"] == 1 and "ZEC" in rows[0]["said"][0]
    out = brain.ask("trade günlük 3", store=False)
    assert "Son 3" in out and "okudum: ZECUSDT SHORT (kapandı) · karar: kapatma ZEC SHORT" in out
    assert "(%50 kapandı) · karar: küçültme ZEC SHORT" in out and "açma" not in out
    assert "karar: açma ZEC SHORT" in brain.ask("trade gunluk", store=False)


def test_a_post_that_could_not_be_read_is_in_the_diary_once(chats, monkeypatch):
    storage.save(ct.DIARY, [])

    def down(*a, **kw):
        raise RuntimeError("no model")
    monkeypatch.setattr(ct, "_read", down)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            chats.post("A", "ZEC short", entry="300")
    assert len(storage.load(ct.DIARY, [])) == 1 and "okuyamadım" in brain.ask("trade günlük", store=False)


def test_a_broken_diary_costs_no_order(chats, monkeypatch):
    real = storage.save
    monkeypatch.setattr(storage, "save", lambda name, data: 1 / 0 if name == ct.DIARY else real(name, data))
    assert chats.post("A", "ZEC short", price=300, entry="300", new=True) == ["open"]


def test_the_diary_does_not_grow(chats, monkeypatch):
    monkeypatch.setattr(ct, "DIARY_KEEP", 2)
    storage.save(ct.DIARY, [])
    for i in range(4):
        chats.post("A", "post %d" % i, hours=1, card_=False)
    assert [r["text"] for r in storage.load(ct.DIARY, [])] == ["«post 2»", "«post 3»"]
