"""Reads trade posts in the Telegram groups or channels he chose and hands them to copytrade.auto().

Uses a Telegram login made with telegram_login.py (secrets/telegram.json). It only ever reads: nothing here sends,
joins, deletes or marks anything as read. Telegram announces a new message at once; besides that, every POLL seconds
the new messages of each chosen chat are fetched, so nothing is lost when an announcement is missed or the server was
down. In a group with topics only the chosen topics are read, and every post in them counts: he chooses a topic only
the admins (the traders) write in. In a group read as a whole only the admins' posts count, otherwise any member
could post a fake card. Without the login file, or without the telethon package, this skill does nothing."""
import asyncio
import json
import re
import threading
import time

from .. import config, llm, storage
from ..log import log

STATE = "telegram_watch.json"           # {chat id: last message id handled}
POSTS = "telegram_posts.json"           # {"chat id/message id": [when, who, words]} of the posts something was told about
LOOK_BACK, KEEP_POSTS = 120, 100        # seconds between two looks whether one of these was changed or deleted; how many are kept
KEY_FILE = config.secret_path("telegram.json")
POLL = 5
SETTLE = 3                              # an album arrives as several messages: wait until it is complete
FRESH = 20 * 60                         # after a longer outage an old post would get today's price: only its closes count
TRIES = 5                               # a post that cannot be read (model busy, BingX down) is tried again at least so often
KEEP_ON = 20 * 60                       # and at least this long, with growing pauses: it may be a close of real money
STUCK = 15 * 60                         # reading one round of posts never takes this long
PAGE, MOST = 200, 3000                  # messages read in one round; after an outage of a busy group there can be more than a page
MAX_IMAGE = 8 * 1024 * 1024
WORTH = re.compile(r"[$#][A-Za-z]|\b(?:short|long)\w*|\bkapat|\bkapan|\bkapad|\bkurtul|\bk[aâ]r\w*|\bekle(?:di|me)|"
                   r"\bstop|\bpoz|\b[iİıI][sş]lem|\btp\s?\d?\b|\bhedef|\bçıkt[ıi]|\blikit|\bpatla|\bzarar|\brealize|\bsatt[ıi]", re.I)
SPOKEN = ("voice", "audio", "video_note", "video")
_info = {"state": "kurulu değil", "seen": 0.0, "told": False}
_tries = {}
_lost = set()                           # chosen chats he is no longer in, and has been told so


def _login():
    try:
        with open(KEY_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("session") and d.get("chats") else None
    except (FileNotFoundError, ValueError):
        return None


def _owners(watched):
    """" (kanal: Alfa)": whose trades a channel counts as. Without a name its trades would be passed over in silence."""
    from . import copytrade
    out = []
    for chat, _, channel in watched:
        if channel:
            who = copytrade._trader("%s %s" % (chat["title"], chat.get("trader") or ""))
            out.append("kanal: %s" % who if who in copytrade.TRADERS else "⚠️ %s: kimin kanalı belli değil" % chat["title"])
    return " (%s)" % ", ".join(out) if out else ""


def status_line():
    ago = time.time() - _info["seen"] if _info["seen"] else None
    if ago is None:
        return "Telegram: " + _info["state"]
    # an age instead of a clock time: he travels, and the server's time zone need not be his
    text = "%d sn" % ago if ago < 120 else "%d dk" % (ago // 60) if ago < 7200 else "%d saat" % (ago // 3600)
    return "Telegram: %s, son kontrol %s önce" % (_info["state"], text)


def _posts(messages):
    """Messages (any order) -> posts: an album is one post. Oldest first."""
    groups = {}
    for m in sorted(messages, key=lambda x: x.id):
        groups.setdefault(m.grouped_id or -m.id, []).append(m)
    return list(groups.values())


def _topic(m):
    """The forum topic a message was written in; 1 is the "General" topic, whose messages carry no mark."""
    h = m.reply_to
    if h is None or not getattr(h, "forum_topic", False):
        return 1
    return getattr(h, "reply_to_top_id", None) or h.reply_to_msg_id


def _preview(m):
    """The link preview of a message (an X post shared as a link), or None."""
    return getattr(m, "web_preview", None)


def _words(post):
    text = "\n".join(m.message for m in post if m.message)
    for m in post:                                            # the words of a shared X post are in its preview
        w = _preview(m)
        said = " ".join(str(x) for x in (getattr(w, "title", None), getattr(w, "description", None)) if x)
        if said:
            text += "\n(Shared post: %s)" % said[:1500]
    return text


def _sender(m, chat):
    """The names of who wrote it, by which the trader is recognised. A post that is only passed on is not of the one who passes it on:
    in a trader's own channel every post counts as his trade, and is opened."""
    f = getattr(m, "forward", None)
    first = f and (getattr(f, "from_name", None), getattr(f, "post_author", None), getattr(f.sender, "username", None),
                   getattr(f.sender, "first_name", None), getattr(f.chat, "title", None))
    names = first if first and any(first) else (m.post_author, getattr(m.sender, "username", ""), getattr(m.sender, "first_name", ""),
                                                chat["title"], chat.get("trader"))
    return " ".join(str(x) for x in names if x)


def _is_image(m):
    if m.photo:                                               # telethon: also the photo of a link preview
        return True
    f = m.file
    return bool(m.document and f and (f.mime_type or "") in ("image/png", "image/jpeg", "image/webp")
                and (f.size or 0) <= MAX_IMAGE)


async def _admins(client, entity):
    from telethon.tl.types import ChannelParticipantsAdmins
    try:
        return {u.id for u in await client.get_participants(entity, filter=ChannelParticipantsAdmins())}
    except Exception as e:                                    # some groups hide the list; anonymous admins still count
        log("telegram", "no admin list:", repr(e)[:150])
        return set()


def _by_admin(m, admins):
    """admins None = a channel: every post is the owner's. Anonymous admins post as the group itself."""
    return admins is None or m.sender_id in admins or m.sender_id == m.chat_id


async def _answered(m):
    """The earlier post this one answers, or None. In a group with topics every message "answers" the first one of its topic."""
    h = m.reply_to
    if not m.is_reply or getattr(h, "forum_topic", False) and not getattr(h, "reply_to_top_id", None):
        return None
    return await m.get_reply_message()


async def _pictures(client, messages):
    got = [(m, await client.download_media(m, file=bytes)) for m in messages[:10] if _is_image(m)]
    return [llm.types.Part.from_bytes(data=data, mime_type="image/jpeg" if m.photo else m.file.mime_type) for m, data in got if data]


async def _handle(client, chat, post, notify):
    """Read one post. True when it is finished with, False to try it again later."""
    first = post[0]
    key = (chat["id"], first.id)
    if key in _tries and time.time() < _tries[key]["next"]:
        return False
    text, parent = _words(post), await _answered(first)       # "kapattım" under his own card names no coin
    older = _words([parent]) if parent else ""
    from . import copytrade
    if not any(map(_is_image, post)) and not WORTH.search(text) and not copytrade.concerns("%s %s" % (text, older)):
        said = not text.strip() and any(getattr(m, k, None) for m in post for k in SPOKEN) and copytrade.unheard(_sender(first, chat))
        if said:
            notify(said)
        return True
    age = time.time() - first.date.timestamp()
    late = {"late": int(age)} if age > FRESH else {}
    parts, shown = await _pictures(client, [m for m in post if _is_image(m)]), []
    if parent:
        shown = await _pictures(client, [parent]) if not parts else []
        text += copytrade.REPLY % (older[:500] or "(only the picture shown here)")
    sender = _sender(first, chat)
    try:
        n = await asyncio.to_thread(copytrade.auto, parts, text, sender, notify, src=str(chat["id"]),
                                    uid="%s/%s" % key, shown=shown, **late)
        log("telegram", "post %d read, %d trades" % (first.id, n))
        _tries.pop(key, None)
        if n:
            _keep_words(chat, post, sender)
        return True
    except Exception as e:
        now = time.time()
        t = _tries.setdefault(key, {"n": 0, "since": now, "next": 0.0})
        t["n"] += 1
        t["next"] = now + min(60, POLL * 2 ** (t["n"] - 1))
        log("telegram", "post %d not read (try %d):" % (first.id, t["n"]), repr(e)[:150])
        outage = isinstance(e, (llm.LLMUnavailable, OSError, RuntimeError))      # not a post the readers cannot make sense of
        if not isinstance(e, llm.LLMBadRequest) and (t["n"] < TRIES or outage and now - t["since"] < KEEP_ON):
            if t["n"] == TRIES:
                notify(copytrade.unread("⏳ *%s: yeni bir gönderiyi henüz okuyamadım* (yapay zeka ya da BingX cevap vermiyor). 20 dakika "
                                        "boyunca tekrar deniyorum; acele olabilir, istersen kendin bak." % chat["title"], text, sender))
            return False
        _tries.pop(key)
        notify(copytrade.unread("⚠️ *%s: bir gönderiyi okuyamadım*, hiçbir şey yapmadım. İşlemse ekran görüntüsünü 'trade' yazıp bana at."
                                % chat["title"], text, sender))
        return True


def _keep_words(chat, post, sender):
    with storage.lock(POSTS):
        kept = storage.load(POSTS, {})
        kept.update({"%s/%s" % (chat["id"], m.id): [m.date.timestamp(), sender, m.message or ""] for m in post})
        storage.save(POSTS, dict(sorted(kept.items(), key=lambda kv: kv[1][0])[-KEEP_POSTS:]))


async def _changed(client, chat, entity, notify):
    """Has one of the posts he acted on been changed or deleted since? Only new messages are read otherwise."""
    from . import copytrade
    kept = storage.load(POSTS, {})
    keys = [k for k in kept if k.split("/")[0] == str(chat["id"])]
    now = await client.get_messages(entity, ids=[int(k.split("/")[1]) for k in keys]) if keys else []
    if sum(m is None for m in now) > max(1, len(now) // 2):
        return                                                # so many at once are not deleted, Telegram did not answer them
    for key, m in zip(keys, now):
        when, sender, before = kept[key]
        after = None if m is None else m.message or ""
        if after == before:
            continue
        with storage.lock(POSTS):
            rest = {k: v for k, v in storage.load(POSTS, {}).items() if k != key}
            storage.save(POSTS, rest if after is None else dict(rest, **{key: [when, sender, after]}))
        said = copytrade.changed(before, after, sender)
        if said:
            notify(said)


async def _check(client, chat, entity, admins, notify):
    """Handle the new messages of one chat. True when an album is still arriving."""
    key = str(chat["id"])
    last = storage.load(STATE, {}).get(key)
    if last is None:                                          # first time: start from now, not from the history
        newest = await client.get_messages(entity, limit=1)
        _remember(key, newest[0].id if newest else 0)
        return False
    new = [m async for m in client.iter_messages(entity, min_id=last, limit=PAGE)]
    if len(new) >= PAGE:                                      # they come newest first: a full page may leave older ones out
        new = [m async for m in client.iter_messages(entity, min_id=last, limit=MOST)]
    for post in _posts(new):
        if post[0].grouped_id and time.time() - post[-1].date.timestamp() < SETTLE:
            return True                                       # maybe more pictures are coming: look again soon
        wanted = not chat.get("topics") or _topic(post[0]) in chat["topics"]
        trusted = bool(chat.get("topics")) or _by_admin(post[0], admins)     # a chosen topic is the traders' own
        if wanted and trusted and not await _handle(client, chat, post, notify):
            return False                                      # keep the order: the rest waits for this one
        _remember(key, post[-1].id)
    return False


def _remember(key, message_id):
    with storage.lock(STATE):
        st = storage.load(STATE, {})
        st[key] = max(message_id, st.get(key, 0))
        storage.save(STATE, st)


async def _session(login, notify):
    from telethon import TelegramClient, events
    from telethon.sessions import StringSession
    client = TelegramClient(StringSession(login["session"]), int(login["api_id"]), login["api_hash"],
                            device_model="Jarvis")
    await client.connect()
    try:
        if not await client.is_user_authorized():
            _info["state"] = "oturum kapanmış, yeniden giriş gerekiyor"
            if not _info["told"]:
                _info["told"] = True
                notify("⚠️ Telegram oturumu kapanmış, grubu okuyamıyorum. telegram_login.py ile yeniden giriş lazım.")
            return
        _info["told"] = False
        found = {d.id: d async for d in client.iter_dialogs()}     # also fills the client's address book
        watched = []
        for chat in login["chats"]:
            d = found.get(chat["id"])
            if d is None:
                log("telegram", "no longer a member of", chat["title"])
                if chat["id"] not in _lost:
                    _lost.add(chat["id"])
                    notify("⚠️ Telegram'da *%s* artık görünmüyor (gruptan çıkarılmış ya da kanal silinmiş olabilir). Oradaki işlemleri ve "
                           "kapanışları göremiyorum." % chat["title"])
                continue
            _lost.discard(chat["id"])
            watched.append((chat, d.entity, not d.is_group))
        if not watched:
            _info["state"] = "seçilen gruplar bulunamadı"
            return
        news = asyncio.Event()

        async def announced(event):
            news.set()
        client.add_event_handler(announced, events.NewMessage(chats=[c["id"] for c, _, _ in watched]))
        admins, admins_t, looked = {}, 0.0, time.time()
        while True:
            if time.time() - admins_t > 3600:
                for chat, entity, channel in watched:
                    admins[chat["id"]] = None if channel else await _admins(client, entity)
                admins_t = time.time()
            news.clear()
            # a dead connection can wait forever: then a fresh one is made (orders are safe, a post read twice opens once)
            arriving = [await asyncio.wait_for(_check(client, chat, entity, admins[chat["id"]], notify), STUCK)
                        for chat, entity, _ in watched]
            blind = [c["title"] for c, _, _ in watched if admins[c["id"]] == set() and not c.get("topics")]
            _info.update(state="%d kaynak okunuyor%s" % (len(watched), _owners(watched)) + (
                " (yönetici listesi alınamadı: %s)" % ", ".join(blind) if blind else ""), seen=time.time())
            if time.time() - looked > LOOK_BACK:
                looked = time.time()
                for chat, entity, _ in watched:
                    try:
                        await asyncio.wait_for(_changed(client, chat, entity, notify), 60)
                    except Exception as e:                    # the new posts matter more
                        log("telegram", "older posts not looked at:", repr(e)[:150])
            try:
                await asyncio.wait_for(news.wait(), 1 if any(arriving) else POLL)
            except asyncio.TimeoutError:
                pass
    finally:
        await client.disconnect()


def _loop(ctx):
    if _login():
        _info["state"] = "yeni başladım, bağlanıyorum (yarım dakika)"      # 28 Dec: it said "not installed" right after an update
    time.sleep(20)
    while True:
        login = _login()
        wait = 300
        if not login:
            _info["state"] = "kurulu değil"
        if login:
            try:
                asyncio.run(_session(login, getattr(ctx, "sure", ctx.notify)))
            except ImportError:
                _info["state"] = "telethon paketi yüklü değil"
            except Exception as e:                            # network, flood limit ...: a fresh connection later
                _info["state"] = "bağlantı sorunu, tekrar deniyorum"
                log("telegram", "stopped:", repr(e)[:200])
                wait = max(60, int(getattr(e, "seconds", 0) or 0) + 5)
        time.sleep(wait)


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="telegram").start()
