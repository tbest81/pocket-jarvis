"""Reading the Telegram group: which posts count, albums, order, restarts and failures. A fake client, no network."""
import asyncio
import datetime
import json
import os
import stat
import sys
import time
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import telegram_login  # noqa: E402
from jarvis import llm, storage  # noqa: E402
from jarvis.skills import copytrade, telegram_watch as tw  # noqa: E402

CHAT = {"id": -100, "title": "Trade Group"}
ADMIN, MEMBER = 7, 8


def msg(i, text="", photo=False, sender=ADMIN, group=None, age=60, reply=None, topic=None):
    m = pytypes.SimpleNamespace(
        id=i, message=text, photo=photo or None, document=None, file=None, grouped_id=group, sender_id=sender,
        chat_id=-100, post_author=None, sender=pytypes.SimpleNamespace(username="trader_Beta", first_name="F"),
        is_reply=reply is not None, reply_to=topic and pytypes.SimpleNamespace(
            forum_topic=True, reply_to_top_id=topic if reply else None, reply_to_msg_id=99 if reply else topic),
        date=datetime.datetime.fromtimestamp(time.time() - age, datetime.timezone.utc))

    async def parent():
        return reply
    m.get_reply_message = parent
    return m


class Client:
    def __init__(self, *messages):
        self.messages = list(messages)

    async def get_messages(self, entity, limit=None, ids=None):
        if ids is not None:
            return [next((m for m in self.messages if m.id == i), None) for i in ids]
        return sorted(self.messages, key=lambda m: -m.id)[:limit]

    async def iter_messages(self, entity, min_id, limit):
        for m in sorted((m for m in self.messages if m.id > min_id), key=lambda m: -m.id)[:limit]:
            yield m

    async def download_media(self, m, file):
        return b"jpg"


@pytest.fixture
def seen(monkeypatch):
    storage.save(tw.STATE, {"-100": 0})
    storage.save(tw.POSTS, {})
    tw._tries.clear()
    calls, lates, chats, uids, shown_ = [], [], [], [], []

    def auto(parts, text, sender, notify, late=False, src="", uid="", shown=()):
        if seen_error[0]:
            raise seen_error[0]
        calls.append((len(parts), text, sender))
        shown_.append(len(shown))
        lates.append(late)
        chats.append(src)
        uids.append(uid)
        return 1
    seen_error = [None]
    monkeypatch.setattr(copytrade, "auto", auto)
    return pytypes.SimpleNamespace(calls=calls, late=lates, chats=chats, uids=uids, shown=shown_, error=seen_error, said=[])


def check(client, seen, admins=frozenset({ADMIN}), chat=CHAT):
    return asyncio.run(tw._check(client, chat, None, admins, seen.said.append))


def last():
    return storage.load(tw.STATE, {})["-100"]


def test_only_admin_posts_that_can_be_trades_are_read(seen):
    check(Client(msg(1, "günaydın"), msg(2, "$UNI Short"), msg(3, "$UNI Short", sender=MEMBER),
                 msg(4, "", photo=True, sender=MEMBER), msg(5, "", photo=True), msg(6, "ZEC kapattım", sender=-100)), seen)
    assert [(n, t) for n, t, _ in seen.calls] == [(0, "$UNI Short"), (1, ""), (0, "ZEC kapattım")]
    assert "trader_Beta" in seen.calls[0][2] and last() == 6


def test_every_post_of_a_channel_counts(seen):
    check(Client(msg(1, "$ZEC short.", sender=-55)), seen, admins=None)
    assert len(seen.calls) == 1


def test_an_album_is_one_post_and_is_waited_for(seen):
    album = [msg(1, "8 yeni short, stop %20", True, group=9, age=2), msg(2, "", True, group=9, age=1)]
    c = Client(*album)
    assert check(c, seen) is True
    assert not seen.calls and last() == 0
    c.messages = [msg(1, "8 yeni short, stop %20", True, group=9), msg(2, "", True, group=9),
                  msg(3, "", True, group=9)]
    check(c, seen)
    assert seen.calls[0][:2] == (3, "8 yeni short, stop %20") and last() == 3
    check(c, seen)
    assert len(seen.calls) == 1


def test_a_single_post_is_read_at_once(seen):
    check(Client(msg(1, "$UNI Short", age=0)), seen)
    assert len(seen.calls) == 1


def test_every_post_goes_on_with_its_own_number(seen):
    check(Client(msg(1, "$UNI Short"), msg(2, "$UNI Short"), msg(3, "", True, group=9), msg(4, "", True, group=9)), seen)
    assert seen.uids == ["-100/1", "-100/2", "-100/3"]


def test_no_post_is_lost_when_a_busy_group_wrote_much_during_an_outage(seen):
    """Telegram gives the newest first: the posts beyond one page were passed over in silence, a close of real money among them."""
    chat = dict(CHAT, topics=[40])
    talk = [msg(i, "günaydın", topic=50) for i in range(3, 700)]
    posts = msg(1, "$UNI Short", topic=40), msg(2, "ZEC kapattım", topic=40), msg(700, "$ARC Short", topic=40)
    check(Client(*posts, *talk), seen, chat=chat)
    assert [t for _, t, _ in seen.calls] == ["$UNI Short", "ZEC kapattım", "$ARC Short"] and last() == 700


def test_only_the_chosen_topic_is_read(seen):
    trades, chat = 40, dict(CHAT, topics=[40])
    check(Client(msg(1, "$UNI Short", topic=trades), msg(2, "$ZEC Short", topic=50), msg(3, "$BTC Short"),
                 msg(4, "kapattım", topic=trades, reply=msg(1, "$UNI Short"))), seen, chat=chat)
    assert [t.split("\n")[0] for _, t, _ in seen.calls] == ["$UNI Short", "kapattım"] and last() == 4
    seen.calls.clear()
    check(Client(msg(5, "$BTC Short"), msg(6, "$ETH Short", topic=50)), seen, chat=dict(CHAT, topics=[1]))
    assert [t for _, t, _ in seen.calls] == ["$BTC Short"]


def test_topics_are_offered_only_for_a_group_that_has_them(monkeypatch):
    pytest.importorskip("telethon")
    asked = []

    def client(request):
        asked.append(request)
        return pytypes.SimpleNamespace(topics=[pytypes.SimpleNamespace(id=1, title="General"),
                                               pytypes.SimpleNamespace(id=7), pytypes.SimpleNamespace(id=40, title="İşlem")])
    from telethon.tl.types import InputPeerSelf
    plain = pytypes.SimpleNamespace(name="A", entity=pytypes.SimpleNamespace(forum=False))
    assert telegram_login.ask_topics(client, plain) == [] and not asked
    monkeypatch.setattr(telegram_login, "topics_of", lambda c, e: [(1, "General"), (40, "İşlem")])
    answers = iter(["9", "2", ""])
    monkeypatch.setattr("builtins.input", lambda q: next(answers))
    assert telegram_login.ask_topics(client, plain) == [40] and telegram_login.ask_topics(client, plain) == []
    monkeypatch.undo()
    peer = InputPeerSelf()
    monkeypatch.setattr(InputPeerSelf, "forum", True, raising=False)
    assert telegram_login.topics_of(client, peer) == [(1, "General"), (40, "İşlem")] and asked[0].limit == 100


def test_a_reply_brings_the_post_it_answers(seen):
    check(Client(msg(5, "kapattım", reply=msg(1, "$UNI Short"))), seen)
    assert seen.calls[0][1] == "kapattım" + copytrade.REPLY % "$UNI Short" and seen.shown == [0]
    assert copytrade._own(seen.calls[0][1]) == "kapattım"


def test_an_answer_under_a_card_without_words_brings_the_card(seen):
    """In a trader's own channel "kapattım" stands under the picture of the trade; without it, his newest trade would be closed."""
    check(Client(msg(5, "kapattım", reply=msg(1, "", photo=True)), msg(6, "UNI kapattım", photo=True, reply=msg(1, "", photo=True))), seen)
    assert [c[0] for c in seen.calls] == [0, 1] and seen.shown == [1, 0]                    # one with its own picture needs no other
    assert "only the picture" in seen.calls[0][1]


def test_few_words_under_the_post_of_an_open_copy_are_read(seen, monkeypatch):
    monkeypatch.setattr(copytrade.autotrade, "held", lambda: {"UNI-USDT|short"})
    check(Client(msg(5, "bitti bu iş", reply=msg(1, "$UNI Short")), msg(6, "bitti bu iş", reply=msg(2, "$ARC Short")),
                 msg(7, "bitti bu iş")), seen)
    assert len(seen.calls) == 1 and "UNI" in seen.calls[0][1]


def test_an_ordinary_post_in_a_topic_answers_nothing(seen):
    """Telegram marks every message in a topic as an answer to the first one of it."""
    m = msg(5, "$UNI Short", topic=40)
    m.is_reply, asked = True, []

    async def parent():
        asked.append(1)
    m.get_reply_message = parent
    check(Client(m), seen, chat=dict(CHAT, topics=[40]))
    assert seen.calls[0][1] == "$UNI Short" and not asked


def test_first_run_starts_from_now_and_old_posts_are_skipped(seen):
    storage.save(tw.STATE, {})
    c = Client(msg(1, "$UNI Short"), msg(2, "$ZEC Short"))
    check(c, seen)
    assert not seen.calls and last() == 2
    c.messages += [msg(3, "$BTC Short", age=3 * 3600), msg(4, "$ETH Short")]
    check(c, seen)
    assert [t for _, t, _ in seen.calls] == ["$BTC Short", "$ETH Short"] and last() == 4
    assert 3 * 3600 <= seen.late[0] < 3 * 3600 + 60 and seen.late[1] is False


def test_a_failed_post_is_tried_again_in_order_then_reported(seen, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(tw, "time", pytypes.SimpleNamespace(time=lambda: clock[0]))
    c = Client(msg(1, "$UNI Short"), msg(2, "$ZEC Short"))
    seen.error[0] = RuntimeError("BingX down")
    check(c, seen)
    assert last() == 0 and not seen.said
    seen.error[0] = None
    check(c, seen)
    assert not seen.calls                                                # a short pause first
    clock[0] += tw.POLL
    check(c, seen)
    assert [t for _, t, _ in seen.calls] == ["$UNI Short", "$ZEC Short"]
    c.messages.append(msg(3, "$BTC Short"))
    seen.error[0] = llm.LLMUnavailable("busy")
    start = clock[0]
    while last() < 3 and clock[0] < start + 7200:
        check(c, seen)
        clock[0] += tw.POLL
    # 28 Dec: five quick tries were over in half a minute, and a close of real money could be lost in a short outage
    assert tw.KEEP_ON <= clock[0] - start <= tw.KEEP_ON + 90
    assert len(seen.said) == 2 and "tekrar deniyorum" in seen.said[0] and "okuyamadım" in seen.said[1]
    c.messages.append(msg(4, "$SOL Short"))
    seen.error[0] = ValueError("not JSON")                               # the post itself is the problem: it must not block the rest
    start = clock[0]
    while last() < 4 and clock[0] < start + 7200:
        check(c, seen)
        clock[0] += tw.POLL
    assert clock[0] - start < 120


def _open_copy(coin="UNI", who="Beta"):
    storage.save(copytrade.autotrade.STATE, {"mode": "live", "held": {coin + "-USDT|short": {"entries": 1, "notional": 9, "trader": who}}})


def test_a_post_that_cannot_be_read_is_told_with_its_words_and_the_way_out(seen, monkeypatch):
    """It may be a close of real money, and he may be on his way with only the phone."""
    clock = [time.time()]
    monkeypatch.setattr(tw, "time", pytypes.SimpleNamespace(time=lambda: clock[0]))
    _open_copy()
    seen.error[0] = llm.LLMUnavailable("quota")
    c = Client(msg(1, "UNI kapattım", reply=msg(9, "$UNI short")))
    while last() < 1:
        check(c, seen)
        clock[0] += 60
    for said in seen.said:
        assert "«UNI kapattım»" in said and "Ondan açık olanların: UNI SHORT" in said and "*trade kapat UNI*" in said
    assert len(seen.said) == 2 and "henüz okuyamadım" in seen.said[0]
    storage.save(copytrade.autotrade.STATE, None)


def test_a_spoken_message_is_told_when_a_copy_of_his_is_open(seen):
    def spoken(i):
        m = msg(i)
        m.voice = object()
        return m
    check(Client(spoken(1)), seen)
    assert not seen.said and last() == 1                                 # nothing at stake: no noise
    _open_copy()
    check(Client(spoken(1), spoken(2)), seen)
    assert len(seen.said) == 1 and "dinleyemiyorum" in seen.said[0] and "trade kapat UNI" in seen.said[0] and not seen.calls
    storage.save(copytrade.autotrade.STATE, None)


def look_again(client, seen):
    seen.said.clear()
    asyncio.run(tw._changed(client, CHAT, None, seen.said.append))
    return seen.said


def test_a_post_changed_or_deleted_after_it_was_read_is_told_once(seen):
    """A wrong side put right, or "kapattım" written into the old post, was never noticed: only new messages are read."""
    _open_copy()
    c = Client(msg(1, "$UNI Short"), msg(2, "$ZEC Short https://x.com/a/1"), msg(3, "", photo=True), msg(4, "👍"))
    check(c, seen)
    assert sorted(storage.load(tw.POSTS, {})) == ["-100/1", "-100/2", "-100/3"] and not look_again(c, seen)
    c.messages[0].message = "$UNI Long"
    c.messages[1].message = "$ZEC  Short"                                # only the link is gone
    c.messages[2].message = "kapattım"                                   # words put under a picture
    said = look_again(c, seen)
    assert len(said) == 2 and "Önce: «$UNI Short»\nŞimdi: «$UNI Long»" in said[0] and "trade kapat UNI" in said[0]
    assert "Şimdi: «kapattım»" in said[1]
    assert not look_again(c, seen)                                       # once
    del c.messages[1]
    said = look_again(c, seen)
    assert len(said) == 1 and "sildi" in said[0] and "«$ZEC Short»" in said[0] and "Beta" in said[0]
    assert not look_again(c, seen) and len(seen.calls) == 3              # and nothing was done by itself
    del c.messages[:]
    assert not look_again(c, seen)                                       # everything gone at once: Telegram did not answer
    storage.save(copytrade.autotrade.STATE, None)


def test_only_the_newest_posts_are_kept_for_looking_again(seen, monkeypatch):
    monkeypatch.setattr(tw, "KEEP_POSTS", 3)
    check(Client(*[msg(i, "$UNI Short", age=100 - i) for i in range(1, 6)]), seen)
    assert sorted(storage.load(tw.POSTS, {})) == ["-100/3", "-100/4", "-100/5"]


def test_without_a_login_it_does_nothing():
    assert tw._login() is None and tw.status_line() == "Telegram: kurulu değil"


def test_right_after_a_restart_it_is_not_called_missing(monkeypatch):
    """28 Dec: `trade durum` half a minute after an update said "Telegram: kurulu değil" though it was only starting."""
    class Stop(Exception):
        pass

    def loop(login, naps):
        monkeypatch.setattr(tw, "_info", {"state": "kurulu değil", "seen": 0.0, "told": False})
        monkeypatch.setattr(tw, "_login", lambda: login)
        naps, seen = iter(range(naps)), []

        def sleep(s):
            seen.append(tw.status_line())
            if next(naps, None) is None:
                raise Stop
        monkeypatch.setattr(tw.time, "sleep", sleep)
        with pytest.raises(Stop):
            tw._loop(None)
        return seen
    assert "bağlanıyorum" in loop({"session": "x", "chats": [1]}, 0)[0]
    assert loop(None, 1) == ["Telegram: kurulu değil"] * 2


def test_the_status_says_how_long_ago_it_looked(monkeypatch):
    monkeypatch.setattr(tw, "_info", {"state": "1 kaynak okunuyor", "seen": time.time() - 3, "told": False})
    assert tw.status_line() == "Telegram: 1 kaynak okunuyor, son kontrol 3 sn önce"
    tw._info["seen"] = time.time() - 600
    assert tw.status_line().endswith("10 dk önce")


def test_login_file_is_private_and_group_choice(tmp_path):
    path = str(tmp_path / "telegram.json")
    telegram_login.save({"session": "s"}, path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and json.load(open(path)) == {"session": "s"}
    assert telegram_login.choose("1, 3", 3) == [0, 2]
    assert telegram_login.choose("4", 3) is None and telegram_login.choose("alfa", 3) is None
    assert telegram_login.choose("", 3) is None


def test_the_real_library_accepts_our_settings():
    pytest.importorskip("telethon")
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    async def make():
        return TelegramClient(StringSession(""), 1, "hash", device_model="Jarvis")
    assert asyncio.run(make()) is not None


def test_a_chosen_topic_is_read_whoever_posts_and_without_an_admin_list(seen):
    """He picks the topic only the traders write in: no admin check there, so a hidden admin list cannot blind it."""
    chat = dict(CHAT, topics=[40])
    check(Client(msg(1, "$UNI Short", topic=40, sender=MEMBER), msg(2, "$ZEC Short", topic=50, sender=MEMBER)),
          seen, admins=frozenset(), chat=chat)
    assert [t for _, t, _ in seen.calls] == ["$UNI Short"]


def test_a_shared_x_post_brings_its_words(seen):
    m = msg(1, "https://x.com/example/status/1")
    m.web_preview = pytypes.SimpleNamespace(title="Trade Group", description="INJ short 20x giriş 4.1", photo=None)
    check(Client(m), seen)
    (n, text, _), = seen.calls
    assert "(Shared post: Trade Group INJ short 20x giriş 4.1)" in text


def test_a_one_letter_coin_in_the_text_is_worth_reading():
    assert tw.WORTH.search("$H tp geldi") and tw.WORTH.search("$INJ tp geldi")
    assert not tw.WORTH.search("bugün 100$ yemek yedim") and not tw.WORTH.search("günaydın")


def test_a_traders_own_channel_says_whose_trade_it_is_and_which_chat(seen):
    chat = dict(CHAT, title="Gunluk", trader="Alfa")
    check(Client(msg(1, "$ZEC short.", sender=-55)), seen, admins=None, chat=chat)
    assert "Alfa" in seen.calls[0][2] and copytrade._who("?", "", seen.calls[0][2]) == "Alfa"
    assert seen.chats == [str(CHAT["id"])]


def _dialog(id, name, group=False, username=None, forum=False):
    return pytypes.SimpleNamespace(id=id, name=name, is_group=group, is_channel=True,
                                   entity=pytypes.SimpleNamespace(username=username, forum=forum))


def _login(monkeypatch, tmp_path, answers, args, dialogs):
    """Runs telegram_login.main() with a made-up Telegram; returns what it saved and what it asked."""
    path, asked = str(tmp_path / "telegram.json"), []

    class C:
        def __init__(self, *a, **k):
            self.session = pytypes.SimpleNamespace(save=lambda: "s2")

        start = connect = disconnect = lambda self, **k: None

        def iter_dialogs(self):
            return dialogs

    for name, attrs in (("telethon.sync", {"TelegramClient": C}), ("telethon.sessions", {"StringSession": lambda s: s})):
        monkeypatch.setitem(sys.modules, name, pytypes.SimpleNamespace(**attrs))
    telegram_login.save({"api_id": 1, "api_hash": "h", "session": "s", "chats": [{"id": -1, "title": "Grup", "topics": [4, 9]}]}, path)
    monkeypatch.setattr(telegram_login, "PATH", path)
    monkeypatch.setattr(telegram_login, "save", lambda d, p=path, f=telegram_login.save: f(d, p))
    monkeypatch.setattr(sys, "argv", ["telegram_login.py"] + args)
    monkeypatch.setattr("builtins.input", lambda q="": (asked.append(q), answers.pop(0))[1])
    telegram_login.main()
    with open(path, encoding="utf-8") as f:
        return json.load(f)["chats"], asked


def test_a_channel_is_added_without_losing_the_chosen_topics(monkeypatch, tmp_path, capsys):
    dialogs = [_dialog(-1, "Grup", group=True, forum=True), _dialog(-2, "Haber"), _dialog(-3, "Gunluk", username="alfa2020")]
    chats, asked = _login(monkeypatch, tmp_path, ["2"], ["ekle"], dialogs)
    assert chats == [{"id": -1, "title": "Grup", "topics": [4, 9]}, {"id": -3, "title": "Gunluk", "topics": [], "trader": "Alfa"}]
    out = capsys.readouterr().out
    assert "kalıyor): Grup (2 sekme)" in out and "1) Haber" in out and "Okunacaklar: Grup (2 sekme), Gunluk (Alfa)" in out


def test_whose_channel_it_is_is_asked_when_its_name_does_not_say(monkeypatch, tmp_path):
    dialogs = [_dialog(-1, "Grup", group=True), _dialog(-2, "Gunluk"), _dialog(-3, "Karma"), _dialog(-4, "Sohbet", group=True)]
    chats, asked = _login(monkeypatch, tmp_path, ["1 2 3", "7", "2", ""], ["ekle"], dialogs)
    assert [c.get("trader") for c in chats] == [None, "Beta", None, None] and len(asked) == 4      # a group is never asked about
    chats, _ = _login(monkeypatch, tmp_path, ["2", "1"], [], dialogs)
    assert [c["id"] for c in chats] == [-2]                                                         # without "ekle": chosen anew


def test_reading_a_group_and_a_channel_says_whose_channel_it_is(monkeypatch):
    """29 Dec: "and the channel we added?" Without a name its trades would be passed over, so the status says whose it is."""
    class Client:
        def __init__(self, *a, **k):
            pass

        async def connect(self):
            pass

        disconnect = connect

        async def is_user_authorized(self):
            return True

        async def iter_dialogs(self):
            for n in member:
                yield pytypes.SimpleNamespace(id=n, entity=n, is_group=n == 1)

        def add_event_handler(self, *a):
            pass
    member, said = [1, 2], []
    telethon = pytypes.ModuleType("telethon")
    telethon.TelegramClient, telethon.events = Client, pytypes.SimpleNamespace(NewMessage=lambda **k: None)
    telethon.sessions = pytypes.ModuleType("telethon.sessions")
    telethon.sessions.StringSession = lambda s: s
    monkeypatch.setitem(sys.modules, "telethon", telethon)
    monkeypatch.setitem(sys.modules, "telethon.sessions", telethon.sessions)
    monkeypatch.setattr(tw, "_info", {"state": "", "seen": 0.0, "told": False})
    looked = []

    class Stop(Exception):
        pass

    async def check(client, chat, entity, admins, notify):
        if len(looked) == 2:
            raise Stop
        looked.append((chat["title"], admins))

    async def admins(client, entity):
        return {7}

    async def changed(client, chat, entity, notify):
        again.append(chat["title"])
        raise RuntimeError("no answer")                       # looking at old posts must not stop the reading of new ones
    again = []
    monkeypatch.setattr(tw, "_check", check)
    monkeypatch.setattr(tw, "_admins", admins)
    monkeypatch.setattr(tw, "_changed", changed)
    monkeypatch.setattr(tw, "POLL", 0.01)
    monkeypatch.setattr(tw, "LOOK_BACK", -1)
    login = {"session": "x", "api_id": 1, "api_hash": "h",
             "chats": [{"id": 1, "title": "Group"}, {"id": 2, "title": "News", "trader": "Alfa"}]}
    with pytest.raises(Stop):
        asyncio.run(tw._session(login, None))
    assert looked == [("Group", {7}), ("News", None)] and again == ["Group", "News"]
    assert tw.status_line().startswith("Telegram: 2 kaynak okunuyor (kanal: Alfa), son kontrol")

    def session():
        looked[:] = [(0, 0)]                                  # one round, then Stop
        said.clear()
        with pytest.raises(Stop):
            asyncio.run(tw._session(login, said.append))
        return [title for title, _ in looked[1:]], list(said)
    member[:] = [1]                                           # thrown out of the channel: its trades would be missing without a word
    seen, told = session()
    assert seen == ["Group"] and len(told) == 1 and "*News* artık görünmüyor" in told[0]
    assert session() == (["Group"], [])                       # once
    member[:] = [1, 2]
    assert session() == (["Group"], [])
    member[:] = [1]
    assert len(session()[1]) == 1                             # and again when it happens again

    asked, clock = [], [time.time()]

    async def silent(client, entity):
        asked.append(1)
        return set()

    async def later(client, chat, entity, admins, notify):
        clock[0] += 200
        await check(client, chat, entity, admins, notify)
    monkeypatch.setattr(tw, "_admins", silent)                # who the admins are cannot be read just now: the last list holds
    monkeypatch.setattr(tw, "_check", later)
    monkeypatch.setattr(tw.time, "time", lambda: clock[0])
    member[:] = [1, 2]
    for known in ({7}, set()):
        looked.clear()
        asked.clear()
        with pytest.raises(Stop):
            asyncio.run(tw._session(login, said.append))
        assert looked == [("Group", known), ("News", None)]
        assert len(asked) == (1 if known else 2)              # and without any list it is asked again in five minutes, not in an hour
        tw._admins_of.clear()


def _passed_on(m, **first):
    m.forward = pytypes.SimpleNamespace(**dict(dict(from_name=None, post_author=None, sender=None, chat=None), **first))
    return m


def test_a_post_that_is_only_passed_on_belongs_to_who_wrote_it(seen):
    """In a trader's own channel every post counts as his, so passing on someone else's trade would have opened it."""
    his = dict(CHAT, title="Alfa", trader="alfa")

    def user(name):
        return pytypes.SimpleNamespace(username=None, first_name=name)
    posts = [_passed_on(msg(1, "$UNI Short"), from_name="Somebody"), _passed_on(msg(2, "$UNI Short"), sender=user("trader_Beta")),
             _passed_on(msg(3, "$UNI Short"), sender=user("alfa the trader")),
             _passed_on(msg(4, "$UNI Short"), chat=pytypes.SimpleNamespace(title="Signals 100x")),
             _passed_on(msg(5, "$UNI Short")), msg(6, "$UNI Short")]          # 5: Telegram does not say whose it is
    check(Client(*posts), seen, admins=None, chat=his)
    assert [copytrade._who(None, t, s) for _, t, s in seen.calls] == ["?", "Beta", "Alfa", "?", "Alfa", "Alfa"]


# ---------------------------------------------------------------- 30 Dec: a post may never hold up the reader for good
def _telegram(monkeypatch, *messages):
    """The library itself; only what Telegram's server would answer is made up."""
    t = pytest.importorskip("telethon").types
    from telethon import TelegramClient, functions as f
    from telethon.sessions import StringSession
    peer, date = t.PeerChannel(777), datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=30)
    there = {i: t.Message(id=i, peer_id=peer, date=date, message=text, from_id=t.PeerUser(ADMIN), reply_to=reply)
             for i, text, reply in messages}

    async def ask(self, request, *a, **k):
        if isinstance(request, f.messages.GetHistoryRequest):
            found = [m for i, m in sorted(there.items(), reverse=True) if i > request.min_id and not 0 < request.offset_id <= i]
        else:                                                                  # GetMessagesRequest, by number or "what this one answers"
            ids = [getattr(there[i.id].reply_to, "reply_to_msg_id", 0) if isinstance(i, t.InputMessageReplyTo) else getattr(i, "id", i)
                   for i in request.id]
            found = [there.get(i) or t.MessageEmpty(id=i or 0, peer_id=peer) for i in ids]
        found = found[:getattr(request, "limit", None)]
        return t.messages.ChannelMessages(pts=1, count=len(found), messages=found, topics=[], chats=[], users=[])
    monkeypatch.setattr(TelegramClient, "__call__", ask)
    return TelegramClient(StringSession(), 1, "x" * 32), t.InputPeerChannel(777, 1), t


@pytest.mark.parametrize("kind, older", [
    ("a post here", "$BTC long 64k"), ("a deleted post", ""), ("a private message, quoted", "eth short 3k"),
    ("another channel, quoted", "eth short 3k"), ("another channel", ""), ("a story", "")])
def test_an_answer_to_anything_is_read_and_never_stops_the_reader(seen, monkeypatch, kind, older):
    t = pytest.importorskip("telethon").types
    head, date = t.MessageReplyHeader, datetime.datetime.now(datetime.timezone.utc)
    quote = {"quote": True, "quote_text": "eth short 3k"}
    client, entity, t = _telegram(monkeypatch, (5, "$BTC long 64k", None), (11, "kapattım", {
        "a post here": head(reply_to_msg_id=5), "a deleted post": head(reply_to_msg_id=6), "a story": t.MessageReplyStoryHeader(
            peer=t.PeerChannel(777), story_id=3), "another channel": head(reply_to_msg_id=5, reply_to_peer_id=t.PeerChannel(9)),
        "another channel, quoted": head(reply_to_msg_id=5, reply_to_peer_id=t.PeerChannel(9), **quote),
        "a private message, quoted": head(reply_from=t.MessageFwdHeader(date=date), **quote)}[kind]), (12, "$SOL short açtım", None))
    storage.save(tw.STATE, {"-100": 10})
    asyncio.run(tw._check(client, CHAT, entity, None, seen.said.append))
    assert last() == 12 and [text for _, text, _ in seen.calls] == [
        "kapattım" + (copytrade.REPLY % older if older else ""), "$SOL short açtım"]


def test_a_post_telegram_does_not_hand_over_waits_and_is_then_passed(seen, monkeypatch):
    """Until 30 Dec a picture that could not be fetched ended the connection again and again: nothing behind it was ever read."""
    clock = [time.time()]
    monkeypatch.setattr(tw, "time", pytypes.SimpleNamespace(time=lambda: clock[0], sleep=time.sleep))
    c = Client(msg(3, "$UNI Short", photo=True), msg(4, "$ZEC Short"))
    good = c.download_media

    async def broken(m, file):
        raise ValueError("a picture nobody can read")
    c.download_media = broken
    check(c, seen)
    assert not seen.calls and last() == 0 and not seen.said                     # it is tried again first: it may be a close
    clock[0] += 60
    c.download_media = good
    check(c, seen)
    assert [text for _, text, _ in seen.calls] == ["$UNI Short", "$ZEC Short"] and last() == 4
    c.messages, c.download_media = [msg(5, "$INJ Short", photo=True), msg(6, "$ETH Short")], broken
    start, done = clock[0], len(seen.calls)
    while last() == 4 and clock[0] - start < 3 * 3600:
        clock[0] += 15
        check(c, seen)
    assert last() == 6 and seen.calls[done:] == [(0, "$ETH Short", seen.calls[-1][2])] and tw.KEEP_ON <= clock[0] - start < tw.KEEP_ON + 120
    assert len(seen.said) == 2 and "$INJ Short" in seen.said[-1] and "okuyamadım" in seen.said[-1]


def test_a_request_the_library_gives_up_does_not_end_the_reader(monkeypatch):
    """Telethon cancels what still waits when it cannot connect any more: for asyncio that is no Exception."""
    sessions, out = [], []

    async def session(login, notify):
        sessions.append(1)
        waiting = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(waiting.cancel)
        await waiting

    def sleep(s):
        out.append(s)
        if len(out) > 3:
            raise SystemExit
    monkeypatch.setattr(tw, "_session", session)
    monkeypatch.setattr(tw, "_login", lambda: {"session": "x", "chats": [CHAT]})
    monkeypatch.setattr(tw, "time", pytypes.SimpleNamespace(time=time.time, sleep=sleep))
    with pytest.raises(SystemExit):
        tw._loop(pytypes.SimpleNamespace(notify=None))
    assert len(sessions) == 3 and out[1:] == [60] * 3 and "tekrar deniyorum" in tw._info["state"]


def test_every_word_of_a_trader_is_read_while_a_copy_of_his_is_open(seen, monkeypatch):
    """"Zec bitti" or "evet" (to "did you close it?") holds no trading word: until 30 Dec such a post was never read, and he not told."""
    _open_copy()
    c = Client(msg(1, "bitti, sağlıcakla"), msg(2, "evet", reply=msg(0, "hocam kapattın mı", sender=MEMBER)), msg(3, "👍"))
    check(c, seen)
    assert [text.split("\n")[0] for _, text, _ in seen.calls] == ["bitti, sağlıcakla", "evet"]
    storage.save(copytrade.autotrade.STATE, None)
    check(Client(msg(4, "bitti, sağlıcakla")), seen)
    assert len(seen.calls) == 2 and last() == 4


def test_a_post_from_long_ago_that_is_passed_on_is_no_new_trade(seen):
    def status(hours):
        return "https://x.com/alfa_x/status/%d" % ((int((time.time() - hours * 3600) * 1000) - 1288834974657) << 22)
    old, soon = msg(1, "$UNI Short"), msg(2, "$ZEC Short")
    for m, days in ((old, 11), (soon, .1)):
        m.forward = pytypes.SimpleNamespace(from_name="Alfa", post_author=None, sender=None, chat=None,
                                            date=datetime.datetime.fromtimestamp(time.time() - days * 86400, datetime.timezone.utc))
    said = []
    seen_auto = copytrade.auto

    def auto(*a, reshared=False, **k):
        said.append(reshared)
        return seen_auto(*a, **k)
    copytrade.auto = auto
    check(Client(old, soon, msg(3, "$INJ Short " + status(700)), msg(4, "$ETH Short " + status(4)), msg(5, "$BTC Short %s %s" % (
        status(900), status(.1)))), seen)
    assert said == [True, False, True, False, False] and [late // 3600 for late in seen.late] == [264, 0, 700, 0, 0]


def test_of_a_link_with_a_film_only_the_picture_is_fetched(seen):
    asked, m = [], msg(1, "$UNI Short", photo=True)
    m.photo, m.document = "the picture", "a film of 45 MB"
    c = Client(m)

    async def fetch(what, file):
        asked.append(what)
        return b"jpg"
    c.download_media = fetch
    check(c, seen)
    assert asked == ["the picture"] and seen.calls[0][0] == 1


def test_telegram_that_never_answers_is_not_waited_for(monkeypatch):
    """A question that is lost with its connection is never answered: a round waited for it a quarter of an hour, a start for ever."""
    monkeypatch.setattr(tw, "ANSWER", .05)

    async def never(*a, **k):
        await asyncio.sleep(3600)

    async def none(*a, **k):
        await asyncio.sleep(3600)
        yield
    storage.save(tw.STATE, {"-100": 1})
    silent = pytypes.SimpleNamespace(iter_messages=none, get_messages=never, download_media=never, get_participants=never)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(asyncio.wait_for(tw._check(silent, CHAT, None, None, print), 5))
    pytest.importorskip("telethon")
    assert asyncio.run(asyncio.wait_for(tw._admins(silent, None), 5)) == set()
    client = pytypes.SimpleNamespace(connect=never, is_user_authorized=never, disconnect=never)
    monkeypatch.setattr("telethon.TelegramClient", lambda *a, **k: client)
    monkeypatch.setattr("telethon.sessions.StringSession", lambda s: s)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(asyncio.wait_for(tw._session({"session": "x", "api_id": 1, "api_hash": "x", "chats": [CHAT]}, print), 5))

