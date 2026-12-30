"""What the traders write besides trades comes to him as information: which posts, once, not at night, and never in the way of a trade."""
import datetime
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis import brain, config, notify, registry, storage  # noqa: E402
from jarvis.skills import autotrade, copytrade, telegram_watch as tw, trader_words as words  # noqa: E402
import test_telegram_watch as tg  # noqa: E402
from test_telegram_watch import Client, check, msg  # noqa: E402

seen = tg.seen                                                                  # (the reader with a copytrade that only takes notes)
NOON = datetime.datetime(2026, 12, 30, 12, 0, tzinfo=config.TZ).timestamp()


@pytest.fixture(autouse=True)
def fresh():
    storage.save(words.STATE, None)
    yield
    storage.save(words.STATE, None)


def waiting():
    return [r[2] for r in words._load()["wait"]]


def message():
    """What he would read now."""
    return words._text(words._load()["wait"], time.time())


def sent(now=NOON):
    out = []
    words._send(lambda t: out.append(t) or True, now)
    return out


def at(hour, day=30):
    return datetime.datetime(2026, 12, day, hour, 5, tzinfo=config.TZ).timestamp()


def test_a_post_without_a_trade_reaches_him_and_a_trade_does_not(seen):
    check(Client(msg(1, "günaydın, bugün piyasa sakin"), msg(2, "$UNI Short"), msg(3, "herkes nasıl", sender=8)), seen)
    assert waiting() == ["günaydın, bugün piyasa sakin"] and [t for _, t, _ in seen.calls] == ["$UNI Short"] and not seen.said
    assert message() == "💬 *Beta yazdı*, yeni işlem görmedim\n«günaydın, bugün piyasa sakin»"
    assert len(sent()) == 1 and waiting() == [] and sent() == []                    # once


def reads(monkeypatch, *items):
    monkeypatch.setattr(copytrade, "_read", lambda parts, text, *a, **k: [dict(i) for i in items])


def test_a_post_that_was_read_without_finding_a_trade_reaches_him_too(monkeypatch):
    reads(monkeypatch)
    said = []
    assert copytrade.auto([b"x"], "Bakalım short tarafı ne yapacak", "alfa", said.append, uid="-100/5") == 0
    assert waiting() == ["Bakalım short tarafı ne yapacak"] and not said
    assert message() == "💬 *Alfa yazdı*, yeni işlem görmedim\n«Bakalım short tarafı ne yapacak» 🖼"


def test_nothing_comes_twice_when_the_bot_has_told_him_something(monkeypatch):
    """A post about an open copy that led to nothing is told by copytrade, with the way out: no second message about it."""
    reads(monkeypatch)
    monkeypatch.setattr(copytrade, "_unread", lambda items, text, sender: "ℹ️ Alfa, HOME hakkında yazdı")
    said = []
    assert copytrade.auto([], "HOME'da stopu taşıdım", "alfa", said.append, uid="-100/6") == 1
    assert said and waiting() == []


def test_a_card_of_a_trade_he_knows_is_not_called_a_post_without_a_trade(monkeypatch):
    """The second chat tells the same trade again: nothing is said about it, and it is no "yeni işlem görmedim" either."""
    reads(monkeypatch, {"name": "DOGE", "side": "short", "closed": False, "trader": "Alfa", "misread": False})
    for name, out in (("_prices", {}), ("_to_scale", None), ("_by_the_words", None), ("_confirm_cuts", None), ("_confirm_sides", None),
                      ("_equity", 200.0), ("_account", []), ("_handle", [])):
        monkeypatch.setattr(copytrade, name, lambda *a, out=out, **k: out)
    monkeypatch.setattr(copytrade, "_coin", lambda it: "DOGE-USDT")
    assert copytrade.auto([b"x"], "$DOGE short", "alfa", print, uid="-100/7") == 0 and waiting() == []


def test_an_answer_and_a_voice_message_that_name_no_trade(seen):
    voice = msg(3)
    voice.voice = True
    check(Client(msg(2, "aynen öyle", reply=msg(1, "Bugün sakin bir gün")), voice), seen)
    assert [r[2:] for r in words._load()["wait"]] == [["aynen öyle", "Bugün sakin bir gün", 0, False], ["", "", 0, True]]


def test_the_made_up_posts_of_the_check_are_no_news(monkeypatch):
    reads(monkeypatch)
    assert copytrade.auto([], "$DOGE short açtım.", "alfa", print) == 0 and waiting() == []


def test_the_same_words_in_the_other_chat_are_told_once():
    words.heard("Bu hafta dikkatli olun!", "alfa")
    words.heard("Bu hafta dikkatli olun https://x.com/alfa_x/status/1234567890123456789", "alfa")
    words.heard("bu hafta dikkatli olun", "trader_Beta")                             # the other trader says it too: his own words
    assert len(waiting()) == 2
    words.heard("", "alfa", pictures=1)
    words.heard("", "alfa", pictures=2)                                             # the same picture again, in the other chat
    assert len(waiting()) == 3


@pytest.mark.parametrize("text, sender, extra", [
    ("🔥🔥", "alfa", {}), ("", "alfa", {}), ("https://t.me/xyz", "alfa", {}), ("Selam millet", "somebody", {})])
def test_no_news(text, sender, extra):
    words.heard(text, sender, **extra)
    assert waiting() == []


def test_the_words_of_a_shared_x_post_and_of_an_answer():
    words.heard("https://x.com/alfa_x/status/1\n(Shared post: Alfa (@alfa_x) on X\nZEC ile telafi ederim (umarım))", "alfa", late=5000)
    words.heard("Bugün stop oldu. https://x.com/a/status/2\n(Shared post: Alfa (@alfa_x) on X Bugün stop oldu.)", "alfa")
    words.heard("aynen" + copytrade.REPLY % "Bugün bir şey açmam", "alfa")
    words.heard("evet" + copytrade.REPLY % "(only the picture shown here)", "alfa")
    text = message()
    assert "«ZEC ile telafi ederim (umarım)»" in text and "http" not in text and "«Bugün stop oldu.»" in text
    assert "«aynen» (↩️ şuna cevap: Bugün bir şey açmam)" in text and "«evet» (↩️ şuna cevap: bir resim)" in text
    assert text.startswith("💬 *Alfa 4 şey yazdı*, yeni işlem görmedim\n") and text.count("\n") == 4


def test_long_ones_are_cut_and_a_voice_message_is_named():
    words.heard("uzun " * 400, "alfa", pictures=3)
    text = message()
    assert len(text) < 800 and "…» 🖼 3 resim" in text
    storage.save(words.STATE, None)
    words.heard("", "alfa", spoken=True)
    assert message().startswith("💬 *Alfa konuştu*, yeni işlem görmedim\n🎤")
    storage.save(words.STATE, None)
    words.heard("", "alfa", pictures=1)
    assert message() == "💬 *Alfa resim attı*, yeni işlem görmedim\n🖼"


def test_what_comes_at_night_waits_for_the_morning():
    words.heard("gece notu", "alfa")
    words.heard("bir tane daha", "trader_Beta")
    assert sent(at(1)) == [] and sent(at(7)) == [] and len(waiting()) == 2
    text = sent(at(8))
    assert len(text) == 1 and "*Alfa ve Beta 2 şey yazdı*" in text[0] and " *Alfa* «gece notu»" in text[0] and waiting() == []


def test_what_whatsapp_does_not_take_is_sent_later():
    words.heard("not", "alfa")
    words._send(lambda t: False, NOON)
    assert waiting() == ["not"] and len(sent()) == 1 and waiting() == []


def test_a_flood_stays_short():
    for i in range(70):
        words.heard("yorum numarası %d" % i, "alfa")
    text = message()
    assert text.count("«") == words.MOST and "yorum numarası 69" in text and "ilk 38 tanesini yazmadım" in text


def test_he_switches_it_off_and_on():
    registry.load()
    words.heard("gece yazılmış, daha gitmedi", "alfa")
    assert "iletmem" in brain.ask("trade mesaj kapat", store=False) and waiting() == []
    words.heard("artık gelmesin", "alfa")
    assert waiting() == []
    assert "iletirim" in brain.ask("trade mesaj aç", store=False)
    words.heard("yine gelsin", "alfa")
    assert waiting() == ["yine gelsin"]


@pytest.mark.parametrize("text", ["trade mesaj kapat", "trade mesajları kapat", "Trade mesajlari kapat!", "mesajları kapat", "mesaj kapat",
                                  "alfa mesajlarını kapat", "alfanın mesajlarını kapat", "işlem mesaj kapat", "trade mesaj dur",
                                  "trade mesaj aç", "trade mesaj ac", "alfa mesajları gelsin", "Jarvis, trade mesaj kapat"])
def test_a_word_about_messages_never_closes_a_trade(text, monkeypatch):
    """"kapat" at the end of a sentence is about closing trades for autotrade: these must never get there."""
    registry.load()
    monkeypatch.setattr(autotrade, "_cmd_close", lambda *a: pytest.fail("close"))
    monkeypatch.setattr(autotrade, "_cmd_close_words", lambda *a: pytest.fail("close words"))
    assert "Tamam, işlem olmayan" in brain.ask(text, store=False)


@pytest.mark.parametrize("text", ["trade kapat", "trade kapat HOME", "home'u kapat", "trade dur", "anneme mesaj yaz", "bu mesajı çevir",
                                  "mesaj geldi mi?", "trade durum"])
def test_and_the_trade_commands_are_what_they_were(text):
    assert not any(rx.search(text) for rx, _ in words.COMMANDS)


def test_a_broken_file_or_a_full_disk_never_stops_the_reader(seen, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(storage, "save", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
        words.heard("merhaba", "alfa")                                              # nothing is raised
    monkeypatch.setattr(words, "_keep", lambda *a: 1 / 0)
    check(Client(msg(1, "günaydın"), msg(2, "$UNI Short")), seen)
    assert len(seen.calls) == 1 and storage.load(tw.STATE, {})["-100"] == 2


def test_old_posts_after_a_long_outage_are_no_news(seen):
    check(Client(msg(1, "çok eski bir not", age=20 * 3600), msg(2, "öğlenki not", age=3 * 3600)), seen)
    assert waiting() == ["öğlenki not"]


def test_they_do_not_push_the_trades_out_of_what_he_was_told():
    rows = [[time.time() - 9000 + i, "✅ *HOME açıldı*" if i == 0 else "💬 *Alfa yazdı* %d" % i] for i in range(40)]
    storage.save(notify.SENT, rows)
    try:
        said = notify.recent_alerts()
        assert "HOME açıldı" in said and said.count("💬") == 5 and "yazdı* 39" in said
    finally:
        storage.save(notify.SENT, [])


def test_a_late_one_says_when_it_was_written():
    words.heard("sabahki not", "alfa", late=3 * 3600)
    when = datetime.datetime.fromtimestamp(time.time() - 3 * 3600, config.TZ).strftime("%H:%M")
    assert message() == "💬 *Alfa yazdı*, yeni işlem görmedim (%s)\n«sabahki not»" % when
