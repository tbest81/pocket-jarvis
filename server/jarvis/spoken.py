"""Trade commands said aloud (laptop microphone, WhatsApp voice notes). A spoken sentence can be misheard, and on 29 Dec a
song was taken for his words, so what touches real money or the settings of the copying is never done on one: Jarvis says
back what he understood, and only a plain "yes" as the very next message does it. A typed command goes through at once.

before(text, via) stands in front of every message (brain.ask). via: "pc-voice", "wa-voice" and "call" (the phone) are spoken, "pc"
is typed on the laptop, None is typed on WhatsApp. A question asked on the laptop is answered there, one asked on WhatsApp there, and
one asked on the phone in the same call."""
import re
import time

from . import registry
from .log import log

SPOKEN = ("pc-voice", "wa-voice", "call")
WAIT = 120                    # seconds a question stands; a later "yes" does nothing
_twice = {}                   # what he said on the phone, when two listeners did not agree: "text", "other", "t"
_asked = {}                   # "pc" / "wa" / "call" -> (exact command, when he was asked)

_YES = r"yes|yeah|yep|sure|do it|go ahead|confirm(?:ed)?|evet|tamam|olur|yap|onayl[ıi]yorum|onayla"
_REST = r"please|sir|jarvis|do it|go ahead|that'?s right|close it|open it|kapat|gir|l[üu]tfen"
YES = re.compile(r"^\W*(?:%s)(?:\W+(?:%s|%s))*\W*$" % (_YES, _YES, _REST), re.I)
NO = re.compile(r"^\W*(?:no|nope|cancel|don'?t|hay[ıi]r|iptal|yok|bo[şs]ver|vazge[çc]\w*)\b", re.I)

# "please close HOME", "can you enter the DOGE trade", "HOME'u kapat": what he says when he does not say the exact command
_LEAD = r"^\W*(?:(?:hey|ok(?:ay)?|jarvis|please|now|then|so|just|and|can you|could you|i want(?: you)? to|let'?s)\W+)*"
_CLOSE = re.compile(_LEAD + r"(?:close|exit|get (?:me )?out of)\b|\b(?:kapat(?:sana|abilirsin)?|[çc][ıi]k)\W*$", re.I)
_OPEN = re.compile(_LEAD + r"(?:open|enter|take|copy|join|get (?:me )?in(?:to)?|go in(?:to)?)\b"
                           r"|\b(?:gir(?:sene|ebilirsin)?|a[çc])\W*$", re.I)
_TRADE = re.compile(r"\b(?:trades?|positions?|it|[iİıI][sşSŞ]lem\w*|poz\w*)\b", re.I)
_ALL = re.compile(r"\b(?:all|everything|hepsi\w*|t[üu]m\w*)\b", re.I)
_EXACT = re.compile(r"^\W*(?:trades?|treyd|[iİıI][sşSŞ]lem)\W+(?P<verb>\w+(?: it)?)\W+(?P<coin>\w+)\W*$", re.I)
_HEARD = {"gir": ("gir", "gear", "geer", "girl", "gill", "ger", "gere", "enter"),           # how "trade gir" can be written down
          "kapat": ("kapat", "capat", "kappa", "capot", "kapot", "cap it", "cut it", "close")}
_FULL = {"BITCOIN": "BTC", "ETHEREUM": "ETH", "SOLANA": "SOL", "RIPPLE": "XRP", "DOGECOIN": "DOGE", "LITECOIN": "LTC",
         "AVALANCHE": "AVAX", "POLYGON": "MATIC", "TRON": "TRX", "MONERO": "XMR", "STELLAR": "XLM", "CARDANO": "ADA",
         "CHAINLINK": "LINK"}


def heard_twice(text, other):
    """The other listener wrote it down differently: the model is told both and takes what makes sense."""
    _twice.update(text=text, other=other, t=time.time())


def other_reading(text):
    """What the other listener understood when this was said, or None."""
    fresh = _twice and time.time() - _twice["t"] < 30 and text.strip() and text.strip() in _twice["text"]
    return _twice["other"] if fresh else None


_CUT = r"[^\W\d_]{1,12}-{1,3}(?=[\s,.!?]|$)"


def steady(text):
    """"Dört l-- dört euro verdim", "what are my ne- next exams": without the word he began and broke off. As it was, no pattern knew it."""
    text = re.sub(r"\b(\w+)\b\W+(?:%s\W+)+(?=\1\b)" % _CUT, "", text, flags=re.I)
    return " ".join(re.sub(r"(?<![\w-])%s\W*" % _CUT, "", text).split()) or text


def waiting(channel):
    """Does a question about money stand there, that a "yes" would answer?"""
    command, t = _asked.get(channel, (None, 0))
    return bool(command) and time.time() - t < WAIT


def before(text, via):
    """(the message to go on with, a reply that ends it here or None)."""
    channel = "pc" if str(via or "").startswith("pc") else "call" if via == "call" else "wa"
    command, t = _asked.pop(channel, (None, 0))           # the next message answers it, or it is forgotten
    if command and NO.match(text):
        return text, "Alright, I did nothing, sir."
    if command and YES.match(text):
        if time.time() - t > WAIT:
            return text, "That was more than %d minutes ago, so I did nothing. Please say it again, sir." % (WAIT // 60)
        log("spoken", "confirmed:", command)
        return command, None
    if via not in SPOKEN:
        return text, None
    command, what = _order(text)
    if not command:
        return text, None
    if not what:                                          # nothing would change: the command itself answers
        return command, None
    _asked[channel] = (command, time.time())
    log("spoken", "asked first:", command)
    return command, "Just to be sure, sir: you want me to %s. Yes or no?" % what


def _order(text):
    """(the exact command he means, what it would do); no command: something else was said. A command without "what" only
    shows or explains something."""
    from .skills import autotrade, copytrade
    for rx, handler in registry.COMMANDS:
        m = rx.search(text)
        if not m or handler in (autotrade._cmd_close_words, autotrade._cmd_unclear, copytrade._cmd_go):
            continue
        if handler is autotrade._cmd_close:
            return _close(m.group("sym"))
        if handler is copytrade._cmd_enter:
            return _enter(m.group("sym"), m.group("more") or "")
        if handler is autotrade._cmd_mode:
            word = m.group("w").lower()
            return text, ("open trades with real money from now on" if word.startswith(("canl", "live")) else
                          "go to the test mode, without real orders" if word in ("deneme", "test") else
                          "stop opening new trades, and stop closing mine when the trader closes")
        if handler is copytrade._cmd_forget:
            return text, "take the reported %s trade off my list" % m.group("sym").upper()
        if handler is copytrade._cmd_check:
            return text, "open and close one small real trade as a test"
        if handler in (copytrade._cmd_liq, copytrade._cmd_exact, copytrade._cmd_share, copytrade._cmd_bank,
                       copytrade._cmd_follow):
            return text, "change a setting of the copying: %s" % text.strip(" .!")
        return None, None                                 # any other command changes nothing here
    m = _EXACT.match(text)
    verb = m and next((v for v, heard in _HEARD.items() if m.group("verb").lower() in heard), None)
    if verb:
        return (_close if verb == "kapat" else _enter)(m.group("coin"))
    if len(text) > 80 or "?" in text and not re.search(r"\b(?:can|could) you\b", text, re.I):
        return None, None
    if _CLOSE.search(text):
        held = [k.split("|")[0] for k in autotrade.mine()]
        coins = _coins(text, held)
        if len(coins) == 1:
            return _close(coins[0])
        if held and not coins and _ALL.search(text):
            return _close(None)
        if len(held) == 1 and _TRADE.search(text):
            return _close(copytrade._short(held[0]))
    elif _OPEN.search(text):
        coins = _coins(text, [s["symbol"] for s, _ in copytrade._offers(copytrade._load())])
        if len(coins) == 1 or not coins and _TRADE.search(text):
            return _enter(coins[0] if coins else None)
    return None, None


def _coins(text, symbols):
    """The coins among these he named: "HOME'u" and "homes" are HOME, "bitcoin" is BTC. A coin of one letter counts only
    when it was written down as a capital, and never as "A" or "I"."""
    from .skills import copytrade
    said = re.findall(r"\w+", text.upper())
    said += [_FULL[w] for w in said if w in _FULL]
    exact, near = [], []
    for name in dict.fromkeys(copytrade._short(s) for s in symbols):
        if len(name) == 1:
            if name not in "AI" and re.search(r"\b%s\b" % name, text):
                exact.append(name)
        elif copytrade._names(name) & set(said):
            exact.append(name)
        elif any(w.startswith(name) and len(w) <= len(name) + 3 for w in said):
            near.append(name)
    return exact or near


def _close(word):
    """The close he means, with the open result in the question."""
    from .skills import autotrade, bingx, copytrade
    keys = [k for k in autotrade.mine()
            if not word or copytrade._names(word) & copytrade._names(copytrade._short(k.split("|")[0]))]
    command = "trade kapat" + (" " + word if word else "")
    if not keys:
        return command, None
    t, rows = bingx._last.get("positions", (0, []))
    now = {(p.get("symbol"), bingx.side_of(p)): p.get("unrealizedProfit") for p in rows} if time.time() - t < 60 else {}
    named = []
    for sym, side in sorted(k.split("|") for k in keys):
        upnl = now.get((sym, side))
        named.append("%s %s%s" % (copytrade._short(sym), side, "" if upnl in (None, "") else
                                  ", now about %+.2f dollars" % bingx._num(upnl)))
    return command, "close " + (named[0] if len(named) == 1 else "ALL %d trades I opened: %s" % (len(named), "; ".join(named)))


def _enter(word, more=""):
    """The trade he wants in on. Which one it is must be clear, otherwise the command lists them and opens nothing."""
    from .skills import autotrade, copytrade
    command = "trade gir" + (" " + word + more if word else "")
    if autotrade.mode() == "off":
        return command, None
    st = copytrade._load()
    found = copytrade._offers(st, word, more)
    if len({(s["symbol"], s["side"], s["trader"]) for s, _ in found}) != 1:
        return command, None
    s, name = found[0][0], copytrade._short(found[0][0]["symbol"])
    return copytrade._command(s, copytrade._offers(st, name)), None if autotrade.blocked(s["symbol"]) else "open %s's %s %s%s" % (
        s["trader"], name, s["side"], " with real money" if autotrade.mode() == "live" else " as a test order")


# How "trade durum" and the like are written by somebody who does not know the commands: "treat the room", "traits", "tred" ...
_MENTIONS = re.compile(r"\b(?:tr[ea]{1,2}[iy]?[dt]e?s?|trading|durum\w*|po[sz]i[ts]\w*|[iİıI][sşSŞ]lem\w*|coins?)\b", re.I)


def _known():
    from .skills import autotrade, copytrade
    try:
        return [k.split("|")[0] for k in autotrade.mine()] + [s["symbol"] for s, _ in copytrade._offers(copytrade._load())]
    except Exception:
        return []


_TALK = re.compile(r"\b(?:what|how|who|which|why|when|where|does|did|is|are|was|were|ne|nas[ıi]l|neden|m[ıi]|mu|m[üu])\b", re.I)


def mentions_trades(text):
    """May it be a command about a trade or one of the coins? Only then is the transcriber told the commands and asked to listen once more.
    Told before it had heard anything, it wrote "trade durum" for a word it could not make out (29 Dec, twice), and told while he
    was just talking it wrote "ARC HOME short" for "our HOME short" (30 Dec). So a longer sentence or a question stays as it was heard,
    and a coin that is new beside one already heard is not believed (adds_a_coin)."""
    said = re.sub(r"^\W*(?:(?:hey|hi|ok|okay)\W+)?jarvis\W*", "", text, flags=re.I)
    return len(said.split()) <= 8 and not _TALK.search(said) and bool(_MENTIONS.search(said) or _coins(said, _known()))


def adds_a_coin(heard, again):
    """Did the second listening put another coin beside the one that was there already?"""
    known = _known()
    first = set(_coins(heard, known))
    return bool(first) and first < set(_coins(again, known))


def hint():
    """For the second listening: the commands are Turkish words in English talk, and the coins are not in any dictionary."""
    from .skills import copytrade
    coins = _known()
    return (" He may also say one of his trade commands, always written like this: 'trade durum', 'trade gir COIN', 'trade kapat COIN', "
            "'trade kapat', 'trade dur'.%s Write these only if that is really what he said, never for a noise or a word you cannot make "
            "out." % (
                " Coins he may name now: %s." % ", ".join(dict.fromkeys(copytrade._short(c) for c in coins[:12])) if coins else ""))
