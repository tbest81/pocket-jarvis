"""What a trader's words may do and what not. On 30 Dec readers who had never seen this code found these; each case goes the whole way:
post, decision, order, fake BingX. ("Alfa" is copied, "Beta" only reported.)"""
import json
import types as pytypes

import pytest

from jarvis import llm, storage
from jarvis.skills import autotrade as at, bingx, copytrade as ct
from test_autotrade import Ex

RULES = [{"symbol": s + "-USDT", "quantityPrecision": n, "pricePrecision": p, "tradeMinQuantity": 10 ** -n, "tradeMinUSDT": 2, "status": 1}
         for s, n, p in (("ZEC", 3, 2), ("SOL", 2, 2), ("BTC", 5, 1), ("TON", 1, 4), ("SUI", 1, 4), ("1000PEPE", 0, 6), ("DOGE", 0, 5),
                         ("龙虾", 0, 5))]
PRICES = {"ZEC": 480.0, "SOL": 150.0, "BTC": 62000.0, "TON": 5.0, "SUI": 3.0, "1000PEPE": .0104, "DOGE": .29, "龙虾": .02}


class World:
    def __init__(self, monkeypatch):
        self.ex, self.said, self.clock, self.asked, self.reads = Ex(hedge=True), [], [1.8e9], [], []
        self.ex.prices = {s + "-USDT": p for s, p in PRICES.items()}
        now = pytypes.SimpleNamespace(**{k: getattr(at.time, k) for k in ("strftime", "monotonic", "localtime", "time_ns")},
                                      time=lambda: self.clock[0], sleep=lambda s: self.clock.__setitem__(0, self.clock[0] + s))
        for m in (at, ct):
            monkeypatch.setattr(m, "time", now)
        monkeypatch.setattr(at, "_creds", lambda: ("k", "s"))
        monkeypatch.setattr(at, "_call", lambda m, pa, p=None: self.ex.call(m, pa, p))
        monkeypatch.setattr(at, "_book", lambda sym: (self.ex.prices[sym],) * 2)
        monkeypatch.setattr(at, "_spawn", lambda fn, sym, notify, *a: at._run(fn, sym, notify, *a))
        monkeypatch.setattr(at, "_notify_later", [self.said.append])
        monkeypatch.setattr(at, "_called_off", {})
        monkeypatch.setattr(bingx, "_positions", self.ex.positions)
        monkeypatch.setattr(bingx, "_get", lambda *a, **k: [])
        monkeypatch.setattr(ct, "_contract_rows", lambda: RULES)
        monkeypatch.setattr(ct, "_equity", lambda: 900.0)
        monkeypatch.setattr(ct, "_prices", lambda: dict(self.ex.prices))
        monkeypatch.setattr(ct, "_talk", lambda *a: None)
        monkeypatch.setattr(llm, "call", self.model)
        storage.save(at.STATE, {"mode": "live"})
        storage.save(ct.STATE, {"signals": []})

    def model(self, contents, **kw):
        self.asked.append(contents[-1])
        return pytypes.SimpleNamespace(text=json.dumps({"trades": self.reads}), candidates=[])

    def post(self, text, *cards, who="alfa", hours=1.0, src="-1", pictures=0, answers=None, late=0, reshared=False, **prices):
        """One post, and what he hears of it. cards: what the model reads; a coin alone stands for {"symbol": coin, "side": "short"}."""
        self.clock[0] += hours * 3600
        self.ex.prices.update({c + "-USDT": p for c, p in prices.items()})
        self.reads, self.said[:] = [dict({"symbol": "ZECUSDT", "side": "short", "status": "open"}, **c) for c in cards], []
        ct.auto(["card"] * pictures, text + (ct.REPLY % answers if answers else ""), who + "_tg", self.said.append, src=src,
                uid="%s/%d" % (src, self.clock[0]), late=late, **{"reshared": True} if reshared else {})
        return "\n".join(self.said)

    def has(self, coin="ZEC", side="short"):
        """USDT of the copy, to the nearest one at the price it was opened at."""
        return round(self.ex.pos.get((coin + "-USDT", side), 0) * PRICES[coin])

    def order(self, text):
        self.said[:] = []
        for module in (ct, at):
            for rx, fn in module.COMMANDS:
                m = rx.search(text)
                if m:
                    said = fn(text, m)
                    if said is not None:
                        return "\n".join([said, *self.said])


@pytest.fixture
def w(monkeypatch):
    return World(monkeypatch)


SHUT, NEW = {"status": "closed"}, {"new": True}
HALF = dict(SHUT, closed_pct=50)


@pytest.fixture
def inside(w):
    w.post("ZEC short", dict(NEW, entry="480", price="480", leverage="20"), pictures=1)
    assert w.has() == 100
    return w


@pytest.mark.parametrize("text, left", [
    ("ZEC yarısını kapattım, kalanını TP2'de kapatacağım", 50), ("ZEC yarısını kapattım kalanını kapatmadım", 50),
    ("ZEC yarısını kapattım, kalanı stop olursa çıkarım", 50), ("ZEC yarısını kapattım, tamamını kapatmak için erken", 50),
    ("ZEC kalan %50 de girişte stop oldu", 0), ("ZEC son %50'yi de kapattım", 0), ("ZEC kalanını da sattım", 0),
    ("Closed the remaining 50% of my ZEC", 0), ("ZEC pozisyonumun kalanını burada kapatıyorum", 0)])
def test_the_rest_is_closed_only_when_he_has_closed_it(inside, text, left):
    inside.post(text, HALF)
    assert inside.has() == left


def test_all_of_one_coin_is_not_all_of_the_other(inside):
    inside.post("SOL short", dict(NEW, symbol="SOLUSDT", entry="150", price="150", leverage="20"), pictures=1)
    inside.post("SOL yarısını kapattım, ZEC'in kalanını da kapattım", dict(HALF, symbol="SOLUSDT"), HALF)
    assert inside.has("SOL") in (49, 50) and not inside.has()


def test_the_closed_half_and_the_half_that_runs_on_two_cards(inside):
    card = {"entry": "480", "price": "440", "leverage": "20", "pnl_pct": "+166.6"}
    inside.post("ZEC", dict(card, status="closed"), dict(card, closed_pct=50), pictures=2, ZEC=440.0)
    assert inside.has() == 50


@pytest.mark.parametrize("text, card", [
    ("ZEC shortu birazdan kapatıyorum, hazır olun", {"new": False}), ("ZEC short güncellemesini birazdan paylaşırım", {}),
    ("ZEC shortun stopunu girişe aldım", {"stop": "480"}), ("ZEC shortta kâr aldım", {}),
    ("ZEC short açmıştım dün, iyi gidiyor", {}),
    ("ZEC short 490 limit emri koydum, tetiklenirse yazarım", dict(NEW, entry="490", stop="560")),
    ("490'a ZEC short emri girdim", dict(NEW, entry="490")),
    ("ZEC short order bıraktım, dolduğunda haber veririm", dict(NEW, entry="490"))])
def test_what_opens_nothing(w, text, card):
    w.post(text, card)
    assert not w.ex.entries()


def test_what_does_open(w):
    assert "açıldı" in w.post("ZEC short. İlk buraya yazıyorum, birazdan tweet atarım", {})
    assert "açıldı" in w.post("SOL short emrim doldu, 150'den girdim", dict(NEW, symbol="SOL", entry="150"))
    assert w.has() == 100 and 98 < w.has("SOL") <= 100


@pytest.mark.parametrize("text, older, opens", [
    ("DOGE TP1 geldi ✅", "DOGE short açtım", False), ("Ben bu shorta girmedim", "DOGE short açtım", False),
    ("evet", "DOGE short mu", False),
    ("ben de shortladım", "DOGE nasıl", True), ("DOGE short", "ne alalım hocam", True)])
def test_an_answer_opens_only_by_its_own_words(w, text, older, opens):
    w.post(text, dict(NEW, symbol="DOGE"), answers=older)
    assert bool(w.ex.entries()) is opens


def test_the_price_he_writes_with_a_point_or_a_k_counts(w):
    for text, entry in (("BTC 65.000'den short açtım, stop 68.000", "65.000"), ("BTC 65k'dan short açtım", "65k")):
        assert "%4.6 uzaklaşmış" in w.post(text, dict(NEW, symbol="BTC", entry=entry), hours=30)
    assert not w.ex.entries() and "açıldı" in w.post("BTC 62.100'den short açtım", dict(NEW, symbol="BTC", entry="62.100"), hours=30)


def test_a_share_of_his_account_is_a_size_only_with_it(w):
    assert ct._share("Kasamın %60'ı boşta, ZEC short açtım") is None and ct._share("Bakiyemin 20’de 1’i ile işlem açtım") == .05
    assert ct._share("Kasamın %5'iyle girdim") == .05 and ct._share("Bakiyemin yarısı ile shortladım") == .5


def test_one_trade_on_two_cards_is_entered_once_and_a_close_comes_first(w):
    a, b = ({"entry": e, "price": e, "leverage": lev, "new": True} for e, lev in (("480", "20"), ("487", "10")))
    w.post("ZEC short", a, b, pictures=2)
    assert w.has() == 100 and len(w.ex.entries()) == 1
    w.post("ZEC'i kapatıp tekrar shortladım", dict(NEW, entry="480", price="480", leverage="20"), SHUT, pictures=1, hours=5)
    assert w.has() == 100 and len(w.ex.entries()) == 2


def test_the_card_of_a_trade_that_is_over_touches_nothing(w):
    w.post("ZEC short", dict(NEW, entry="450.35", price="450", leverage="20"), pictures=1, ZEC=450.0)
    w.post("ZEC kapattım", SHUT, ZEC=400.0)
    old = {"entry": "450.35", "price": "451", "leverage": "20"}
    said = w.post("ZEC 🔥", old, pictures=1, hours=9, ZEC=451.0)
    assert "eski kartı olabilir" in said and "trade gir ZEC" in said and len(w.ex.entries()) == 1               # his old card, no new trade
    w.post("ZEC short tekrar", dict(NEW, entry="480", price="480", leverage="20"), pictures=1, hours=30, ZEC=480.0)
    assert w.has() == 100
    said = w.post("Dünkü ZEC sonucu", dict(SHUT, entry="450.35", price="400", leverage="20", pnl_pct="+223"), pictures=1)
    assert w.has() == 100 and "bitmiş işleminden" in said and "trade kapat ZEC" in said
    w.post("ZEC kapandı", dict(SHUT, entry="480", price="470", leverage="20", pnl_pct="+41"), pictures=1)
    assert not w.has()


def test_a_post_from_long_ago_shared_again(inside):
    said = inside.post("SOL short açtım", dict(NEW, symbol="SOL"), late=11 * 86400, reshared=True)
    assert "11 gün önceki paylaşımı" in said and "trade gir SOL" in said and not inside.has("SOL")
    assert "bitmiş işleminden" in inside.post("ZEC kapattım", SHUT, late=11 * 86400, reshared=True) and inside.has() == 100
    assert "yoldaydı" not in inside.post("ZEC kapattım", SHUT, late=1800) and not inside.has()                   # late, but after the entry


# ---------------------------------------------------------------- whose trade
def test_the_second_trader_closes_only_his_own(inside):
    for text in ("Stop oldum", "ZEC kapattım", "Tüm shortlarımı kapattım"):                  # the model took the name from its list
        said = inside.post(text, dict(SHUT, trader="Alfa"), who="beta")
        assert inside.has() == 100 and "Beta, ZEC kapattığını yazdı" in said and "trade kapat ZEC" in said
    assert "This post was written by Beta." in inside.asked[-1] and "This post was written by Alfa." not in inside.asked[-1]
    inside.post("ZEC short kapandı https://x.com/alfa_x/status/2120000000000000000", SHUT, who="beta")
    assert not inside.has()                                                                  # he passes on the first one's own post


def test_what_the_first_trader_says_of_others_is_not_his(inside):
    assert "kapattı" in inside.post("Beta ZEC shortunu kapatmış, helal", dict(SHUT, trader="Beta")) and inside.has() == 100
    inside.post("Beta SOL short açtı", dict(NEW, symbol="SOL", trader="Beta"))
    inside.post("yine girmiş 😂 https://x.com/jameswynn/status/2120000000000000000", dict(NEW, symbol="SOL", trader="James Wynn"))
    assert not inside.has("SOL")
    inside.post("SOL short açtım https://x.com/alfa_x/status/2120000000000000000", dict(NEW, symbol="SOL", trader="Alfa"))
    assert inside.has("SOL")


def test_a_close_that_fits_nothing_is_told(inside):
    for coin in ("ZECUSDC", "kPEPE"):
        assert "bir şey kapatmış olabilir" in inside.post("kapattım", dict(SHUT, symbol=coin))
    assert inside.has() == 100 and "%50" in inside.post("ZEC yarısını kapattım", dict(HALF, side="long")) and inside.has() == 50
    assert "kapattı" in inside.post("", dict(SHUT, side=None), pictures=1) and not inside.has()


def test_what_he_need_not_be_told(inside):
    """A close of a coin he is not in, and the same close told in the other chat too."""
    assert inside.post("SOL shortu kapattım", dict(SHUT, symbol="SOL")) == ""
    inside.post("SOL short", dict(NEW, symbol="SOLUSDT", entry="150", price="150", leverage="20"), pictures=1)
    assert "kapattı" in inside.post("ZEC kapattım", SHUT) and inside.has("SOL")
    assert inside.post("ZEC kapattım", SHUT, src="-2", hours=.1) == "" == inside.post("kapattım", SHUT, src="-3", hours=.1)


def test_a_close_of_the_other_direction_by_name_is_not_this_one(inside):
    said = inside.post("ZEC longu kapattım", dict(SHUT, side="long"))
    assert inside.has() == 100 and "eski LONG işleminin kapanışı saydım" in said and "trade kapat ZEC" in said


def test_a_card_that_fits_both_trades_is_of_the_open_one(w):
    for hours in (1, 30):                                                                    # twice from about the same price
        w.post("ZEC short", dict(NEW, entry="480.%d" % hours, price="480", leverage="20"), pictures=1, hours=hours, ZEC=480.0)
        w.post("ZEC kapandı", dict(SHUT, entry="480.2", price="470", leverage="20", pnl_pct="+42"), pictures=1, ZEC=470.0)
        assert not w.has() and len(w.ex.entries()) == (1 if hours == 1 else 2)


def test_the_card_of_a_finished_trade_says_nothing_about_the_open_one(w):
    """Its end was told in the other chat too, then its card once more there, while a newer trade of the coin is open: no second entry,
    and its end once more does not close the open one."""
    first, second = dict(NEW, entry="540.26", leverage="10"), dict(NEW, entry="598.55", leverage="10")
    w.post("ZEC short", dict(first, price="540.26"), pictures=1, src="-2", ZEC=540.26)
    w.post("ZEC kapattım", dict(SHUT, entry="540.26", leverage="10"), pictures=1, src="-2", hours=5, ZEC=495.9)
    w.post("ZEC shortladım", dict(second, price="598.55"), pictures=1, src="-2", hours=.4, ZEC=598.55)
    had = w.has()
    w.post("ZEC stop oldu", SHUT, src="-1", hours=2.5, ZEC=557.65)
    said = w.post("https://x.com/a/status/1", dict(first, price="557.65"), pictures=1, src="-1")
    assert w.has() == had and "bitmiş işleminin kartını (giriş 540.26)" in said and "Şu an buna giremem: fiyat" in said
    w.post("ZEC kapattım", dict(SHUT, entry="540.26", leverage="10"), pictures=1, src="-1")
    assert w.has() == had
    assert "kapatıldı" in w.post("ZEC kapattım", dict(SHUT, entry="598.55", leverage="10"), pictures=1, src="-2") and not w.has()


def test_the_opening_told_after_the_addition_is_no_news_and_hides_none(w):
    """Opened in words, added to with a card; then the other chat gets both, the opening first, with the numbers of another account."""
    w.post("ZEC shortladım", dict(NEW, leverage="10"), src="-2", ZEC=126.43)
    w.post("ZEC ekleme yaptım", dict(entry="131.51", price="136.59", leverage="10"), pictures=1, src="-2", hours=1, ZEC=136.59)
    had, n = w.has(), len(w.ex.entries())
    assert n == 2
    w.post("ZEC short", dict(NEW, entry="126.58", price="136.59", leverage="10"), pictures=1, src="-1", hours=.1)
    said = w.post("ZEC ekleme yaptım", dict(NEW, entry="131.75", price="136.59", leverage="10"), pictures=1, src="-1", hours=.02)
    assert w.has() == had and len(w.ex.entries()) == n and "ikinci kez" in said and "sınırına" not in said


@pytest.mark.parametrize("end_told", [False, True])
def test_a_late_card_does_not_enter_a_trade_that_is_over(w, end_told):
    """Opened and closed within the hour in one chat; the other one gets the card then, with the entry of another account (0.7% beside it).
    In such a trade nobody would be there to close mine. It is offered, because it can also be a new one."""
    w.post("ZEC short", dict(NEW, entry="480.26", price="480.26", leverage="20"), pictures=1, src="-2", ZEC=480.26)
    w.post("ZEC stop oldu", dict(SHUT, entry="480.26", leverage="20"), pictures=1, src="-2", hours=.6, ZEC=478.0)
    if end_told:
        w.post("ZEC stop oldu", SHUT, src="-1", hours=.05)
    said = w.post("https://x.com/a/status/1", dict(entry="476.9", price="477.6", leverage="20"), pictures=1, src="-1", hours=.1, ZEC=477.6)
    assert not w.has() and len(w.ex.entries()) == 1 and "kendim girmedim" in said and "trade gir ZEC" in said
    assert "Giriyorum" in w.order("trade gir ZEC") and w.has()


@pytest.mark.parametrize("hours, entry, mine", [(8, "480.9", False), (8, "485.0", True), (26, "480.9", True)])
def test_how_late_such_a_card_may_come(w, hours, entry, mine):
    """Half a day later only with nearly the same entry, and never when the model is sure that it is new."""
    w.post("ZEC short", dict(NEW, entry="480.26", price="480.26", leverage="20"), pictures=1, src="-2", ZEC=480.26)
    w.post("ZEC kapattım", dict(SHUT, entry="480.26", leverage="20"), pictures=1, src="-2", hours=1, ZEC=478.0)
    w.post("https://x.com/a/status/1", dict(entry=entry, price="482.0", leverage="20"), pictures=1, src="-1", hours=hours, ZEC=482.0)
    assert bool(w.has()) == mine


def test_the_late_end_of_a_trade_told_in_words_is_known_by_its_card(w):
    """"ZEC short" without a card, closed with one; a newer trade is open when the other chat tells that end: it is not the newer one."""
    w.post("ZEC short", dict(NEW, leverage="10"), src="-2", ZEC=229.9)
    w.post("ZEC stop oldu", dict(SHUT, entry="229.97", leverage="10"), pictures=1, src="-2", hours=30, ZEC=222.3)
    w.post("ZEC short", dict(NEW, entry="204.19", price="204.19", leverage="10"), pictures=1, src="-2", hours=2, ZEC=204.19)
    had = w.has()
    said = w.post("ZEC kapattım", dict(SHUT, entry="229.97", leverage="10"), pictures=1, src="-1", hours=7)
    assert w.has() == had and "bitmiş işleminden bahsediyor" in said and "trade kapat ZEC" in said


def test_an_old_card_of_the_same_chat_is_not_entered_either(w):
    """A few cents beside the entry of the trade that ended an hour ago, and the price is no longer there: not opened just now."""
    w.post("ZEC short", dict(NEW, entry="480.26", price="480.26", leverage="20"), pictures=1, ZEC=480.26)
    w.post("ZEC kapattım", dict(SHUT, entry="480.26", leverage="20"), pictures=1, hours=2, ZEC=470.0)
    said = w.post("ZEC", dict(entry="479.50", price="471.0", leverage="20"), pictures=1, hours=1, ZEC=471.0)
    assert not w.has() and "kendim girmedim" in said and "trade gir ZEC" in said
    assert "Giriyorum" in w.post("ZEC short", dict(NEW, entry="471.3", price="471.0", leverage="20"), pictures=1, hours=1) and w.has()


def test_what_he_adds_moves_the_average_towards_the_price(inside):
    """Both chats tell the addition within minutes; the card of the second account lies a hair on the other side: no second addition."""
    inside.post("ZEC ekleme yaptım", dict(entry="484.10", price="488.2", leverage="20"), pictures=1, src="-2", ZEC=488.2)
    n = len(inside.ex.entries())
    inside.post("ZEC short", dict(NEW, entry="484.90", price="488.2", leverage="20"), pictures=1, src="-1", hours=.1)
    said = inside.post("ZEC ekleme yaptım", dict(entry="483.80", price="488.2", leverage="20"), pictures=1, src="-1", hours=.01)
    assert len(inside.ex.entries()) == n and "eklemiş: ortalama" not in said


@pytest.mark.parametrize("entry, news", [("412", False), ("395", False), ("478.64", True)])
def test_a_card_at_the_price_of_now_is_not_the_one_of_words_hours_ago(w, entry, news):
    """"ZEC short" at 409; three hours later a card in the other chat: its card, or one opened just now, 17% higher? He was not told."""
    w.post("ZEC short açtım", dict(NEW, leverage="20"), src="-2", ZEC=409.0)
    n = len(w.ex.entries())
    said = w.post("ZEC short", dict(NEW, entry=entry, price=entry if news else "430", leverage="20"), pictures=1, src="-1", hours=3.4,
                  ZEC=478.64 if news else 430.0)
    assert ("yeniden girmiş" in said) == news and len(w.ex.entries()) == n + news


def test_the_card_of_the_opening_may_come_after_the_addition(w):
    """All in one chat within minutes: "short", an addition with its card, then the card of the opening, 1.2% beside the price of then."""
    w.post("ZEC shortladım", dict(NEW, leverage="10"), ZEC=126.43)
    w.post("ZEC ekleme yaptım", dict(entry="129.02", price="131.6", leverage="10"), pictures=1, hours=.1, ZEC=131.6)
    had, n = w.has(), len(w.ex.entries())
    said = w.post("bu da girişim", dict(NEW, entry="124.91", price="131.6", leverage="10"), pictures=1, hours=.1)
    assert n == 2 == len(w.ex.entries()) and w.has() == had and "yeniden girmiş" not in said and "sınırına" not in said
    assert "eklemiş: ortalama girişi 130.35 (önce 129.02)" in w.post(
        "ZEC ekleme", dict(entry="130.35", price="133.0", leverage="10"), pictures=1, hours=1, ZEC=133.0)       # what comes then is news


def test_a_close_does_not_vanish_behind_an_unknown_coin(inside, monkeypatch):
    first, second = [dict(SHUT, symbol="ZECUSDT", side="short"), dict(NEW, symbol="NOPE", side="short", status="open")], []
    second.append(first[1])
    answers = iter([first, second])
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytypes.SimpleNamespace(text=json.dumps({"trades": next(answers)}), candidates=[]))
    ct.auto(["card"], "kapattım", "alfa_tg", inside.said.append, src="-1")
    assert not inside.has()


def test_a_typed_name_is_meant_as_it_stands(w):
    assert "bulamadım" in w.post("$TOON short açtım", dict(NEW, symbol="TOON")) and "bulamadım" in w.post("ETH/BTC long", dict(
        NEW, symbol="SOL/BTC"))
    assert not w.ex.entries() and ct._resolve("TOON") == "TON-USDT"                          # read from a picture a letter may be too many
    assert "açıldı" in w.post("pepe short açtım", dict(NEW, symbol="PEPE")) and w.has("1000PEPE") == 100


# ---------------------------------------------------------------- stops
def test_the_stop_of_the_trade_holds_for_what_he_adds(w):
    w.post("ZEC short stop 560", dict(NEW, entry="480", price="480", stop="560", leverage="20"), pictures=1)
    w.post("ekledim", {"entry": "500", "price": "519", "leverage": "20", "pnl_pct": "-76"}, pictures=1, ZEC=519.0)
    assert {float(o["stopPrice"]) for o in w.ex.stops("ZEC-USDT")} == {560.0} and w.has() > 180


def test_a_stop_of_the_addition_is_not_called_the_stop_of_all(inside):
    said = inside.post("ekledim, stop 560", {"entry": "500", "price": "519", "stop": "560", "leverage": "20", "pnl_pct": "-76"}, pictures=1,
                       ZEC=519.0)
    assert "Stop 560 (eklediğim kısmın), öncekinin 960" in said


def test_a_stop_in_percent_counts_from_the_price_when_he_names_no_entry(w):
    said = w.post("ZEC short açtım stop %5", dict(NEW, stop_pct="5"))
    assert float(w.ex.stops("ZEC-USDT")[0]["stopPrice"]) == 504.0 and "kendi yok" not in said


def test_a_card_with_decimal_commas(w):
    assert "açıldı" in w.post("ZEC short", dict(NEW, entry="480", price="478,5", leverage="20", pnl_pct="+6,25"), pictures=1, ZEC=478.5)


# ---------------------------------------------------------------- his commands
def test_a_turkish_capital_i_and_other_letters(w):
    for coin in ("SUI", "龙虾"):
        w.post("short", dict(NEW, symbol=coin, entry=str(PRICES[coin]), price=str(PRICES[coin]), leverage="20"), pictures=1, hours=30)
        assert w.has(coin) and "Kapatıyorum" in w.order("trade kapat " + {"SUI": "SUİ"}.get(coin, coin)) and not w.has(coin)
    assert "Beta" in w.order("TRADE TAKİP İKİSİ") and ct._load()["follow"] == ["Alfa", "Beta"]
    assert "800.000 USDT" in w.order("TRADE KASA ALFA 800 BİN")


def test_one_of_two_directions_and_the_short_name(w):
    w.post("ZEC short", dict(NEW, entry="480", price="480", leverage="20"), pictures=1)
    w.post("ZEC long", dict(NEW, side="long", entry="480", price="480", leverage="20"), pictures=1)
    assert "ZEC LONG" in w.order("trade kapat ZEC long") and w.has() == 100 and not w.has(side="long")
    assert "ZEC'de benim açtığım long pozisyon yok" in w.order("trade kapat ZEC long") and w.has() == 100
    w.post("pepe short açtım", dict(NEW, symbol="PEPE"))
    assert "Kapatıyorum: 1000PEPE SHORT" in w.order("trade kapat PEPE") and not w.has("1000PEPE")
