"""What the traders write besides their trades, passed on to him as information (he asked for it on 30 Dec 2026).

copytrade.auto() and telegram_watch hand over every post of a trader in which no trade was read. Nothing here decides anything or can
place an order, and nothing here holds up the reader of the trades: the words are put in a file and a thread of its own sends them on.
What comes at night waits for the morning. "trade mesaj kapat" stops it, "trade mesaj aç" starts it again."""
import datetime
import hashlib
import re
import threading
import time

from .. import config, storage
from ..log import log

STATE = "trader_words.json"             # {"on", "wait": [[when, who, words, what they answer, pictures, spoken]], "seen": {mark: when}}
MARK = "💬"                             # every message from here begins with it
NIGHT = (0, 8)                          # between these hours nothing is sent
TWICE, PICTURE = 48 * 3600, 600         # the same words (he posts them in two chats) are told once in this time; so is a bare picture
ONE, EACH, MOST = 700, 250, 12          # letters shown of a single post and of each of several; how many of those
KEEP = 50
_new = threading.Event()


def _load():
    return dict({"on": True, "wait": [], "seen": {}}, **(storage.load(STATE, None) or {}))


def heard(text, sender, pictures=0, spoken=False, late=0):
    """A post without a trade in it, written late seconds ago. Never raises: the reader of the trades must not stop for it."""
    try:
        _keep(text, sender, pictures, spoken, time.time() - late)
    except Exception as e:
        log("words", "not kept:", repr(e)[:150])


def _keep(text, sender, pictures, spoken, when):
    from . import copytrade
    own = copytrade._own(text)
    who = copytrade._who(None, own, sender)
    older = text[len(own):].split(": ", 1)[-1].rstrip(")") if len(own) < len(text) else ""      # (the post this one answers)
    older = "bir resim" if older.startswith("(only the picture") else _plain(older)[:100]
    words = _plain(own)
    bare = _bare(words)
    if who not in copytrade.TRADERS or not (bare or pictures or spoken):
        return                                                # (a lone "🔥" is no news)
    mark = hashlib.sha1(("%s|%s" % (who, bare)).encode("utf-8")).hexdigest()[:12]
    now = time.time()
    with storage.lock(STATE):
        st = _load()
        if not st["on"] or now - st["seen"].get(mark, 0) < (TWICE if bare else PICTURE):
            return
        st["seen"] = dict({k: t for k, t in st["seen"].items() if now - t < TWICE}, **{mark: now})
        st["wait"] = [*st["wait"], [when, who, words[:2000], older, pictures, bool(spoken)]][-KEEP:]
        storage.save(STATE, st)
    _new.set()


def _plain(text):
    """Without links, in one line. Of an X post that is shared as a link the words are kept (they are what he wrote), unless he has typed
    them above it as well."""
    said, _, shared = " ".join(re.sub(r"https?://\S+", "", text or "").split()).partition("(Shared post: ")
    shared = re.sub(r"^.{1,60}? on X\b:?\s*", "", shared.rstrip()[:-1])
    return said.strip() if _bare(said) and _bare(said) in _bare(shared) else (said + shared).strip()


def _bare(text):
    return re.sub(r"[\W_]+", "", text.lower())


def _body(row, n):
    _, _, words, older, pictures, spoken = row
    return " ".join(x for x in (
        "«%s%s»" % (words[:n].rstrip(), "…" if len(words) > n else "") if words else "",
        "🖼 %d resim" % pictures if pictures > 1 else "🖼" if pictures else "",
        "🎤 sesli ya da görüntülü mesaj, onu dinleyemiyorum" if spoken else "",
        "(↩️ şuna cevap: %s)" % older if older else "") if x)


def _text(rows, now):
    def clock(t):
        return datetime.datetime.fromtimestamp(t, config.TZ).strftime("%H:%M")
    who = " ve ".join(dict.fromkeys(r[1] for r in rows))
    if len(rows) == 1:
        when, _, words, _, pictures, _ = rows[0]
        return "%s *%s %s*, yeni işlem görmedim%s\n%s" % (
            MARK, who, "yazdı" if words else "resim attı" if pictures else "konuştu", " (%s)" % clock(when) if now - when > 600 else "",
            _body(rows[0], ONE))
    return "%s *%s %d şey yazdı*, yeni işlem görmedim\n%s%s" % (
        MARK, who, len(rows), "\n".join("%s%s %s" % (clock(r[0]), " *%s*" % r[1] if " ve " in who else "", _body(r, EACH))
                                         for r in rows[-MOST:]),
        "\n(ilk %d tanesini yazmadım)" % (len(rows) - MOST) if len(rows) > MOST else "")


def _send(notify, now):
    """Sends what is waiting; what WhatsApp does not take now stays for the next round."""
    rows = _load()["wait"]
    if not rows or NIGHT[0] <= datetime.datetime.fromtimestamp(now, config.TZ).hour < NIGHT[1]:
        return
    if notify(_text(rows, now)) is False:
        return
    with storage.lock(STATE):
        st = _load()
        st["wait"] = [r for r in st["wait"] if r not in rows]
        storage.save(STATE, st)


def _loop(ctx):
    while True:
        _new.wait(60)
        _new.clear()
        try:
            _send(ctx.notify, time.time())
        except Exception as e:
            log("words", "not sent:", repr(e)[:150])


def start(ctx):
    threading.Thread(target=_loop, args=(ctx,), daemon=True, name="words").start()


def _cmd_words(text, m):
    on = bool(m.groupdict().get("on"))
    with storage.lock(STATE):
        st = _load()
        storage.save(STATE, dict(st, on=on, wait=st["wait"] if on else []))
    return ("Tamam, işlem olmayan yazdıklarını da sana iletirim. Kapatmak için: *trade mesaj kapat*" if on else
            "Tamam, işlem olmayan yazdıklarını artık iletmem. İşlemler aynen gelir. Açmak için: *trade mesaj aç*")


RULE = ("POSTS WITHOUT A TRADE: what the traders write besides their trades is passed on to him by your code (the messages with %s). "
        "He switches that himself: 'trade mesaj kapat' stops it, 'trade mesaj aç' starts it. You cannot, so tell him the command." % MARK)
_OFF = r"kapa\w*|dur\w*|sus\w*|gelmesin|yok|istem\w*|off"
_WHOSE = "|".join(["trade", "[iİıI][sşSŞ]lem", *map(re.escape, sorted({*config.TRADERS, *config.TRADERS.values()}))])
# These come before the commands of copytrade and autotrade: there a sentence that ends with "kapat" is about closing trades
COMMANDS = [(re.compile(r"^\W*(?:(?:%s)\w*\W+){1,2}mesaj\w*\W+(?:(?P<off>%s)|(?P<on>a[çc]\w*|gelsin|yaz\w*|ilet\w*|on))\W*$"
                        % (_WHOSE, _OFF), re.I), _cmd_words),
            (re.compile(r"^\W*mesaj\w*\W+kapat\w*\W*$", re.I), _cmd_words)]
