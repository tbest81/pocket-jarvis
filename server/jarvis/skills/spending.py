"""What he spends: only what he says ("markete 12 euro verdim", "coffee was 1.50") and what stands in the payment mails of his bank.
Nobody looks into the bank itself, and it is a note, not bookkeeping: what he does not say is not in it, and every sum says so.

A mail counts only when it is clearly a payment and holds one single amount. The same amount on the same day, once said and once in a
mail, is one payment."""
import datetime
import os
import re
import time

from .. import brain, config, paid, storage, words
from ..claims import did
from ..log import log

BOOK = "spending.json"
HOME = os.environ.get("JARVIS_CURRENCY", "EUR").upper()[:3]
KEPT, NOTHING = 400 * 86400, "something"         # (he did not say for what)
SIGNS = (("EUR", r"€|eur|avro"), ("USD", r"\$|usd|us\W|u\.s|dol|buck"), ("TRY", r"₺|tl|try|lira|t[üu]rk"), ("GBP",
        r"£|gbp|pound|sterlin|quid|british"),
         ("CHF", r"chf|fran[ck]|swiss"), ("JPY", r"¥|jpy|yen"))


def _rows():
    return storage.load(BOOK, [])


def _change(fn):
    with storage.lock(BOOK):
        rows = [r for r in _rows() if time.time() - r["t"] < KEPT]
        out = fn(rows)
        storage.save(BOOK, rows)
    return out


def _money(amount, cur):
    return "%s %s" % (("%.2f" % amount).rstrip("0").rstrip(".") if amount == int(amount) else "%.2f" % amount, cur)


_NAMES = {"EUR": ("euro", "euros"), "USD": ("dolar", "dollars"), "TRY": ("lira", "lira"), "GBP": ("sterlin", "pounds")}


def _aloud(text, tr):
    """"12 EUR" as it is said: "12 euro", "12 euros"."""
    for cur, names in _NAMES.items():
        text = re.sub(r"\b(\S+) %s\b" % cur, lambda m: "%s %s" % (m[1], names[not tr][:-1] if m[1] == "1" and not tr and cur != "TRY" else
                                                                  names[not tr]), text)
    return text


def _currency(text):
    text = str(text or "").strip().lower()
    return (HOME if not text else next((c for c, rx in SIGNS if re.match(rx, text)), None)
            or (text.upper() if re.fullmatch(r"[a-z]{3}", text) else ""))


def _when(day):
    """A time on that day: now for today."""
    now, day = time.time(), str(day or "today").strip().lower()
    if day in ("", "today"):
        return now
    if day == "yesterday":
        return now - 86400
    try:
        d = datetime.date.fromisoformat(day)
    except ValueError:
        return None
    t = datetime.datetime(d.year, d.month, d.day, 12, tzinfo=config.TZ).timestamp()
    return t if now - KEPT < t <= now + 86400 else None


def spent(amount: float, what: str, currency: str = "", day: str = "today") -> str:
    """He has paid for something: note it, also when he only mentions it ("markete 12 euro verdim", "the haircut was 20"). Not for prices
    he asks about, not for what he plans to buy, and not for money in trades. amount: the number. what: for what, two or three words in
    his language. currency: as he said it, empty when he did not. day: "today", "yesterday" or YYYY-MM-DD."""
    try:
        n = round(float(str(amount).replace(",", ".")), 2)
    except ValueError:
        return "Error: amount must be a number."
    t, cur, name = _when(day), _currency(currency), " ".join(str(what).split())[:60].strip("?- ") or NOTHING
    if not cur:
        return "FAILED - not noted: give the currency in three letters (USD, CHF ...)."
    if not 0 < n < 100000 or t is None:
        return "FAILED - not noted: check the amount and the day."
    wrong = _change(lambda rows: _corrected(rows, n, name))
    _change(lambda rows: _put(rows, {"t": t, "amount": n, "cur": cur, "what": name, "by": "him"}))
    said, today = "Noted: %s for %s. %s" % (_money(n, cur), name, _sums()), [r for r in _rows() if _start("today", time.time()) <= r["t"]]
    if wrong:
        return said + " It takes the place of the %s from a moment ago, because he corrected himself." % _money(wrong["amount"],
                wrong["cur"])
    if len(today) > 1 and t >= _start("today", time.time()):
        return words.done(said, ["Not ettim efendim. Bugün toplam %s." % _aloud(_total(today).replace(" and ", " ve "), True)],
                          ["Got it. That makes %s today, sir." % _aloud(_total(today), False)])
    what = "" if name == NOTHING else name + ", "
    return words.done(said, ["Not ettim efendim: %s%s." % (what, _aloud(_money(n, cur), True))],
                      ["Noted, sir: %s%s." % (what, _aloud(_money(n, cur), False))])


def _corrected(rows, amount, what):
    """"12 değil 10 euroydu": the 12 of a moment ago go out again. Only the last one, and only when it is about the same thing."""
    from . import manners
    text, last = brain.CURRENT.get("text", "") or "", max(rows, key=lambda r: r["id"], default=None)
    if not last or last["by"] != "him" or time.time() - last.get("made", last["t"]) > 1800 or not words.changed(text):
        return None
    numbers = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", text)]
    if last["amount"] in numbers and amount != last["amount"] or manners.stems(what) & manners.stems(last["what"]):
        rows.remove(last)
        return last
    return None


def _put(rows, new):
    """One payment that he told and that came in a mail too is one."""
    for r in rows:
        same = r["cur"] == new["cur"] and abs(r["amount"] - new["amount"]) < .005 and abs(r["t"] - new["t"]) < 2 * 86400
        if same and r["by"] != new["by"] and not r.get("both"):
            r["both"] = True
            if new["by"] == "him":
                r["what"] = new["what"]
            return
    new["id"], new["made"] = max([r["id"] for r in rows] + [0]) + 1, time.time()
    rows.append(new)
    rows.sort(key=lambda r: r["t"])


def not_spent(what: str = "last") -> str:
    """Take a payment out of the notes again, because it was wrong or he got the money back. what: "last" for the one noted last, or words
    or the amount of it."""
    want = str(what).strip().lower()

    def drop(rows):
        if not rows:
            return None
        number = re.sub(r"[^\d.]", "", want.replace(",", "."))
        hit = max(rows, key=lambda r: r["id"]) if want in ("", "last") else next(
            (r for r in reversed(rows) if want in r["what"].lower() or number in ("%g" % r["amount"], "%.2f" % r["amount"])), None)
        if hit:
            rows.remove(hit)
        return hit
    hit = _change(drop)
    if not hit:
        return "FAILED - there is no such payment."
    return "Taken out: %s for %s. %s" % (_money(hit["amount"], hit["cur"]), hit["what"], _sums())


def _start(period, now):
    d = datetime.datetime.fromtimestamp(now - config.DAY_BEGINS * 3600, config.TZ)               # at two in the night it is still today
    d = d.replace(hour=config.DAY_BEGINS, minute=0, second=0, microsecond=0)
    back = {"today": 0, "week": d.weekday(), "month": d.day - 1}[period]
    return (d - datetime.timedelta(days=back)).timestamp()


def _total(rows):
    """"34.50 EUR and 20 USD": currencies are not added up."""
    out = {}
    for r in rows:
        out[r["cur"]] = out.get(r["cur"], 0) + r["amount"]
    some = [_money(v, k) for k, v in sorted(out.items(), key=lambda x: (x[0] != HOME, -x[1]))]
    return " and ".join(x for x in (", ".join(some[:-1]), some[-1]) if x) if some else "nothing"


def _sums(now=None):
    now, rows = now or time.time(), _rows()
    return "So far today %s, this week %s, this month %s." % tuple(
        _total([r for r in rows if _start(p, now) <= r["t"] <= now]) for p in ("today", "week", "month"))


def spending(period: str = "month") -> str:
    """What he has spent: for every question about his own spending. period: "today", "yesterday", "week", "month", "year", or a day
    or month as YYYY-MM-DD or YYYY-MM."""
    now, p = time.time(), str(period).strip().lower()
    day = config.his_day
    p = {"bugün": "today", "dün": "yesterday", "year": day(now)[:4]}.get(p, p)
    if p == "yesterday" or re.fullmatch(r"\d{4}(?:-\d\d){0,2}", p):
        start = day(now - 86400) if p == "yesterday" else p
        rows, name = [r for r in _rows() if day(r["t"]).startswith(start)], p
    else:
        p = p if p in ("today", "week", "month") else "month"
        rows, name = [r for r in _rows() if _start(p, now) <= r["t"] <= now], "today" if p == "today" else "this " + p
    if not rows:
        return "Nothing is noted for %s. You only know what he tells you and what his bank's payment mails say." % name
    kinds = {}
    for r in rows:
        kinds.setdefault((r["what"].lower(), r["cur"]), []).append(r)
    top = sorted(kinds.values(), key=lambda some: -sum(r["amount"] for r in some))[:8]
    return "Noted for %s: %s in %d payment%s. The biggest: %s. (Only what he told you and what the bank's mails say.)" % (
        name, _total(rows), len(rows), "" if len(rows) == 1 else "s", "; ".join(
            "%s %s%s" % (some[0]["what"], _total(some), " (%d times)" % len(some) if len(some) > 1 else "") for some in top))


# ---------------------------------------------------------------- the bank's mails
_N = r"(\d{1,3}(?:[. ]\d{3})*|\d+)([.,]\d{2})"
_AMOUNT = re.compile(r"(?:(?:EUR|€)\s*%s(?!\d))|(?<![\d.,])%s\s*(?:EUR|€|euro)" % (_N, _N), re.I)
_PAID = re.compile(r"\bpagament\w*|\bacquist\w*|\bspes[ao]\b|\baddebit\w*|\bpayment\b|\bpurchase\b|\bpaid\b", re.I)
_CAME = re.compile(r"\baccredit\w*|\bricevut\w*|\brimbors\w*|\bin entrata\b|\brefund\w*|\breceived\b|\bsaldo\b|\brifiutat\w*|"
                   r"\bnegat\w*|\bdeclined\b|\bprelievo\b|\bin scadenza\b|\bpromemoria\b", re.I)
_SHOP = re.compile(r"\b(?:presso|at|c/o)\s+([A-Z0-9][\w.&' -]{2,40}?)"
                   r"(?=\s+(?:il|del|in data|on|con|alle|ore|carta|per|di)\b|[,.;]|\s*$)")


def from_mail(subject, text, now=None):
    """A payment in a mail of his bank. None when it is not clearly one: then nothing is noted."""
    whole = " ".join(("%s. %s" % (subject, text)).split())
    found = {re.sub("[. ]", "", a or c) + (b or d).replace(",", ".") for a, b, c, d in _AMOUNT.findall(whole)}
    if len(found) != 1 or not _PAID.search(whole) or _CAME.search(whole):
        return None
    n = float(found.pop())
    if not 0 < n < 20000:
        return None
    shop = _SHOP.search(whole)
    name = shop.group(1).strip().title() if shop else "card payment"
    row = {"t": now or time.time(), "amount": n, "cur": "EUR", "what": name, "by": "bank"}
    _change(lambda rows: _put(rows, row))
    log("spending", "one payment from a mail of the bank")
    return row


def today():
    """"13.50 EUR" for the Today box, "" when nothing is noted."""
    rows = [r for r in _rows() if _start("today", time.time()) <= r["t"] <= time.time()]
    return _total(rows) if rows else ""


def in_short(now):
    """For HIS LIFE: only what is known, and only when something is."""
    rows = [r for r in _rows() if _start("month", now) <= r["t"] <= now]
    if not rows:
        return ""
    last = rows[-1]
    return "Spent, as far as he told you: %s Last: %s for %s." % (_sums(now), _money(last["amount"], last["cur"]), last["what"])


# ---------------------------------------------------------------- what the code does by itself (paid.py says why)
def _euros(n, cur):
    return _aloud(_money(n, cur), words.turkish())


def _one_of(in_turkish, in_english):
    return str(words.one_of(in_turkish, in_english))


def _note(n, cur, what, day):
    """Writes one payment down and says so."""
    what = what or NOTHING
    _change(lambda rows: _put(rows, {"t": _when(day), "amount": round(n, 2), "cur": cur, "what": what, "by": "him"}))
    log("spending", "noted by code")
    sum_, rows = _euros(n, cur), [r for r in _rows() if _start("today", time.time()) <= r["t"]]
    if len(rows) > 1 and day == "today":
        total = _aloud(_total(rows).replace(" and ", " ve " if words.turkish() else " and "), words.turkish())
        return _one_of(["Yazdım efendim. Bugün %s oldu." % total], ["Noted, sir. That makes %s today." % total])
    of = "" if what == NOTHING else what + ", "
    return _one_of(["Not ettim efendim: %s%s." % (of, sum_), "Yazdım efendim: %s%s." % (of, sum_)], ["Noted, sir: %s%s." % (of, sum_)])


class _When:
    """Stands where a command has its regex: search(text) finds something only when it is meant, no other command's words."""
    def __init__(self, search):
        self.search = search


def _paid(text):
    got = paid.read(text)
    return got if got and _currency(got["cur"]) and 0 < got["n"] < 100000 else None


def _cmd_paid(text, got):
    return _note(got["n"], _currency(got["cur"]), got["what"], got["day"])


def _last(within):
    last = max(_rows(), key=lambda r: r["id"], default=None)
    return last if last and last["by"] == "him" and time.time() - last.get("made", last["t"]) < within else None


def _mends(text):
    """"yok 4 euroydu", right after a payment. Without a word of money ("yok 10 olsun") only when the payment was the last thing he said: it
    may be an alarm that he moves."""
    got = paid.mends(text)
    last = _last(1800) if got else None
    if not last or not 0 < got["n"] < 100000:
        return None
    before = next((r[1] for r in reversed(storage.load(brain.HIST, [])) if r[0] == "user"), "")
    if not got["sure"] and not (paid.read(before) or (paid.mends(before) or {}).get("sure") or _SAYS.search(before)):
        return None
    new = {"amount": round(got["n"], 2), "cur": _currency(got["cur"]) if got["cur"] else last["cur"]}
    return (new, last) if new["cur"] else None


def _cmd_mend(text, got):
    new, last = got
    _change(lambda rows: [r.update(new, made=time.time()) for r in rows if r["id"] == last["id"]])
    log("spending", "corrected by code")
    of = "" if last["what"] == NOTHING else last["what"] + ", "
    return _one_of(["Düzelttim efendim: %s%s." % (of, _euros(new["amount"], new["cur"]))],
                   ["Corrected, sir: %s%s." % (of, _euros(new["amount"], new["cur"]))])


_PERIODS = (("today", r"bug[üu]n|today", "Bugün", "today"), ("yesterday", r"d[üu]n|yesterday", "Dün", "yesterday"),
            ("week", r"bu hafta|this week", "Bu hafta", "this week"), ("month", r"bu ay|this month", "Bu ay", "this month"),
            ("year", r"bu (?:y[ıi]l|sene)|this year", "Bu yıl", "this year"), ("last", r"ge[çc]en ay|last month", "Geçen ay", "last month"))
_WHEN = r"(?:%s)" % "|".join(x[1] for x in _PERIODS)
HOW_MUCH = re.compile(r"^\W*(?:(?:jarvis|peki|so|and|ee|e)\W+)*(?:%s\W+)?(?:toplam )?(?:(?:ne kadar|ka[çc])(?: (?:para|euro|lira|tl))? "
                      r"harcad[ıi]m|"
                      r"how much (?:money )?(?:did|have) i (?:spen[dt]|paid|pay))(?: (?:so far|%s|toplam))*\W*$" % (_WHEN, _WHEN), re.I)


def _cmd_how_much(text, m):
    """The sum itself never goes through the model. 2 Jan: the notes said 5, and he was told 4."""
    key, _, tr, en = next((x for x in _PERIODS if re.search(r"\b(?:%s)\b" % x[1], text, re.I)), _PERIODS[3])
    now = time.time()
    first = datetime.date.fromisoformat(config.his_day(now)).replace(day=1)
    days = {"yesterday": config.his_day(now - 86400), "year": config.his_day(now)[:4],
            "last": (first - datetime.timedelta(days=1)).isoformat()[:7]}
    rows = [r for r in _rows() if (config.his_day(r["t"]).startswith(days[key]) if key in days else _start(key, now) <= r["t"] <= now)]
    if not rows:
        return _one_of(["%s bana bir harcama söylemediniz efendim." % tr], ["You have told me of nothing %s, sir." % en])
    total = _aloud(_total(rows).replace(" and ", " ve " if words.turkish() else " and "), words.turkish())
    kinds = {}
    for r in rows:
        kinds.setdefault((r["what"].lower(), r["cur"]), []).append(r)
    most = max(kinds.values(), key=lambda some: (some[0]["cur"] == HOME, sum(r["amount"] for r in some)))
    what, its = most[0]["what"], _aloud(_total(most), words.turkish())
    if what == NOTHING:
        return _one_of(["%s %s efendim." % (tr, total)], ["%s %s, sir." % (words.up(total), en)])
    if len(kinds) == 1:
        return _one_of(["%s %s efendim. Hepsi %s." % (tr, total, what)], ["%s %s, sir, all of it for %s." % (words.up(total), en, what)])
    return _one_of(["%s %s efendim. En çok %s, %s." % (tr, total, what, its)],
                   ["%s %s, sir. Most of it for %s, %s." % (words.up(total), en, what, its)])


DROP = re.compile(r"^\W*(?:jarvis\W+)?(?:(?:en )?son(?:uncu)?\s+)?(?:(?:harcama|[öo]deme)(?:y[ıi]|m[ıi]|n[ıi])?|(?P<n>%s) "
                  r"?%s(?:y?[uıi]|luk \w+)?)"
                  r"\s+(?:sil|iptal et|geri al|[çc][ıi]kar)\W*$|"
                  r"^\W*(?:delete|remove|undo|cancel) (?:my |the )?last (?:payment|expense|spending)\W*$" % (paid.NUM, paid.CUR), re.I)


def _cmd_drop(text, m):
    n, last = paid.number(m["n"]) if m["n"] else None, _last(30 * 86400)
    hit = last if n is None else next((r for r in reversed(_rows()) if abs(r["amount"] - n) < .005), None)
    if not hit:
        return _one_of(["Öyle bir harcama yazmamıştım efendim."], ["I have no such payment, sir."])
    _change(lambda rows: rows.remove(next(r for r in rows if r["id"] == hit["id"])))
    of = "" if hit["what"] == NOTHING else hit["what"] + ", "
    return _one_of(["Sildim efendim: %s%s." % (of, _euros(hit["amount"], hit["cur"]))],
                   ["Gone, sir: %s%s." % (of, _euros(hit["amount"], hit["cur"]))])


def INSTEAD(text):
    """The model has twice only said that it noted it."""
    got = paid.rough(text) if _SAYS.search(text) else None
    cur, last = got and _currency(got[1]), _last(600)
    if cur and last and words.changed(text):                # "yok ya, dört euro verdim ben ona": the one of a moment ago, not a second one
        return _cmd_mend(text, ({"amount": round(got[0], 2), "cur": cur}, last))
    return _note(got[0], cur, "", "yesterday" if re.search(r"\bd[üu]n\b|\byesterday\b", text, re.I) else "today") if cur else None


class _SAYS:                                            # he says that he paid, in whatever words: then the tool has to run
    @staticmethod
    def search(text):
        return bool(paid.SAYS.search(text)) and not paid.TRADING.search(text) and "?" not in text


COMMANDS = [(_When(_paid), _cmd_paid), (_When(_mends), _cmd_mend), (HOW_MUCH, _cmd_how_much), (DROP, _cmd_drop)]
MUST = [(_SAYS, {"spent", "not_spent"})]
TOOLS = [spent, not_spent, spending]
READS = {"spending"}
_ASKS = re.compile(r"\bhow much (?:did|have) i (?:spen[dt]|paid|pay)|\bmy spending\b|\bwhat did i spend\b|"
                   r"\bne kadar harca\w+|\bharcama(?:lar)?[ıi]m\b|"
                   r"\bka[çc] (?:para|euro|lira|tl) harca\w+", re.I)
AHEAD = [(lambda text: bool(_ASKS.search(text)), spending)]
RULE = (
    "SPENDING: when he says that he paid for something, note it with spent at once, also in passing, and answer in a few words, the "
    "sum only when it is interesting. Keep the currency he said (without one: %s), do not convert it. No advice on saving and no "
    "comment on what he buys unless he asks for it." % HOME)
_SUM = r"\d[\d.,]*\s*(?:€|euro\w*|eur\b|avro\w*|tl\b|lira\w*|dolar\w*|dollars?\b|usd\b)"
_NOTED = r"\b(?:noted|recorded|logged|written down|not (?:ettim|ald[ıi]m|edildi)|kaydettim|yazd[ıi]m)\b"
CLAIMS = [(re.compile(r"%s[^.!?\n]*%s|%s[^.!?\n]*%s" % (_NOTED, _SUM, _SUM, _NOTED), re.I), {"spent", "not_spent", "spending"}),
          did(r"expenses?|spending|harcama\w*|gider\w*", {"spent", "not_spent"})]
