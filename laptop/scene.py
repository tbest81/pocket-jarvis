"""What is on the stage of the HUD: which figure the points of light form, which card is lit, the big number and the words, sentence by
sentence, in time with Jarvis's voice. Only decisions here; jarvis_hud.py draws them.

Every sentence is looked at by itself (about), so an answer about several things becomes several scenes without anybody planning it."""
import re
import time

from notices import URGENT

NAMES = {"bitcoin": "BTC", "ethereum": "ETH", "ether": "ETH", "solana": "SOL", "dogecoin": "DOGE", "ripple": "XRP"}
# (topic, what it is recognised by, figure, card); the first that fits counts
TOPICS = [(t, re.compile(rx, re.I), figure, card) for t, rx, figure, card in (
    ("exam", r"\b(?:exams?|mid-?terms?|chapters?|revision|s[ıi]nav\w*|vize\w*)\b", "book", "exam"),
    ("study", r"\b(?:studied|studying|[çc]al[ıi][şs]t[ıi]\w*|ders\w*)\b", "book", "today"),
    ("trade", r"\b(?:trades?|positions?|pnl|equity|unreali[sz]ed|shorts?|longs?|leverage|margin|liquidat\w*|take[- ]profit|stop[- ]loss|"
              r"(?:its|the|your) stop|balance|bingx|i[şs]lem\w*|pozisyon\w*|kâr|k[âa]r(?:da|dan|[ıi]n[ıi]z)|zarar\w*|kald[ıi]ra[çc]\w*|"
              r"teminat\w*|bakiye\w*)\b", "candles", "bingx"),
    ("market", r"\b(?:bitcoin|btc|ethereum|eth|solana|sol|dogecoin|doge|xrp|market|dominance|altcoins?|coins?|crypto|nasdaq|s&p|stocks?|"
               r"piyasa\w*|borsa\w*|hisse\w*|kripto\w*)\b", "candles", "market"),
    ("weather", r"\b(?:weather|rain\w*|snow\w*|sunny|cloud\w*|forecast|umbrella|degrees|celsius|sky|hava|ya[ğg]mur\w*|bulut\w*|"
                r"g[üu]ne[şs]li|[şs]emsiye|derece\w*)\b|°", "cloud", "today"),
    ("mail", r"\b(?:e-?mails?|mails?|inbox|gmail|posta\w*|mailin?\w*)\b", "mail", "today"),
    ("sleep", r"\b(?:slept|sleep\w*|asleep|uyku\w*|uyudu\w*|uyu\w*)\b", "moon", "today"),
    ("break", r"\b(?:coffee|a break|five minutes|kahve\w*|mola\w*)\b", "cup", None),
    ("place", r"\b(?:home since|on your way|arrived|supermarket|directions|map|evdesin\w*|haritada?|yoldas[ıi]n)\b", "city", "today"),
    ("task", r"\b(?:remind\w*|reminders?|tasks?|to-?dos?|appointments?|deadlines?|alarms?|timers?|hat[ıi]rlat\w*|g[öo]rev\w*|randevu\w*)\b",
     "bell", "tasks"),
    ("music", r"\b(?:playing|songs?|music|playlist|spotify|track|[şs]ark[ıi]\w*|m[üu]zi\w*)\b", "note", None),
    ("news", r"\b(?:news|headlines?|according to|reuters|haber\w*)\b", "globe", None))]
CLOCK = re.compile(r"\b(?:it is|it's|the time is|saat)\s+(?:now |[şs]u an )?(\d{1,2})[:.](\d{2})\b", re.I)
DAYS = re.compile(r"\b(\d{1,3})\s*(?:days?|g[üu]n)\b", re.I)
NEXT = re.compile(r"\b(?:next|first|s[ıi]radaki|ilk)\b", re.I)
LONG = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:(h)ours?|(h)\b|(m)in\w*|saat|dakika|dk)", re.I)
WET = re.compile(r"\b(?:rain|drizzl|shower|snow|hail|storm|thunder|ya[ğg]mur|kar(?:l[ıi])?\b|sa[ğg]anak|umbrella|[şs]emsiye)", re.I)
BRIGHT = re.compile(r"\b(?:sunny|sunshine|g[üu]ne[şs]li|(clear|a[çc][ıi]k))\b", re.I)
LATER = re.compile(r"\b(?:tomorrow|yar[ıi]n)\b", re.I)
HEAT = re.compile(r"(-?\d{1,2})(?:[.,]\d)?\s*(?:°|degrees|derece)", re.I)
MARKED = re.compile(r"\d|%|^\W*(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
                    r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|hundred|profit|loss|stop|exam|tomorrow|tonight|iki|üç|dört|beş|altı|yedi|"
                    r"sekiz|dokuz|yirmi|otuz|kırk|elli|yüz|kârda|zararda|sınav\w*|yarın)\W*$", re.I)
UNIT = re.compile(r"^\W*(?:days?|hours?|minutes?|percent|trades?|positions?|dollars?|euros?|degrees|times|weeks?|gün\w*|saat\w*|dakika\w*|"
                  r"dolar\w*|euro\w*|derece\w*|işlem\w*|hafta\w*)\W*$", re.I)
PAGE = 115                      # letters that are shown at once
HOLD = 1.6                      # seconds the last scene stays after the voice
# how restless the ball is in each mood
MOODS = {"idle": .55, "starting": .55, "listening": .8, "thinking": .35, "speaking": .5, "paused": .12, "warn": .75, "rest": .25}


def pages(text):
    """The text in pieces that fit under the figure: sentences, and long ones cut where one breathes."""
    out = []
    for s in re.split(r"(?<=[.!?…])\s+(?=[^\s\d.,;:!?)]|\d+\D)", " ".join(text.split())):
        while len(s) > PAGE:
            cut = max(s.rfind(c, 35, PAGE) for c in (", ", "; ", ": ", " - "))
            cut = cut + 1 if cut > 0 else (s.rfind(" ", 0, PAGE) if " " in s[:PAGE] else PAGE)
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            out.append(s)
    return out


def _coin(text, items):
    """The entry of the first coin the sentence names, if it is among these."""
    have = {str(i.get("symbol", "")).upper().split("-")[0].split("/")[0].replace("USDT", ""): i for i in reversed(items)}
    for w in re.findall(r"[A-Za-z0-9]{2,12}", text):
        if w.lower() in NAMES or w.isupper() or w.istitle() and len(w) > 3:
            got = have.get(NAMES.get(w.lower(), w.upper()))
            if got:
                return got
    return None


def _tone(v):
    return "good" if v >= 0 else "bad"


def about(text, data=None):
    """{"topic", "figure", "text" (in the figure), "card", "number", "tone"} for a sentence; None: there is no figure for it."""
    data = data or {}
    m = CLOCK.search(text)
    if m:
        return {"topic": "time", "figure": "words", "text": "%s:%s" % m.groups(), "card": None, "number": "", "tone": ""}
    positions, market = (data.get("bingx") or {}).get("positions") or [], data.get("market") or []
    for topic, rx, figure, card in TOPICS:
        if not rx.search(text):
            continue
        got = {"topic": topic, "figure": figure, "text": "", "card": card, "number": "", "tone": ""}
        if topic == "market" and _coin(text, positions) and not _coin(text, market):
            topic, got["card"] = "trade", "bingx"                 # a coin he has a trade in
        if topic == "trade" and positions:
            one = _coin(text, positions)
            v = (one.get("pnl_pct") if one else sum(p.get("pnl") or 0 for p in positions)) or 0
            got.update(number="%+.1f%%" % v if one else ("+" if v >= 0 else "-") + "%.2f $" % abs(v), tone=_tone(v))
            got["text"] = "" if v >= 0 else "down"
        elif topic == "market":
            one = _coin(text, market)
            if one and one.get("change_pct") is not None:
                v = one["change_pct"]
                got.update(number="%+.1f%%" % v, tone=_tone(v), text="" if v >= 0 else "down")
        elif topic == "exam":
            exams, said = data.get("exams") or [], DAYS.search(text)      # its own number, the exam it names, or the next one; no guess
            one = next((x for x in exams if any(w.lower() in text.lower() for w in re.findall(r"[^\W\d_]{4,}", x.get("name", ""))
                                                if w.lower() not in ("exam", "sınav", "final"))),
                       exams[0] if exams and (len(exams) == 1 or NEXT.search(text)) else {})
            got["text"] = said.group(1) if said else str(one["days"]) if str(one.get("days", "")).isdigit() else ""
        elif topic in ("study", "sleep") and LONG.search(text):
            m = LONG.search(text)
            got["number"] = "%s %s" % (m.group(1).replace(",", "."), "min" if re.search(r"min|da?k", m.group(0), re.I) else "h")
        elif topic == "weather":
            got["number"] = HEAT.search(text).group(1) + "°" if HEAT.search(text) else ""
            sky, now = BRIGHT.search(text), time.localtime()
            if not WET.search(text):
                night = not 7 <= now.tm_hour < (17 if now.tm_mon in (11, 12, 1, 2) else 20) and not LATER.search(text)
                got["figure"], got["text"] = ("moon" if sky.group(1) and night else "sun", "") if sky else ("cloud", "dry")
        return got
    return None


def lay_out(text, began, seconds):
    """[(word, when it appears, marked)] spread over the time it takes to say them."""
    words = text.split()
    total, at, out = sum(len(w) + 2 for w in words) or 1, 0, []
    for i, w in enumerate(words):
        marked = bool(MARKED.search(w)) or bool(i and out[-1][2] and UNIT.search(w))
        out.append((w, began + .94 * seconds * at / total, marked))
        at += len(w) + 2
    return out


KEYS = ("figure", "text", "card", "number", "tone")


class Stage:
    """tick() is called for every frame; what is to be drawn then stands in figure, text, card, number, tone, words, mood and since."""

    def __init__(self):
        self.lines, self.words, self.since, self.end, self.gone = [], [], 0.0, 0.0, 0.0
        self.asked, self.answer, self.caption, self.ack, self.warned, self.fresh, self.fixed = "", None, None, 0.0, 0.0, False, None
        self.mood = self.ui = "idle"
        self._clear()

    def _clear(self):
        self.figure, self.text, self.card, self.number, self.tone = "ball", "", "", "", ""

    def note(self, line, now):
        """A line of the conversation on this laptop, "You: ..." or "Jarvis: ..."."""
        who, _, text = line.partition(": ")
        if who == "You":
            self.asked, self.answer = text, None
            self.words, self.lines, self.gone = lay_out("“%s”" % text[:PAGE], now, .5), [], 0.0
        elif who == "Jarvis":
            self.answer, self.fresh = (text, now + 1.8), True     # when he does not say it by then, it is only shown

    def alert(self, text, now):
        """Something that needs him: everything turns amber until it has been seen."""
        self.warned = now + 14
        got = about(text) or {}
        self._begin([(now, now + 9, p) for p in pages(text)[:1]], now, dict(got, figure="ball", text=""))
        self.quick = 1.0

    def told(self, text, now):
        """A message that slides in at the top: one with a siren needs him, and with a break the cup of coffee comes onto the stage."""
        if text.startswith(URGENT):
            self.alert(text.lstrip(URGENT + " "), now)
        elif text[:1] in ("☕", "👏") and now >= self.end:
            each = 7.0
            self._begin([(now + i * each, now + (i + 1) * each, p) for i, p in enumerate(pages(text[1:].strip())[:2])], now,
                        {"figure": "cup"})

    def _begin(self, lines, now, got=None):
        self.lines, self.end, self.gone, self.fixed, self.quick = lines, lines[-1][1] if lines else now, 0.0, got, None

    def _say(self, text, began, seconds, now):
        parts = pages(text)
        total, at, lines = sum(len(p) + 8 for p in parts) or 1, began, []
        for p in parts:
            took = seconds * (len(p) + 8) / total
            lines.append((at, at + took, p))
            at += took
        self._begin(lines, now)

    def tick(self, now, state, data=None):
        ui, caption = state.get("ui", "idle"), state.get("caption")
        if caption is not self.caption:
            self.caption = caption
            if caption:
                self.answer = None
                self._say(*caption, now)
        if self.answer and (now >= self.answer[1] or state.get("ack", 0) != self.ack and ui != "speaking"):
            text, self.answer = self.answer[0], None
            self._say(text, now, min(7.0, 1.2 + len(text) / 22), now)
        self.ack = state.get("ack", 0)
        if ui != self.ui:
            if ui == "listening":
                self.lines, self.words, self.warned = [], [], 0.0
            self.ui = ui
        while self.lines and now >= self.lines[0][0]:
            began, until, text = self.lines.pop(0)
            got = self.fixed or about(text, data) or (about(self.asked, data) if self.fresh else None)
            if got:                                               # a sentence without a figure of its own stays with the one before
                self.figure, self.text, self.card, self.number, self.tone = (got.get(k) or "" for k in KEYS)
            elif self.figure == "mind":
                self._clear()
            self.fresh = False
            self.words, self.since, self.end = lay_out(text, began, self.quick or until - began), began, until
        if ui == "listening":
            self._clear()
        elif ui == "thinking" and not self.lines and now > self.end:
            self._clear()
            self.figure = "mind"
        elif not self.lines and not caption and now > self.end + HOLD and ui != "thinking":
            if self.words and not self.gone:
                self.gone = now                                   # the words fade, the light becomes the ball again
            self._clear()
        if self.gone and now > self.gone + .6:
            self.words, self.gone = [], 0.0
        hour = time.localtime(now)
        if ui == "idle" and not self.words and self.figure == "ball" and hour.tm_min % 30 == 0 and hour.tm_sec < 7:
            self.figure, self.text = "words", "%d:%02d" % (hour.tm_hour, hour.tm_min)       # every half hour, without a word
        self.mood = ("warn" if now < self.warned else "rest" if self.figure == "cup" else "speaking" if self.words and ui == "idle"
                     else ui if ui in MOODS else "idle")
