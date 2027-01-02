"""The plain questions about his own day, answered out of what is written down: "yarın ne var", "hatırlatmalarım ne", "kaç saat uyudum",
"where am I", "when is my next exam", and "cancel it".

2 Jan: "what is on tomorrow?" took six seconds, named a call he had cancelled, and made an afternoon out of a plan without an hour. The
model was told all of it correctly and mixed it with what had been said before. A question with one right answer is not for it: here it is
read from the drawers and said at once. Only a sentence that asks for this one thing and nothing else is taken; the rest goes to the model.

It must hold: nothing is said that is not in a drawer, and what cannot be read is said to be unknown, never to be nothing."""
import concurrent.futures
import datetime
import re
import time

from .. import brain, config, events, holidays, storage, words
from ..log import log
from . import activity, mail, mind, phone, reminders, school, shopping, where

STATE = "known.json"
GOOGLE_WAIT = 3.0               # his calendar is asked while he waits for the answer: after so many seconds it is unknown

# The sentences are compared without the Turkish letters ("yarın" = "yarin"): half of what he types has none
_PLAIN = str.maketrans("ıİşŞçÇğĞöÖüÜâÂ’", "iissccggoouuaa'")
_HEY = (r"\W*(?:(?:hey|jarvis|peki|ee?|so|and|ok(?:ay)?|tamam|kanka|sir|bi|simdi|ya|yok|hayir|no|yeah|yes|evet|bana|please|lutfen|"
        r"(?:can|could) you(?: please)?(?: tell me| show me| read me| list)?|tell me|show me|remind me)\W+)*")
_END = (r"(?:\W+(?:jarvis|sir|kanka|acaba|ya|please|lutfen|now|right now|for me|again|bana|soyle(?:sene|yebilir misin|r misin)?|"
        r"hatirlat(?:sana|ir misin)?|bi|simdi))*\W*")
# thanks, as a sentence of its own behind the question, change nothing in it
_BYE = re.compile(r"(?<=[.!?,])\s*(?:(?:ok(?:ay)?|tamam)\W+)?(?:thanks?(?: you)?|tesekkur(?:ler| ederim))(?:\W+(?:jarvis|sir|kanka))?"
                  r"\W*$")


def _flat(text):
    return text.translate(_PLAIN).lower()


class Asks:
    """Stands where a command has its regex: one of these sentences, and nothing else with it."""
    def __init__(self, *patterns):
        self.rx = [re.compile(_HEY + "(?:" + p + ")" + _END) for p in patterns]

    def search(self, text):
        text = " ".join(str(text or "").split())
        if len(text) > 120:
            return None
        text = _BYE.sub("", _flat(text))
        return next((m for m in (rx.fullmatch(text) for rx in self.rx) if m), None)


def _say(turkish, english):
    return turkish if words.turkish() else english


def _now():
    return _local(time.time())


def _local(t):
    return datetime.datetime.fromtimestamp(t, config.TZ)


def _long(seconds):
    """"dokuz buçuk saat" is how one speaks of a night; the half hours are as exact as it is known."""
    half = round(seconds / 1800)
    if half < 2:
        n = max(1, round(seconds / 60))
        return _say("%d dakika" % n, "%d minute%s" % (n, "" if n == 1 else "s"))
    h, more = divmod(half, 2)
    return _say("%d%s saat" % (h, " buçuk" if more else ""), "an hour" if half == 2 else "%d%s hours" % (h, " and a half" if more else ""))


def _clock(d):
    return d.strftime("%H:%M")


def _at(d):
    return words.de(_clock(d)) if words.turkish() else "at " + _clock(d)


def _since(d):
    """"13:53'ten beri"."""
    return words.de(_clock(d)) + "n beri" if words.turkish() else "since " + _clock(d)


def _date(day, today, at=None):
    """"yarın", "9 Ocak Cumartesi". After midnight, while he is up, nobody is sure what today and tomorrow are: "bu sabah", and the date."""
    n, up = (day - today).days, where.still_up(time.time())
    if up and n == 0 and at and at.hour < 12:
        return _say("bu gece", "tonight") if at.hour < config.DAY_BEGINS else _say("bu sabah", "this morning")
    if 0 <= n <= (0 if up else 1):
        return _say(("bugün", "yarın")[n], ("today", "tomorrow")[n])
    return _say("%d %s %s" % (day.day, words.MONTHS_TR[day.month - 1], words.DAYS_TR[day.weekday()]),
                "on %s %d %s" % (day.strftime("%A"), day.day, day.strftime("%B")))


def _list(things):
    return words.and_(list(things))


# ---------------------------------------------------------------- what lies ahead
def _pending():
    """His reminders that are still to come: [(time or None, item)], the next one first."""
    rows = [(datetime.datetime.fromisoformat(i["when"]).astimezone(config.TZ) if "when" in i else None, i)
            for i in storage.load(reminders.REM, []) if not i["sent"] and not i.get("whole")]
    return sorted(rows, key=lambda r: (r[0] is None, r[0] or 0, r[1]["id"]))


def _what(i, short=False):
    """What happens then, as a part of a sentence."""
    text = " ".join(i["text"].split()).strip(" .")
    if i.get("call"):
        if phone.WAKE.search(text):
            return _say("sizi uyandırıyorum", "I wake you")
        return _say("sizi arıyorum", "I ring you") + ("" if short or not text else ": " + text)
    return _say("hatırlatmanız var: ", "there is a reminder: ") + text


def _comes_again(item, day):
    """Does a repeated reminder come on that day too, after the next time it is due?"""
    d = datetime.datetime.fromisoformat(item["when"]).astimezone(config.TZ).date()
    return day > d and {"day": True, "weekday": day.weekday() < 5, "week": day.weekday() == d.weekday()}.get(item.get("repeat"), False)


_DAY_WORD = (r"(?:yar[ıi]n|bug[üu]n|bu (?:ak[şs]am|gece)|tomorrow|today|tonight|this evening|"
             r"(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
             r"(?:pazartesi|sal[ıi]|[çc]ar[şs]amba|per[şs]embe|cuma|cumartesi|pazar)(?: g[üu]n[üu]|(?= (?:saat )?\d)))")
_HOUR_WORD = r"(?:(?:saat |at )?\d{1,2}[:.]\d\d(?:['’]?[dt][ae])?)"


def _bare(text):
    """A note without the day it was written with and without the hour: "Yarın sinemaya gidiyor" is no longer about tomorrow when tomorrow
    is here, and both are said by the one who knows the date."""
    text = " ".join(str(text).split()).strip(" .")
    short = re.sub(r"(?<!\w)(?:%s|%s)(?!\w)[,;]?" % (_DAY_WORD, _HOUR_WORD), " ", text, flags=re.I)
    return " ".join(short.split()).strip(" ,.;") or text


# what he himself does: "gidiyor" becomes "gidiyorsunuz"; a parcel that "geliyor" and a match that "başlıyor" stay as they are
_HIS = re.compile(r"(?:^|\s)(?:gid|bulus|izl|oyn|yap|calis|cik|don|tasin|gor|planl|dusun|bekl|uc|gez|yi|al|ver|gir|katil|tanis|"
                  r"ziyaret ed|ismarl|hazirlan|yat|kal)\w*(?:yor|[ae]cak|[ae]cek)$|\w[ae] basl\w*(?:yor|[ae]cak|[ae]cek)$")
_OTHERS = re.compile(r"^(?:anne|baba|kardes|abi|abla|kuzen|ev arkadas|arkadas)\w*(?<![yi]la)(?<![yi]le) (?!ile\b)")


def _plan(text):
    """"Ece ile sinemaya gidiyor" is the note about him; to him it is "gidiyorsunuz". "Dişçi" is "dişçi var". None: it has to be quoted."""
    text, tr = _bare(text), words.turkish()
    if tr != brain.in_turkish("bir " + text if re.search("[ığşİĞŞöüçÖÜÇ]", text) else text) and len(text.split()) > 1:
        return None                                                         # the other language, as he said it
    if tr:
        if re.search(r"(?:yor|[ae]c[ae]k)$", text):
            his = _HIS.search(_flat(text)) and not _OTHERS.search(_flat(text))
            return text + ("" if not his else "sunuz" if text.endswith("yor") else "sınız" if text.endswith("acak") else "siniz")
        return None if re.search(r"(?:[dt][ıiuü]|m[ıiuü][şs]|m[ae]k|[ıi]r)$", text) else text + ("" if text.endswith(" var") else " var")
    m = re.match(r"(?:(has|is)|going|meeting|seeing|visiting|playing|having|flying|starting|waiting|planning|getting)\b", text, re.I)
    if m:
        text = text[0].lower() + text[1:]
        return "you " + {"has": "have" + text[3:], "is": "are" + text[2:]}.get((m[1] or "").lower(), "are " + text)
    return None if re.search(r"\b(?:he|his|was|were|had|will)\b|\w{3,}ed\b", text, re.I) else "you have: " + text


def _quote(said):
    said = re.sub(r"^\W*(?:(?:hey|jarvis|yok|hay[ıi]r|no|ya)\W+)*|(?:\W+(?:ya|jarvis|sir|kanka))*\W*$", "",
                  " ".join(str(said).split()), flags=re.I)
    return _say("“%s” demiştiniz", "you told me: “%s”") % said


def _plans(day, now):
    """What he has told in passing for that day: whole sentences. The hour only when he named it: else it was the small model's guess."""
    out = []
    for x in sorted(mind._load()["things"], key=lambda x: x["when"] or 0):
        if x["when"] and _local(x["when"]).date() == day and x["when"] > now.timestamp() - (.5 if x.get("sure") else 9) * 3600:
            plan = _plan(x["what"])
            at = _at(_local(x["when"])) + " " if plan and x.get("sure") else ""
            out.append(at + plan if plan else _quote(_bare(x["what"])))
    return out + [_quote(said) for t, said in mind._just_said(now.timestamp()) if mind.day_of(t, said) == day]


_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="known")


_read = {}                      # (today, number of days) -> (when, what Google said): a week asks it once


def _google(days, today):
    at, said = _read.get((today, days), (0, None))
    if time.time() - at > 60:
        try:
            said = _pool.submit(mail.calendar_events, days).result(GOOGLE_WAIT)
        except Exception as e:
            said = "no answer: " + type(e).__name__
        _read.clear()
        _read[(today, days)] = (time.time(), said)
    return said


def _calendar(day, today, last):
    """[(time or None, title)] of his Google calendar on that day; None when it cannot be read and he uses it."""
    said = _google((last - today).days + 1, today)
    if said != "No events in that period." and not said.startswith(mail.UNTRUSTED):
        log("known", "the calendar cannot be read:", said[:80])
        return None if time.time() - storage.load(STATE, {}).get("calendar", 0) < 30 * 86400 else []      # one he never had is not missed
    storage.save(STATE, {"calendar": time.time()})
    out = []
    for line in said.split("\n"):
        m = re.match(r"(\w{3} \d\d \w{3}) (\d\d):(\d\d) - (.+)$", line)
        if m and m[1] == day.strftime("%a %d %b"):
            out.append((datetime.datetime(day.year, day.month, day.day, int(m[2]), int(m[3]), tzinfo=config.TZ), m[4]))
        elif line.startswith(day.isoformat() + " (all day) - "):
            out.append((None, line.split(" - ", 1)[1]))
    return out


def _on(day, now, daily=True, last=None):
    """Everything of that day that is still to come: ([(time or None, part of a sentence)], [whole sentences], is the calendar known?)"""
    rows = []
    for at, i in _pending():
        if at and (at.date() == day or _comes_again(i, day)) and (daily or i.get("repeat") not in ("day", "weekday")):
            at = at.replace(year=day.year, month=day.month, day=day.day)
            rows.append((at, _what(i)))
    alarm = where._load()["phone"].get("alarm", [0])[0] if where._load()["on"] else 0
    if alarm > now.timestamp() and _local(alarm).date() == day:
        rows.append((_local(alarm), _say("telefonunuzun alarmı çalıyor", "the alarm on your phone goes off")))
    for e in school.upcoming(True) + school.upcoming(False):
        if _today_plus(now, e["days"]) == day and not (e["timed"] and e["ts"] < now.timestamp()):
            rows.append((_local(e["ts"]) if e["timed"] else None, _say("%s var", "there is %s") % e["title"]))
    dates = _calendar(day, now.date(), last or day)
    for at, title in dates or []:
        if not at or at > now:
            rows.append((at, _say("takviminizde %s var", "your calendar has %s") % title))
    rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
    return rows, _plans(day, now), dates is not None


def _today_plus(now, days):
    return now.date() + datetime.timedelta(days=days)


_DAYS = ("pazartesi|monday", "sali|tuesday", "carsamba|wednesday", "persembe|thursday", "cuma|friday", "cumartesi|saturday", "pazar|sunday")
_WD = "|".join(_DAYS)
_WHEN_TR = r"(?:(?P<t>yarin(?:ki)?)|bugun(?:ku)?|bu aksam(?:ki)?|(?P<week>bu hafta(?:ki)?)|(?P<wd>%s)(?: gunu)?)" % _WD
_WHEN_EN = r"(?:(?P<t>tomorrow)|today|tonight|(?P<week>this week)|(?:on )?(?P<wd>%s))" % _WD
DAY = Asks(_WHEN_TR + r" (?:icin )?(?:bir ?|bi ?)?(?:ne(?:ler)?(?:im)? var|plan(?:im|lar|larim)?(?: ne(?:ler)?| var mi)?|sey(?:im)? var mi|"
           r"programim(?: ne)?|ne(?:ler)? yapiyor(?:um|uz)|ne(?:ler)? (?:yapmayi )?planl(?:iyor(?:d)?um|amistim))(?: ben)?",
           r"(?!what(?:'?s| is) (?:today|tonight))what(?:'?s| is| are| do i have| have i got)(?: my plans?)?"
           r"(?: (?:on|up|planned|happening|there))?(?: for(?: me)?)? " + _WHEN_EN,
           r"(?:do i have|is there|have i got) (?:anything|something|any plans?)(?: on| planned)?(?: for)? " + _WHEN_EN,
           r"what (?:did i plan|am i doing|was i planning)(?: to do)?(?: for)? " + _WHEN_EN,
           r"(?:my )?plans? for " + _WHEN_EN, r"what(?:'?s| is) my (?:plan|schedule)(?: for)? " + _WHEN_EN)


def _cmd_day(text, m):
    """After midnight, before he has slept, his "tomorrow" is the day that has begun; and so is "today"."""
    now, g = _now(), m.groupdict()
    today = now.date()
    if g.get("week"):
        return _week(now)
    day = today + datetime.timedelta(days=bool(g.get("t")) and not where.still_up(now.timestamp()))
    if g.get("wd"):
        n = next(n for n, x in enumerate(_DAYS) if g["wd"] in x.split("|"))
        day = today + datetime.timedelta(days=(n - today.weekday()) % 7)
    rows, plans, known = _on(day, now)
    name = words.up(_date(day, today)) if g.get("wd") else _say("Yarın", "Tomorrow") if g.get("t") else _say("Bugün", "Today")
    parts = [("%s %s" % (_at(at), what) if at else what) for at, what in rows] + plans
    if not rows and plans and plans[0].startswith(("“", "you told me")):
        parts[0] = _say("kayıtlı bir şey yok ama ", "has nothing fixed, but ") + parts[0]
    if not parts:
        out = _say("%s için kayıtlı bir şey yok efendim." % name, "There is nothing down for %s, sir." % re.sub(
            "^(?:Tom|Tod|On )", lambda x: x[0].lower(), name).replace("on ", ""))
    else:
        out = "%s %s%s." % (name, parts[0], _say(" efendim", ", sir"))
        out += "".join(" %s." % words.up(x) for x in parts[1:])
    free = holidays.holiday(day)
    if free:
        out += _say(" Resmî tatil: %s, çoğu yer kapalı.", " It is a public holiday, %s, and most shops are closed.") % free
    return out + ("" if known else _no_google())


def _no_google():
    return _say(" Google takviminize şu an bakamadım.", " I could not look into your Google calendar just now.")


def _week(now):
    """What the next seven days hold, by day: dates, calendar, plans and single reminders; what comes every day is left out."""
    today, out, known = now.date(), [], True
    for n in range(7):
        day = today + datetime.timedelta(days=n)
        rows, plans, ok = _on(day, now, daily=False, last=today + datetime.timedelta(days=6))
        known = known and ok
        those = ["%s %s" % (_at(at), what) if at else what for at, what in rows] + plans
        out += ["%s %s" % (_date(day, today), those[0])] + those[1:] if those else []
    if not out:
        return _say("Önümüzdeki yedi gün için kayıtlı bir şey yok efendim.", "There is nothing down for the next seven days, sir.") + (
            "" if known else _no_google())
    return words.up(out[0]) + _say(" efendim.", ", sir.") + "".join(" %s." % words.up(x) for x in out[1:10]) + (
        "" if known else _no_google())


# ---------------------------------------------------------------- his reminders
def _when(at, i, today):
    """"yarın 10:00'da", "her gün 10:00'da", "eve gelince"."""
    if at is None:
        tr = {("home", False): "eve gelince", ("home", True): "evden çıkınca", ("school", False): "okula varınca",
              ("school", True): "okuldan çıkınca"}.get((i["place"], bool(i.get("leaving"))),
                                                     "%s: %s" % (i["place"], "çıkınca" if i.get("leaving") else "varınca"))
        en = {("home", False): "when you get home", ("home", True): "when you leave home"}.get(
            (i["place"], bool(i.get("leaving"))), "when you %s %s" % ("leave" if i.get("leaving") else "get to", i["place"]))
        return _say(tr, en)
    each = {"day": ("her gün", "every day"), "weekday": ("hafta içi her gün", "on weekdays"),
            "week": ("her %s" % words.DAYS_TR[at.weekday()], "every " + at.strftime("%A"))}.get(i.get("repeat"))
    return "%s %s" % (_say(*each) if each else _date(at.date(), today, at), _at(at))


def _each(at, i, today):
    """One of them in a list: "yarın 10:00'da uyandırma", "çamaşır, eve gelince"."""
    text = " ".join(i["text"].split()).strip(" .")
    what = text if not i.get("call") else _say("uyandırma", "waking you") if phone.WAKE.search(text) else _say("arama: ", "a call: ") + text
    return "%s %s" % (_when(at, i, today), what) if words.turkish() else "%s %s" % (what, _when(at, i, today))


REMINDERS = Asks(r"(?:bekleyen )?(?:hangi )?hatirlatma(?:lar|larim|larimi|m)? (?:ne(?:ler)?|neydi|var mi|hangileri|soyle|oku"
            r"|goster|say)", r"hatirlatmalarimi?",
                 r"ne(?:ler)? hatirlatacaksin(?: bana)?", r"(?:bekleyen )?hatirlatma(?:lar)? ne(?:ler)? var",
                 r"(?:what(?:'?s| are| is)|list|show(?: me)?|tell me) (?:all )?(?:my |the )?(?:pending |active )?reminders?",
                 r"(?:do i have|are there|have i got|what) (?:any )?(?:pending )?reminders?(?: do i have)?", r"my reminders")


def _cmd_reminders(text, m):
    rows, today = _pending(), _now().date()
    if not rows:
        return _say("Bekleyen hatırlatmanız yok efendim.", "There are no reminders waiting, sir.")
    each = [_each(at, i, today) for at, i in rows[:8]]
    if len(rows) == 1:
        return _say("Tek hatırlatmanız var efendim: %s.", "Just one, sir: %s.") % each[0]
    if len(rows) > len(each):
        each.append(_say("%d tane daha", "%d more") % (len(rows) - len(each)))
    return _say("%d hatırlatmanız var efendim: %s.", "%d of them, sir: %s.") % (len(rows), _list(each))


_IT, _OFF = r"(?:o |bu |su |son |that |this |the |my |last )?", r" (?:iptal(?: et(?:sene)?)?|sil(?:sene)?|kaldir(?:sana)?)"
CANCEL = Asks(r"(?P<all>(?:(?:butun|tum) )?hatirlatmalari(?:mi)?|hatirlatmalarin(?:in|imin)? (?:hepsini|tamamini))" + _OFF,
              _IT + r"(?:hatirlatma(?:yi|mi)|(?P<call>alarm(?:i|imi)|uyandirmayi|aramayi))" + _OFF,
              r"(?P<it>(?:(?:onu|bunu) )?iptal et(?: (?:onu|bunu))?)",
              r"(?:cancel|delete|remove) (?P<all>(?:all )?(?:of )?(?:my |the )?reminders|all of them)",
              r"(?:cancel|delete|remove) " + _IT + r"(?:reminder|(?P<call>alarm|wake[- ]?up call|call))", r"cancel (?P<it>it|that)")


def _that(rows):
    """What a bare "iptal et" means: the reminder that was the last thing spoken of. None when it was something else (a mail, a trade)."""
    talk = [(t, u) for t, u, _ in mind._said(time.time() - 900) if not _POLITE.search(u)]
    if talk and len(rows) == 1 and REMINDERS.search(talk[-1][1]):
        return rows[0]
    last = max(rows, key=lambda r: r[1].get("made", 0), default=None)
    made = last[1].get("made", 0) if last else 0
    return last if time.time() - made < 900 and not any(t > made + 30 for t, _ in talk) else None


_POLITE = re.compile(r"^\W*(?:(?:ok(?:ay)?|tamam(?:d[ıi]r)?|eyvallah|te[şs]ekk\w+|ederim|sa[ğg] ?ol\w*|thanks?|thank you|jarvis|sir)"
                     r"\W*)+$", re.I)


def _cmd_cancel(text, m):
    """One that stands alone is meant, or the one set a moment ago; among several he is asked."""
    rows, g = _pending(), m.groupdict()
    today = _now().date()
    recent = [r for r in rows if time.time() - r[1].get("made", 0) < 900]
    if g.get("it"):
        rows = [r for r in [_that(rows)] if r]
        if not rows:
            return None                                             # something else is meant: the model sees what was said before
    elif g.get("call"):
        rows = [r for r in rows if r[1].get("call")]
    if not rows:
        alarm = where._load()["phone"].get("alarm", [0])[0]
        if g.get("call") and alarm > time.time():
            return _say("Benim kurduğum bir şey yok efendim. Telefonunuzun kendi alarmı %s, onu siz kapatabilirsiniz." % _at(_local(alarm)),
                        "I have set none, sir. The alarm on your phone %s is its own; only you can switch that off." % _at(_local(alarm)))
        return _say("İptal edecek bir hatırlatma yok efendim.", "There is no reminder to cancel, sir.")
    if len(rows) > 1 and not g.get("all"):
        if len(recent) != 1 or recent[0] not in rows:
            return _say("Hangisini efendim? %s.", "Which one, sir? %s.") % words.up(", ".join(_each(at, i, today) for at, i in rows[:6]))
        rows = recent
    gone = {i["id"] for _, i in rows}
    with storage.lock(reminders.REM):
        storage.save(reminders.REM, [i for i in storage.load(reminders.REM, []) if i["id"] not in gone])
    log("known", "cancelled", len(gone))
    if len(gone) > 1:
        return _say("Hepsini iptal ettim efendim, %d taneydi." % len(gone), "All %d are cancelled, sir." % len(gone))
    return _say("İptal ettim efendim: %s.", "Cancelled, sir: %s.") % _each(*rows[0], today)


# ---------------------------------------------------------------- tasks, shopping, exams
TASKS = Asks(r"(?:gorev(?:ler)?(?:im)?|yapilacaklar(?:im)?)(?: (?:ne(?:ler)?|var mi|listesi|listem|soyle))?",
            r"gorev listem(?:de)?(?: ne(?:ler)? var)?",
             r"(?:what(?:'?s| are| is)|list|show(?: me)?) (?:on )?(?:my )?(?:open )?(?:tasks?|to-?dos?|to-?do list|task list)",
             r"(?:all )?my tasks", r"gorevlerimi|yapilacaklarimi")


def _cmd_tasks(text, m):
    rows = [" ".join(t["text"].split()).strip(" .") for t in reminders.open_tasks()]
    if not rows:
        return _say("Listenizde açık bir görev yok efendim.", "There is nothing on your task list, sir.")
    if len(rows) == 1:
        return _say("Tek göreviniz var efendim: %s." % rows[0], "Just one, sir: %s." % rows[0])
    return _say("%d göreviniz var efendim: %s.", "%d of them, sir: %s.") % (len(rows), _list(rows[:10]))


SHOPPING = Asks(r"alisveris (?:listem?|listesi)(?:nde|de)?(?: (?:ne(?:ler)?(?: var)?|soyle|oku))?",
            r"(?:marketten )?ne(?:ler)? almam (?:lazim|gerek(?:iyor)?)",
                r"marketten ne(?:ler)? alacaktim", r"what do i (?:need|have) to (?:buy|get)",
                r"what(?:'?s| is) on (?:my|the) shopping list",
                r"(?:my )?shopping list")


def _cmd_shopping(text, m):
    names = [x[:1].lower() + x[1:] for x in shopping._names()]
    if not names:
        return _say("Alışveriş listeniz boş efendim.", "Your shopping list is empty, sir.")
    return _say("%s efendim." % words.up(_list(names)), "%s, sir." % words.up(_list(names)))


_NEXT = r"(?:(?:bir )?sonraki |en yakin |ilk )?"
EXAMS = Asks(_NEXT + r"sinav(?:im|a|ima)? (?:ne zaman|kac gun(?: kaldi| var)?|hangisi)",
            r"(?P<all>sinavlarimi?)(?: (?:ne zaman|ne(?:ler)?|hangileri|soyle))?",
             r"(?:when(?:'?s| is)|what(?:'?s| is)) (?:my |the )?(?:next |new |first )?exam(?: date)?",
             r"how (?:long|many days)(?: is it| are left| left| do i have)? (?:until|till|to|before) (?:my |the )?(?:next |first )?exam",
             r"(?:when|what) are (?:all )?(?:my |the )?(?P<all>(?:all |next |upcoming )?exams?(?: dates)?)",
             r"(?P<all>(?:all )?(?:of )?my (?:all |next |upcoming )?exams)", r"(?P<all>(?:butun |tum )sinavlarim(?:i)?)")


def _cmd_exams(text, m):
    now = _now()
    rows = [e for e in school.upcoming(True) if not (e["timed"] and e["ts"] < now.timestamp())]
    if not rows:
        return _say("Kayıtlı bir sınavınız yok efendim.", "No exam is written down, sir.")

    def one(e, sir="", left=True):
        day = _today_plus(now, e["days"])
        at = " " + _at(_local(e["ts"])) if e["timed"] else ""
        left = "" if e["days"] < 2 or not left else _say(" %d gün var.", " That is in %d days.") % e["days"]
        when = _date(day, now.date(), _local(e["ts"]) if e["timed"] else None)
        return "%s, %s%s%s.%s" % (e["title"], when, at, sir, left)
    if not m.groupdict().get("all") or len(rows) == 1:
        return one(rows[0], _say(" efendim", ", sir"))
    return _say("%d sınavınız var efendim. %s", "%d of them, sir. %s") % (
        len(rows), " ".join(one(e, left=e is rows[0]) for e in rows[:6]))


# ---------------------------------------------------------------- his night, and where he is
_NIGHT = r"(?:bugun|dun(?: gece)?|bu gece|gece|bu sabah|sabah)"
SLEEP = Asks(r"(?:" + _NIGHT + r" )?(?:kac saat|ne kadar) uyu(?:dum|musum)(?: " + _NIGHT + r")?",
             r"(?:" + _NIGHT + r" )?(?:saat )?kacta (?:uyandim|uyanmisim|kalktim|yattim|yatmisim|uyudum)(?: " + _NIGHT + r")?",
             r"how (?:long|much|many hours) (?:did|have) i (?:sleep|slept)(?: (?:last night|today|tonight))?",
             r"how did i sleep(?: last night)?",
             r"(?:when|what time) did i (?:wake up|get up|go to (?:bed|sleep)|fall asleep)(?: (?:today|this morning|last night"
             r"|yesterday))?")


def _cmd_sleep(text, m):
    st = where._load()
    got = where.sleep(st, time.time()) if st["on"] else None
    if not got:
        return _say("Dün gece ne zaman uyuduğunuzu bilmiyorum efendim. “1'de yattım, 9'da kalktım” derseniz yazarım.",
                    "I do not know when you slept, sir. Tell me “I slept from one to nine” and I have it.")
    up, a, b = sum(y - x for x, y in got["up"]), _local(got["from"]), _local(got["to"])
    if where.doubtful(got):
        return _say("%s %s arasında telefona dokunmadınız efendim. Ne kadarını uyuduğunuzu bilmiyorum." % (_clock(a) + " ile", _clock(b)),
                    "You did not touch your phone from %s to %s, sir. How much of it you slept I do not know." % (_clock(a), _clock(b)))
    about = "" if got.get("said") else _say("Aşağı yukarı ", "About ")
    between = _say(" Arada %s uyanıktınız.", " You were up for %s in between.") % _long(up) if up >= 600 else ""
    return words.up(_say("%s%s efendim. %s uyudunuz, %s kalktınız.%s" % (about, _long(got["asleep"]), _at(a), _at(b), between),
                         "%s%s, sir, from %s to %s.%s" % (about, _long(got["asleep"]), _clock(a), _clock(b), between)))


WHERE = Asks(r"(?:su ?an )?(?:ben )?nerde?yim(?: (?:su ?an|ben))?", r"(?:su ?an )?(?:ben )?nerede?yim(?: (?:su ?an|ben))?",
             r"where (?:am i|i am)")


def _cmd_where(text, m):
    """Only when it is a place with a name and the phone is heard of; a street is looked up by the tool."""
    st = where._load()
    at = st["at"]
    if not st["on"] or not at or not at["name"] or time.time() - where._heard(st) > where.SILENT:
        return None
    name, since = at["name"], _local(at["since"])
    same = since.date() == _now().date()
    when = _since(since) if same else _say("dünden beri", "since yesterday") if (_now().date() - since.date()).days == 1 else None
    tr = {"home": "Evdesiniz", "school": "Okuldasınız", "work": "İştesiniz"}.get(name, "%s, oradasınız" % words.up(name))
    en = {"home": "You are at home", "school": "You are at school", "work": "You are at work"}.get(name, "You are at " + name)
    return _say("%s efendim%s." % (tr, ", " + when if when else ""), "%s, sir%s." % (en, ", " + when if when else ""))


ALARM = Asks(r"(?:telefon(?:umun|daki)? )?alarm(?:im)? (?:saat )?(?:kacta|kaca kurulu|ne zaman|kurulu mu|var mi)",
             r"(?:when(?:'?s| is)|what time is) (?:my |the )?(?:next )?alarm(?: set(?: for)?)?",
             r"(?:is|do i have) (?:my |an )?alarm(?: set)?")


def _cmd_alarm(text, m):
    """Both kinds: the one on his phone, and the calls he wants from Jarvis."""
    now, out = _now(), []
    alarm = where._load()["phone"].get("alarm", [0])[0] if where._load()["on"] else 0
    if alarm > now.timestamp():
        at = _local(alarm)
        out.append(_say("telefonunuzun alarmı %s %s", "the one on your phone goes off %s %s") % (_date(at.date(), now.date(), at), _at(at)))
    for at, i in _pending():
        if i.get("call") and at and phone.WAKE.search(i["text"]):
            out.append(_say("ben sizi %s uyandırıyorum", "I wake you %s") % _when(at, i, now.date()))
    if not out:
        return _say("Kurulu bir alarm görmüyorum efendim.", "I see no alarm, sir.")
    return _say("%s efendim." % words.up(" ve ".join(out[:3])), "%s, sir." % words.up(" and ".join(out[:3])))


# ---------------------------------------------------------------- what he has in mind about him
MINE = Asks(r"aklinda (?:(?:benimle|benle) (?:ilgili )?|hakkimda )?ne(?:ler)? var(?: (?:benimle ilgili|benim hakkimda|hakkimda))?",
            r"benimle ilgili aklinda ne(?:ler)? var", r"what(?:'?s| is| do you have) (?:on|in) (?:your )?mind(?: about me)?",
            r"what do you (?:remember|have in mind) about me")


def _cmd_mine(text, m):
    now = _now()
    today, out = now.date(), []
    for x in sorted(mind._load()["things"], key=lambda x: x["when"] or 9e12):
        if not x["when"] or x["when"] > now.timestamp() - 3 * 3600:
            day = _date(_local(x["when"]).date(), today) + " " if x["when"] else ""
            out.append(day + _plan(x["what"]) if _plan(x["what"]) else _quote(x["what"]))
    out += [_quote(said) for _, said in mind._just_said(now.timestamp())]
    if not out:
        return _say("Şu an aklımda sizin söylediğiniz bir plan yok efendim.", "No plan of yours is on my mind just now, sir.")
    return _say("%s efendim.", "%s, sir.") % words.up(out[0]) + "".join(" %s." % words.up(x) for x in out[1:5])


# ---------------------------------------------------------------- what he has done today
DONE = Asks(r"(?:ben )?bugun (?:ben )?ne(?:ler)? yaptim(?: ben)?", r"what (?:did|have) i (?:do|done)(?: so far)? ?today(?: so far)?",
            r"how was my day",
            r"gunum nasil gecti")


def _cmd_done(text, m):
    """Out of the night, the places, the laptop and the money. What nobody has seen is left out and never called nothing."""
    now = time.time()
    dawn, st, out = _dawn(now), where._load(), []
    got = where.sleep(st, now) if st["on"] else None
    if got and got["to"] > dawn and not where.doubtful(got):
        out.append(_say("%s kalktınız, %s uyumuştunuz" % (_at(_local(got["to"])), _long(got["asleep"])),
                        "You got up %s, after %s of sleep" % (_at(_local(got["to"])), _long(got["asleep"]))))
    here = bool(st["on"] and st["at"]) and now - where._heard(st) <= where.SILENT        # a phone that is silent says nothing of now
    if st["on"] and st["at"]:
        away = [(max(a["to"], dawn), b["since"], [v["name"] for v in mid if v["name"]]) for a, b, mid in _outings(
            [v for v in st["visits"] if v["to"] > dawn] + [dict(st["at"], to=now)])]
        for a, b, names in away[:4]:
            to = " (%s)" % ", ".join(dict.fromkeys(names)) if names else ""
            out.append(_say("%s çıkıp %s eve döndünüz%s" % (_at(_local(a)), _at(_local(b)), to),
                            "You went out %s and were back %s%s" % (_at(_local(a)), _at(_local(b)), to)))
        if here and not away and st["at"]["name"] == "home" and st["at"]["since"] <= dawn + 3600:
            out.append(_say("Evden çıkmadınız", "You have not left home"))
        elif here and st["at"]["name"] != "home":
            out.append(_say("%s dışarıdasınız" % _since(_local(where._left(st))), "You have been out %s" % _since(_local(where._left(st)))))
        steps = st["steps"].get(config.his_day(now), 0)
        if steps >= 300:
            out.append(_say("%d adım attınız", "%d steps") % int(round(steps, -1)))       # (a voice reads "1.260" as it likes)
    day = activity._day(now)
    rows = activity.totals(activity.spans(day)) if activity._load()["on"] and activity.seen(day)[1] else {}
    if sum(rows.values()) >= 600:
        kinds = [k for k, v in rows.items() if v >= 300][:2]
        most = kinds and _list(_say(activity.SAID.get(k) or activity._plain(k), activity._plain(k)) for k in kinds) or ""
        least = any(activity.from_when(day))
        out.append(_say("Laptopta %s%s geçti%s", "%s%s at the laptop%s") % (
            (_say("en az ", "at least ") if least else ""), _long(sum(rows.values())), most and _say(", çoğu %s", ", mostly %s") % most))
    from . import spending
    spent = spending.today()
    if spent:
        out.append(_say("%s harcadınız", "You spent %s") % spending._aloud(spent.replace(" and ", _say(" ve ", " and ")), words.turkish()))
    if len(out) < 2:
        return None                                             # too little for an answer: the model has his words of today as well
    return _say("%s efendim.", "%s, sir.") % out[0] + "".join(" %s." % words.up(x) for x in out[1:])


def _dawn(now):
    from . import life
    return life._dawn(now)


def _outings(rows):
    """[(the visit at home before, the visit at home after, what lay between)]"""
    out, before, mid = [], None, []
    for v in rows:
        if v["name"] == "home":
            if before and (mid or v["since"] - before["to"] > 600):
                out.append((before, v, mid))
            before, mid = v, []
        else:
            mid.append(v)
    return out


def _or_the_model(fn):
    """A drawer that cannot be read is no reason to leave him without an answer: then the model gives it, as it did before."""
    def answer(text, m):
        try:
            return fn(text, m)
        except Exception as e:
            log("known", fn.__name__, "failed:", repr(e)[:150])
            events.record("tool", "known.%s: %s" % (fn.__name__, str(e)[:120]))
            return None
    answer.__name__ = fn.__name__
    return answer


COMMANDS = [(rx, _or_the_model(fn)) for rx, fn in (
    (DAY, _cmd_day), (REMINDERS, _cmd_reminders), (CANCEL, _cmd_cancel), (TASKS, _cmd_tasks), (SHOPPING, _cmd_shopping),
    (EXAMS, _cmd_exams), (SLEEP, _cmd_sleep), (WHERE, _cmd_where), (ALARM, _cmd_alarm), (MINE, _cmd_mine), (DONE, _cmd_done))]
TOOLS = []
RULE = (
    "WHAT COUNTS: HIS LIFE below is read anew for this message. When something said earlier in the talk does not agree with it (a reminder "
    "that is not in it any more, a plan that has changed), it counts and the talk does not. Name no hour, no part of the day and no place "
    "for a plan that does not stand there.")
