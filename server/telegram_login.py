#!/usr/bin/env python3
"""Log Jarvis in to Telegram and choose which groups or channels it reads. Run it by hand, as the jarvis user:

    sudo -u jarvis /home/jarvis/venv/bin/python /home/jarvis/app/telegram_login.py

Needs the api_id and api_hash from https://my.telegram.org (API development tools). Everything typed here stays on
this server, in secrets/telegram.json, readable only by the jarvis user. Whoever has that file can use the whole
Telegram account, so a spare account that is only a member of these groups is the safer choice.
Run it again to choose other groups or topics (no new code needed); with "ekle" as an argument the chosen ones stay and
others are added; "logout" ends the session and deletes the file."""
import getpass
import json
import os
import sys

from jarvis import config

PATH = config.secret_path("telegram.json")


def save(data, path=PATH):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def choose(answer, count):
    """'1, 3' -> [0, 2]; None when anything in it is not a listed number."""
    try:
        picks = sorted({int(x) - 1 for x in answer.replace(",", " ").split()})
    except ValueError:
        return None
    return picks if picks and all(0 <= p < count for p in picks) else None


def topics_of(client, entity):
    """[(id, title)] of a group with topics (tabs), else []."""
    if not getattr(entity, "forum", False):
        return []
    from telethon.tl.functions.messages import GetForumTopicsRequest
    res = client(GetForumTopicsRequest(peer=entity, offset_date=None, offset_id=0, offset_topic=0, limit=100))
    return [(t.id, t.title) for t in res.topics if getattr(t, "title", None)]


def ask_topics(client, dialog):
    topics = topics_of(client, dialog.entity)
    if not topics:
        return []
    print("\n%s içindeki sekmeler:" % dialog.name)
    for i, (_, title) in enumerate(topics, 1):
        print("%3d) %s" % (i, title))
    while True:
        answer = input("Hangi sekmeler okunsun? (örnek: 2, hepsi için boş bırak): ")
        if not answer.strip():
            return []
        picks = choose(answer, len(topics))
        if picks is not None:
            return [topics[p][0] for p in picks]


def ask_trader(dialog):
    """Whose channel it is: in a trader's own channel the posts do not say whose trade it is. None = the posts tell."""
    names = list(config.TRADERS)
    title = ("%s %s" % (dialog.name, getattr(dialog.entity, "username", "") or "")).lower()
    for name, word in config.TRADERS.items():
        if word in title:
            return name
    print("\n%s kimin kanalı?" % dialog.name)
    for i, name in enumerate(names, 1):
        print("%3d) %s" % (i, name))
    while True:
        answer = input("Numarası (karışıksa boş bırak): ")
        if not answer.strip():
            return None
        picks = choose(answer, len(names))
        if picks is not None and len(picks) == 1:
            return names[picks[0]]


def describe(chat):
    return chat["title"] + (" (%d sekme)" % len(chat["topics"]) if chat.get("topics") else "") + (
        " (%s)" % chat["trader"] if chat.get("trader") else "")


def main():
    from telethon.sync import TelegramClient
    from telethon.sessions import StringSession
    try:
        with open(PATH, encoding="utf-8") as f:
            old = json.load(f)
    except (FileNotFoundError, ValueError):
        old = {}
    api_id = old.get("api_id") or int(input("api_id: ").strip())
    api_hash = old.get("api_hash") or getpass.getpass("api_hash (yazarken görünmez): ").strip()
    client = TelegramClient(StringSession(old.get("session", "")), api_id, api_hash, device_model="Jarvis")
    if "logout" in sys.argv[1:]:
        client.connect()
        client.log_out()
        if os.path.exists(PATH):
            os.remove(PATH)
        print("Oturum kapatıldı, dosya silindi.")
        return
    client.start(phone=lambda: input("Telefon numarası, ülke koduyla (+39... ya da +90...): ").strip(),
                 code_callback=lambda: getpass.getpass("Telegram'dan gelen kod (görünmez): ").strip(),
                 password=lambda: getpass.getpass("İki adımlı doğrulama şifresi (görünmez): "))
    kept = old.get("chats", []) if "ekle" in sys.argv[1:] else []
    if kept:
        print("Zaten okunanlar (kalıyor): " + ", ".join(describe(c) for c in kept))
    chats = [d for d in client.iter_dialogs() if (d.is_group or d.is_channel) and d.id not in {c["id"] for c in kept}]
    if not chats:
        print("Bu hesap başka hiçbir grupta ya da kanalda değil. Önce gruba katıl, sonra tekrar çalıştır.")
        chats_picked = kept
    else:
        for i, d in enumerate(chats, 1):
            print("%3d) %s%s" % (i, d.name, "  [sekmeli grup]" if getattr(d.entity, "forum", False) else "" if d.is_group else "  [kanal]"))
        picks = None
        while picks is None:
            picks = choose(input("Hangileri okunsun? Numaraları yaz (örnek: 1 3): "), len(chats))
        chats_picked = kept + [dict({"id": chats[p].id, "title": chats[p].name, "topics": ask_topics(client, chats[p])},
                                    **({} if chats[p].is_group else {"trader": ask_trader(chats[p])})) for p in picks]
    save({"api_id": api_id, "api_hash": api_hash, "session": client.session.save(), "chats": chats_picked})
    client.disconnect()
    if chats_picked:
        print("Tamam. Okunacaklar: " + ", ".join(describe(c) for c in chats_picked))


if __name__ == "__main__":
    main()
