"""What Jarvis says when a small thing is done. A model that has just set a reminder says "I've set a reminder for you with that message";
a man says "Nine o'clock, sir". So for the everyday things the words are written here, and the tool gives them back as the whole answer
(llm.Answer): it is said at once, without asking the model a second time, and it can only say what was really done.

Only for a short message that asks for one thing. "Remind me at nine and tell me the weather" goes on as before."""
import datetime
import random
import re

from . import brain, config, llm

MORE = re.compile(r"[,;?\n]|\b(?:and|also|then|plus|both|all|every\w*|but|ve|bir de|bide|hem|sonra da|"
                  r"ayr[ıi]ca|ama|hepsi\w*|ikisi\w*|her)\b", re.I)
DAYS_TR = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
MONTHS_TR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
SMALL = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
# he corrects what he said a moment ago: "yok 10 olsun", "no, make it ten", "12 değil 10 euroydu"
_OTHERWISE = re.compile(r"\b(?:de[ğg]il|yerine|de[ğg]i[şs]tir\w*|[çc]ek|[çc]eksene|[çc]ekildi|al[ıi]nd[ıi]|ertele\w*|asl[ıi]nda|ya "
                        r"da|yanl[ıi][şs]|pardon|"
                        r"instead|rather|make (?:it|that)|changed?|moved?|postpone\w*|push|actually|sorry|meant|wrong|not \d+)\b|"
                        r"^\W*(?:yok|hay[ıi]r|no)\b", re.I)
_RATHER = re.compile(r"\bolsun\W*$|^\W*(?:or|then)\b", re.I)                      # "10 olsun": only when that is all he says
_TOO = re.compile(r"\b(?:bi(?:r)? ?de|bide|ayr[ıi]ca|hem|daha|garanti|yedek|also|too|as well|another|second|both|one more|and)\b", re.I)


def changed(text):
    """Does he correct what he said a moment ago? When in doubt, no: to lose an alarm is worse than to hear two."""
    if _TOO.search(text):
        return False
    return bool(_OTHERWISE.search(text)) or len(text.split()) <= 4 and bool(_RATHER.search(text))


_last = [""]


def turkish():
    from .skills import manners
    said = brain.language(brain.CURRENT.get("text", "") or "", brain.CURRENT.get("via") in ("pc-voice", "call"))
    return said == "tr" if said else manners.in_turkish()


def simple():
    """Does his message ask for this one thing and nothing else?"""
    text = brain.CURRENT.get("text", "") or ""
    return bool(text) and len(text.split()) <= 14 and not MORE.search(text)


def one_of(in_turkish, in_english):
    """One of some answers in his language, not the same twice in a row."""
    some = in_turkish if turkish() else in_english
    _last[0] = random.choice([x for x in some if x != _last[0]] or some)
    return _last[0]


def done(tool_says, in_turkish, in_english):
    """The answer for him; or what the tool says, for the model, when he wants more than this."""
    return llm.Answer(one_of(in_turkish, in_english)) if simple() else tool_says


def de(clock):
    """"09:30" -> "09:30'da": the ending goes with the last number that is spoken."""
    h, m = (int(x) for x in clock.split(":"))
    n = m or h
    end = {0: "da", 1: "de", 2: "de", 3: "te", 4: "te", 5: "te", 6: "da", 7: "de", 8: "de", 9: "da"}[n % 10] if n % 10 or not n else {
        1: "da", 2: "de", 3: "da", 4: "ta", 5: "de"}[n // 10]
    return "%s'%s" % (clock, end)


def minutes(n, tr):
    n = int(round(n))
    if tr:
        return "%d dakika" % n if n < 60 or n % 60 else "%d saat" % (n // 60)
    some = lambda k: SMALL[k] if 0 < k < len(SMALL) else str(k)  # noqa: E731
    return "%s minute%s" % (some(n), "" if n == 1 else "s") if n < 60 or n % 60 else "an hour" if n == 60 else "%s hours" % some(n // 60)


def when(dt, now, tr):
    """"in two minutes", "at 21:30", "tomorrow at 9:00", "on Friday 8 January at 9:00", in his language."""
    left, days, clock = (dt - now).total_seconds() / 60, (dt.date() - now.date()).days, dt.strftime("%H:%M")
    if left <= 90:
        return "%s sonra" % minutes(max(1, left), True) if tr else "in %s" % minutes(max(1, left), False)
    at = de(clock) if tr else "at " + clock.lstrip("0") if clock[:2] != "00" else "at " + clock
    if days == 0:
        return "saat " + at if tr else at
    if days == 1:
        night = dt.hour < config.DAY_BEGINS                                     # twelve o'clock tonight is not "tomorrow"
        return ("bu gece " if night else "yarın ") + at if tr else ("tonight " if night else "tomorrow ") + at
    if tr:
        return "%d %s %s %s" % (dt.day, MONTHS_TR[dt.month - 1], DAYS_TR[dt.weekday()], at)
    return "on %s %d %s %s" % (dt.strftime("%A"), dt.day, dt.strftime("%B"), at)


def up(text):
    """A sentence begins with a capital letter, in Turkish too."""
    return {"i": "İ", "ı": "I"}.get(text[:1], text[:1].upper()) + text[1:] if turkish() else text[:1].upper() + text[1:]


def and_(things):
    things = list(things)
    return things[0] if len(things) == 1 else "%s %s %s" % (", ".join(things[:-1]), "ve" if turkish() else "and", things[-1])


def now():
    return datetime.datetime.now(config.TZ)


def title(text):
    """One way to address him in Turkish, whoever wrote the sentence: the code, a small model or another one (config.TITLE_TR)."""
    if config.TITLE_TR == "sir":                                # (who says efendim speaks Turkish, whatever else is in the sentence)
        text = re.sub(r"(^|[.!?\n]\s*)Efendim\b,?\s+(?=\w)", r"\1Sir, ", text)
        return re.sub(r",?[ \t]+efendim\b", ", sir", text, flags=re.I)
    if not brain.in_turkish(text):
        return text
    text = re.sub(r"(^|[.!?\n]\s*)Sir\b,?\s+(?=\w)", r"\1Efendim, ", text)
    return re.sub(r",?[ \t]+sir\b", " efendim", text, flags=re.I)


# ---------------------------------------------------------------- the ticks of a small model
_BEGINS = re.compile(r"^\W*(?:certainly|of course|very well|absolutely|sure(?: thing)?|understood|noted|elbette|tabii(?: ki)?|pek[aâ]l[aâ]|"
                     r"anla[şs][ıi]ld[ıi]|memnuniyetle|with pleasure)(?P<sir>,? (?:sir|efendim))?[.,!:]+\s+(?=\S)", re.I)
_ENDS = re.compile(r"(?<=[.!?])\s+(?:(?:please )?let me know if|is there anything else|if (?:you need|there(?:'s| is)) anything else|"
                   r"(?:just )?(?:tell|ask) me if|feel free|anything else|how else can i|do you need anything else|"
                   r"ba[şs]ka bir (?:iste[ğg]iniz|[şs]ey|arzunuz|konu)|size ba[şs]ka|yard[ıi]mc[ıi] olabilece[ğg]im|ba[şs]ka ne|"
                   r"ihtiyac[ıi]n[ıi]z olursa)[^.!?\n]*[.!?]*\s*$", re.I)
_SIR = re.compile(r"\b(?:sir|efendim)\b", re.I)


_WRITTEN = re.compile(r"(\w[ae]ca[kğ]|\w[ae]ce[kğ])t[ıi]r\b")                      # "iyi gelecektir" is on paper, "iyi gelecek" is said


def _spoken(text):
    """Two sentences instead of a semicolon, a comma instead of a dash: what is said has neither."""
    if len(text) < 400 and text.count(";") == 1:
        a, b = (x.strip() for x in text.split(";"))
        small = {"i": "İ", "ı": "I"} if re.search("[ığşöüç]", text) else {}
        text = a + ". " + (small.get(b[:1], b[:1].upper()) + b[1:] if b else "")
    return _WRITTEN.sub(r"\1", re.sub(r"(?<=\w)\s*—\s*(?=\w)", ", ", text)).strip()


def natural(reply):
    """Without "Certainly, sir." in front and "Let me know if you need anything else" behind."""
    out = _ENDS.sub("", _spoken(reply))
    m = _BEGINS.match(out)
    if m and len(out) - m.end() > 12:
        out = out[m.end():]
        out = out[:1].upper() + out[1:] if out[:1] != "i" else ("I" if not re.search("[ığşöüç]", out) else "İ") + out[1:]
        if m.group("sir") and not _SIR.search(out):
            end = re.search(r"(?<=\w)(?=[.!?](?:\s|$))", out)
            if end:
                out = "%s%s%s" % (out[:end.start()], " efendim" if "efendim" in m.group("sir").lower() else ", sir", out[end.start():])
    return out if out.strip() else reply
