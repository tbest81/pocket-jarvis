"""Reading a payment out of a plain sentence, without the model: "markete 5 euro verdim", "yok 4 euroydu", "I paid 12 euros for lunch".

2 Jan: he said all three by voice, heard "Noted, sir", "Corrected, sir", and then that nothing was noted. The small model had only said it.
Whatever is not clearly one of these goes to the model as before (skills/spending.py makes sure that it calls the tool then)."""
import re

_WORDS = {"bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7, "sekiz": 8, "dokuz": 9, "on": 10, "yirmi": 20, "otuz": 30,
          "kırk": 40, "elli": 50, "altmış": 60, "yetmiş": 70, "seksen": 80, "doksan": 90, "yüz": 100, "bin": 1000, "buçuk": .5,
          "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
          "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
          "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
ONE = r"(?:%s)" % "|".join(sorted(_WORDS, key=len, reverse=True))
NUM = r"(?:\d[\d.,]*(?: (?:bu[çc]uk|bin))?|%s(?:[ -]%s)*)" % (ONE, ONE)
CUR = r"(?:€|₺|\$|£|euros?|eur|avro|tl|lira|dolar|dollars?|bucks|usd|pounds?|sterlin)"
_OPEN = r"^\W*(?:(?:jarvis|bug[üu]n|d[üu]n|demin|az [öo]nce|[şs]imdi|ben|today|yesterday|just now)\W+)*"
_SHUT = r"(?:\W+(?:bug[üu]n|d[üu]n|demin|az [öo]nce|today|yesterday|just now|jarvis|sir|kanka))*\W*$"
_WHAT = r"(?P<what>[^\W\d_][\w'’]*(?: [^\W\d_][\w'’]*){0,3}?)"
_GAVE = r"(?:verdim|harcad[ıi]m|[öo]dedim|bay[ıi]ld[ıi]m)"
_SUM = r"(?P<n>%s) ?(?P<cur>%s)" % (NUM, CUR)
_PAID = [re.compile(_OPEN + x + _SHUT, re.I) for x in (
    _WHAT + r" " + _SUM + r"(?: para)? " + _GAVE,
    _SUM + r"(?: para)? (?:" + _WHAT + r" )?" + _GAVE,
    r"(?P<cost>)" + _WHAT + r" " + _SUM + r" (?:tuttu|tutmu[şs])",
    r"(?:i(?:['’]ve| have)? )?(?:just )?(?:spent|paid|gave) (?P<cur2>[€$£])?(?P<n>%s)(?: ?(?P<cur>%s))?(?: (?:on|for|to|at) (?:the |a "
    r"|an |my )?"
    r"(?P<what>\w[\w' -]{0,40}?))?" % (NUM, CUR))]
# nobody's groceries: money that goes to the exchange, and "I gave him 5 euros" is a payment whose name the model finds better
TRADING = re.compile(r"\b(?:bingx|binance|borsa\w*|coin\w*|kripto\w*|crypto\w*|bitcoin\w*|btc|eth|usdt|trade\w*)\b", re.I)
_NOT = re.compile(r"\b(?:ona|onlara|buna|[şs]una|bana|sana|"
                  r"neye|niye|ne|kim\w*|him|her|them|it|that|this)\b", re.I)
SAYS = re.compile(r"(?<!\w)%s ?%s\b.{0,40}\b%s\b(?! ?m[ıi]\b)|\bi (?:just )?(?:spent|paid) [€$£]?%s\b" % (NUM, CUR, _GAVE, NUM), re.I)
_END = r"(?:['’]?y?(?:d[ıiuü]|mi[şs]|m[ıu][şs])| ?(?:olacakt[ıi]|olsun|idi))?"
MENDS = re.compile(
    r"^\W*(?P<sign>(?:(?:yok|yo|hay[ıi]r|pardon|yanl[ıi][şs]|yanl[ıi][şs] s[öo]yledim|d[üu]zelt\w*|asl[ıi]nda|no|sorry|wait|actually|i "
    r"mean|i meant|"
    r"jarvis)\W+)*)(?P<old>%s ?(?:%s)?%s de[ğg]il\W+)?(?:(?:it was|make (?:it|that)|make|that was) )?(?P<n>%s) ?(?P<cur>%s)?(?P<end>%s)"
    r"(?: (?:verdim|[öo]dedim|harcad[ıi]m|tuttu))?(?:,? not %s ?(?:%s)?)?\W*$" % (NUM, CUR, _END, NUM, CUR, _END, NUM, CUR), re.I)


def number(text):
    """"12,50", "1.200", "dört", "yirmi beş", "dört buçuk", "two hundred": a number, or None."""
    text = " ".join(str(text or "").lower().replace("-", " ").split())
    if re.match(r"\d", text):
        first, _, more = text.partition(" ")
        first = first.rstrip(".,")
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", first):
            first = re.sub(r"[.,]", "", first)
        elif first.count(".") + first.count(",") > 1:
            first = re.sub(r"[.,](?=.*[.,])", "", first)
        try:
            n = float(first.replace(",", "."))
        except ValueError:
            return None
        return n + .5 if more.startswith("bu") else n * 1000 if more else n
    total = part = 0
    for w in text.split():
        v = _WORDS.get(w)
        if v is None:
            return None
        if v in (100, 1000):
            part = (part or 1) * v
            if v == 1000:
                total, part = total + part, 0
        else:
            part += v
    return (total + part) or None


def _thing(text, dative):
    """What he paid for: "markete" is the market, "kahveye" the coffee, "yemeğe" the food."""
    words = text.split()
    if dative:
        w = words[-1]
        if re.search(r"['’]\w{1,3}$", w):
            w = re.sub(r"['’]\w{1,3}$", "", w)
        elif len(words) > 1 and re.search(r"[ıiuü]n[ae]$", w):                 # otobüs bileti-ne
            w = w[:-2]
        elif re.search(r"[ıiuüoöae]y[ae]$", w):
            w = w[:-2]
        elif re.search(r"[ğg][ae]$", w) and len(w) > 4:
            w = w[:-2] + "k"
        elif re.search(r"[^ıiuüoöae\W][ae]$", w) and len(w) > 3:
            w = w[:-1]
        words[-1] = w
    return " ".join(words)


def read(text):
    """{"n", "cur", "what", "day"} of a sentence that is one payment and nothing else; None: not clearly."""
    text = " ".join(str(text or "").split())
    if "?" in text or len(text.split()) > 12 or _NOT.search(text) or TRADING.search(text):
        return None
    for i, rx in enumerate(_PAID):
        m = rx.match(text)
        n = m and number(m["n"])
        if not n:
            continue
        d, what = m.groupdict(), m["what"] or ""
        if i == 3 and not (d.get("cur") or d.get("cur2")):
            return None                                                         # "I paid 3 times"
        return {"n": n, "cur": d.get("cur") or d.get("cur2") or "", "what": _thing(what, i < 2) if what else "",
                "day": "yesterday" if re.search(r"\bd[üu]n\b|\byesterday\b", text, re.I) else "today"}
    return None


def mends(text):
    """{"n", "cur", "sure"} of "yok 4 euroydu", "12 değil 10", "no, it was 4 euros"; None: no correction of a sum. sure: he names money,
    so it can be no alarm that he moves."""
    text = " ".join(str(text or "").split())
    m = MENDS.match(text) if "?" not in text else None
    n = m and number(m["n"])
    if not n or not (m["sign"] or m["old"] or m["end"] or re.search(r"\b(?:it was|make|not)\b", text, re.I)):
        return None
    return {"n": n, "cur": m["cur"] or "", "sure": bool(m["cur"] or re.search(CUR, text, re.I))}


def rough(text):
    """(amount, currency) somewhere in the sentence, for when the model has twice only said that it noted it."""
    m = re.search(r"(?<!\w)(%s) ?(%s)" % (NUM, CUR), str(text or ""), re.I)
    return (number(m[1]), m[2]) if m and number(m[1]) else None
