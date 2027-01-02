"""Answering one message: direct commands, history, model choice, and honesty checks.

Flow for every message (WhatsApp text, voice transcript or laptop voice):
  1. Direct commands (memory?, usage?, close doc ...) are answered without a model.
  2. Deep questions (strategy, money, long messages) try the strong models first, with a deadline;
     if they stall, the fast models answer and the strong ones rest for a while.
  3. The answer is checked: if it claims an action ("alert set", "sent to your PC") or gives live data
     without the matching tool having run, it is retried once; if it still cheats, the user gets an
     honest "I could not do that" instead.
"""
import datetime
import json
import os
import re
import threading
import time

from . import claims, config, events, llm, memory, prompt, registry, spoken, storage
from .log import log

HIST = "history.json"
ARCHIVE = "archive.jsonl"
_strong_rest_until = [0.0]


class _Current(threading.local):
    """The message being answered, per request thread (tools that need his own words read it). Separate per
    thread so a WhatsApp message and a laptop question arriving together never see each other's words."""

    def __init__(self):
        self.text = ""

    def get(self, key, default=None):
        return getattr(self, key, default)

    def __setitem__(self, key, value):
        setattr(self, key, value)


CURRENT = _Current()

DEEP = re.compile(
    r"\b(?:strateg\w*|plan(?:s|ning)?|(?<!mathematical )analy[sz]\w*(?! "
    r"(?:\d|exams?|tests?|finals?|lectures?|topics?|slides?)\b)|compar\w*|pros and cons|trade-?offs?|should i(?! "
    r"(?:(?:take|bring) (?:an?|my) |(?:wear|eat|cook|sleep|wake|get up|go)\b))|"
    r"what would you do|which (?:one )?is better|worth it|recommend\w*|advi[cs]e|explain why|"
    r"why (?:does|did|is|are|would)|how (?:should|can) (?:i|we)|think (?:about|through|it)|decid\w*|"
    r"invest\w*|portfolio|risk|budget|long[- ]term|solve\w*|çöz\w*|strateji|analiz (?:et|yap)\w*|(?:piyasa|market|teknik|btc|coin) "
    r"analiz\w*|karşılaştır|sence|düşün\w*|tavsiye|yatırım\w*)\b",
    re.I)
SIMPLE = re.compile(r"^\W*(?:remind|set|cancel|open|play|close|what(?:'s| is) the (?:weather|time|price)|hi|hello|"
                    r"hey|thanks?)\b", re.I)

# Questions about the market and his money are worth waiting for: the strong models get their time, aloud as well (he set it so)
MARKET = re.compile(
    r"\b(?:market\w*|borsa\w*|piyasa\w*|bist\w*|nasdaq|stocks?|hisse(?!d|t)\w*|crypto\w*|kripto\w*|(?:alt)?coin\w*|btc\w*|bitcoin\w*|eth|"
    r"ethereum\w*|trad(?:e|es|ing)|positions?|pozisyon\w*|i[şs]lem\w*|invest\w*|yat[ıi]r[ıi]m\w*|portf\w*|leverage|kald[ıi]ra[çc]\w*|"
    r"faiz\w*|dolar\w*|alt[ıi]n\w*|gold|economy|ekonomi\w*|money|"
    r"para(?!gra|l?lel|[şs][üu]t|met|no|bol|chut|dox)\w*|budget|b[üu]t[çc]e\w*)\b", re.I)

# ... and "market" is also the shop he buys his milk in
GROCERY = re.compile(r"\b(?:nearest|closest) (?:super ?)?market\b|\bi(?:'m| am| was) (?:at|in) the (?:super ?)?market\b|\bsuper ?market\w*|"
                     r"\bmarket(?:e|te\w*|ten)\b|\ben yak[ıi]n market\w*", re.I)

HONEST_FAIL = "I am sorry, sir, I could not actually do that just now. Please ask me again in a moment."
HONEST_FAIL_TR = "Kusura bakmayın, sir, bunu şu an yapamadım. Birazdan tekrar söyler misiniz?"
BRAIN_DOWN = "Forgive me, sir, Google is not answering me just now. Ask me again in a minute."
BRAIN_DOWN_TR = "Kusura bakmayın, sir, Google şu an bana cevap vermiyor. Bir dakika sonra tekrar sorun."
TOO_FAST = "That was quicker than Google lets me think, sir. Give me %d seconds and ask again."
TOO_FAST_TR = "Google'ın izin verdiğinden hızlı gittik, sir. %d saniye sonra tekrar yazar mısınız?"
# In the history such an answer must not pass for a deed. 2 Jan: "wake me at nine" got none, and later he heard of "the call you asked for".
_UNDONE = tuple(x.split("%")[0].split(", sir")[0] for x in (HONEST_FAIL, HONEST_FAIL_TR, BRAIN_DOWN, TOO_FAST, TOO_FAST_TR))
NOTHING_DONE = " (You did not get to this: nothing was set, added or looked up.)"


def needs_thinking(text):
    t = (text or "").strip()
    if not t or t.startswith("(document:"):
        return False
    if SIMPLE.match(t) and len(t.split()) < 12:
        return False
    return bool(DEEP.search(t)) or len(t.split()) >= 22


# ---------------------------------------------------------------- history
def _history():
    return storage.load(HIST, [])


def _remember(user_text, reply, via=None):
    try:
        with storage.lock(HIST):
            h = _history()
            h += [["user", user_text], ["model", reply]]
            storage.save(HIST, h[-60:])
        storage.append_line(ARCHIVE, json.dumps({"t": datetime.datetime.now(config.TZ).isoformat(),
                                                 "u": user_text, "a": reply, "via": via or "wa"}, ensure_ascii=False))
    except OSError as e:                          # a full disk must not take the answer away: it may be that of "trade kapat"
        log("brain", "not remembered:", repr(e)[:120])


def note(user_text, reply, via=None):
    """Something he said that was answered without ask() (a music command on the laptop, a photo): kept in the same memory."""
    if user_text.strip() and reply.strip():
        _remember(user_text.strip()[:1000], reply.strip()[:2000], via)


def said_by_himself(text):
    """He wrote this unasked (see manners.py). It goes to the end of the last thing he said, so that an answer to it is understood."""
    with storage.lock(HIST):
        h = _history()
        if h and h[-1][0] == "model":
            h[-1][1] = "%s\n\n%s" % (h[-1][1], text.strip())
            storage.save(HIST, h)


_talk = {"at": None, "rows": []}


def talk(n=10):
    """The last exchanges wherever he said them, for the laptop window (part of GET /status, asked every second)."""
    path = config.data_path(ARCHIVE)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return []
    if _talk["at"] != (path, st.st_mtime_ns, st.st_size):
        with open(path, "rb") as f:
            f.seek(max(0, st.st_size - 100000))
            lines = f.read().decode("utf-8", "replace").splitlines()[-n:]
        rows = []
        for line in lines:
            try:
                d = json.loads(line)
                rows.append({"t": datetime.datetime.fromisoformat(d["t"]).timestamp(), "via": d.get("via", ""),
                             "u": d["u"][:200], "a": d["a"][:400] + ("…" if len(d["a"]) > 400 else "")})
            except (ValueError, KeyError, TypeError):
                continue                        # the first line may be cut in the middle
        _talk.update(at=(path, st.st_mtime_ns, st.st_size), rows=rows)
    return _talk["rows"]


def _contents(text, doc_part=None):
    rows = _history()
    said = {i for i, (role, t) in enumerate(rows) if role == "model" and _ONLY_SAID.search(t)}
    recent = [r for i, r in enumerate(rows) if i not in said and i + 1 not in said][-(config.HISTORY_MESSAGES - 1):]
    while recent and recent[0][0] == "model":
        recent.pop(0)
    contents = [llm.content(r, t + NOTHING_DONE if r == "model" and t.startswith(_UNDONE) else t) for r, t in recent]
    contents.append(llm.content("user", text))
    if doc_part is not None:
        contents[-1].parts.insert(0, doc_part)
    return contents


# ---------------------------------------------------------------- honesty checks
_I_DID = re.compile(r"\bI(?:'ve)?\b|^\W*(?:done|all set)\b", re.I)
# The skills' claims are English. In Turkish "kurdum", "sildim" need some tool behind them; "yazdım" may be the text itself and "kuruldu"
# history, so they are not among them. Nor is "not aldım": what he says in passing is kept without a tool (mind.py), and where it is about a
# task or a payment, claims.did wants the right one.
_YAPTIM = re.compile(r"\b(?:kurdum|ayarlad[ıi]m|ekledim|kaydettim|sildim|iptal ettim|g[öo]nderdim|a[çc]t[ıi]m|kapatt[ıi]m|ba[şs]latt[ıi]m|"
                     r"durdurdum|olu[şs]turdum|i[şs]aretledim|hat[ıi]rlataca[ğg][ıi]m|"
                     r"t[ıi]klad[ıi]m|de[ğg]i[şs]tirdim|tamamlad[ıi]m|d[üu]zeltti[mk]|d[üu]zeltildi|g[üu]ncelledi[mk]|"
                     r"g[üu]ncellendi)\b|\bi(?:['’]ve| have)? (?:just )?(?:corrected|fixed|updated|changed|adjusted) "
                     r"(?:it|that|the|your)\b", re.I)
# The same without an "I": "Tamam, iptal edildi, sir." Only in answer to an order, for a match or a train may be cancelled as well.
_IT_IS_DONE = re.compile(
    r"\b(?:iptal edil|silin|kald[ıi]r[ıi]l|kurul|eklen|ayarlan|kaydedil|g[öo]nderil|kapat[ıi]l|a[çc][ıi]l|durdurul|ba[şs]lat[ıi]l|"
    r"olu[şs]turul|not edil|hallol|halledil|tamamlan)(?:d[ıiuü]|m[ıiuü][şs]t[ıiuü]r)\b|\bart[ıi]k yok\b|^\W*all (?:set|done)\b|"
    r"\b(?:it|that|this|they|all|reminders?|alarms?|tasks?|alerts?|one|ones|everything|milk|list)(?:['’]s| is| are| has been| have been) "
    r"(?:now |all |already )?(?:cancel+ed|removed|deleted|added|set|sent|saved|gone|off|closed|opened|done|scheduled|noted)\b", re.I)
_AN_ORDER = re.compile(
    r"\b(?:iptal et\w*|sil(?:sene|er)?|kald[ıi]r(?:sana|[ıi]r)?|kur(?:sana|ar)?|ekle(?:sene|r)?|ayarla(?:sana|r)?|kaydet\w*|g[öo]nder\w*|"
    r"kapat(?:sana|[ıi]r)?|a[çc](?:sana|ar)?|durdur(?:sana|ur)?|ba[şs]lat(?:sana|[ıi]r)?|uyand[ıi]r(?:sana|[ıi]r)?|hat[ıi]rlat(?:sana|[ıi]r)?|"
    r"cancel|delete|remove|add|set|remind|wake|send|close|open|stop|start|save|(?:call|ring) me)\b", re.I)
# ... but when he asked for it to be written down, it has to be
_KEPT = re.compile(r"\b(?:not (?:ald[ıi]m|ettim)|akl[ıi]mda tutaca[ğg][ıi]m|"
                   r"i(?:['’]ve| have)? (?:just )?(?:noted|written|made a note))\b", re.I)
_NOTED = re.compile(r"\bnot (?:ald[ıi]m|ettim)\b|\bnoted\b|\bwritten (?:it |that )?down\b", re.I)
_TO_KEEP = re.compile(r"\bnot (?:al|et|d[üu][şs])\w*|\b(?:kaydet|yaz)\b|\bnote (?:this|that|it|down)|"
                      r"\bwrite (?:this|that|it) down|\bmake a note", re.I)
# "I will let you know when it is done" with nothing started: he would wait for ever. ("... when he opens a trade" is true, though.)
_LATER = re.compile(r"\bI(?:'m| am) on it\b|^\W*on it\b|\bI(?:'ll| will) (?:let you know|tell you|report back|get back to you) "
                    r"(?:when|once|as soon as) (?:it is|it'?s|I(?:'m| am|'ve| have)) (?:done|finished|ready|found)\b|"
                    r"\bbitince (?:sana )?(?:haber ver|s[öo]yle|bildir)\w*", re.I)
# "Hemen yapıyorum, sir" and nothing was started (30 Dec, 16:18): a short answer that only says he is at it, to a message that asks for
# something to be done. ("Yes, I am checking them" to a question about what he does is none.)
_AT_IT = re.compile(
    r"\b(?:yap|a[çc]|ar|bul|bak|halled|ba[şs]l|ba[şs]lat|kontrol ed|g[öo]nder|g[öo]ster|kapat|[çc]al|kur|ekl|sil|getir|gir|gid|oynat|"
    r"se[çc]|ilgilen|kar[şs][ıi]la[şs]t[ıi]r|durdur|yaz|ok|tar|incel|haz[ıi]rl|d[üu]zelt|ayarl|kayded|yoll|den)"
    r"(?:[ıiuü]yorum|[ae]ca[ğg][ıi]m)\b|"
    r"^\W*(?:(?:of course|certainly|sure|very well|as you wish|yes|okay|alright|sir)\W+)*(?:on it|right away|at once|immediately|"
    r"one moment|just a (?:moment|second)|doing (?:it|that|so)|let me (?:open|find|look|search|check|do|get|see)|opening|searching|looking|"
    r"checking|starting|closing|playing|pausing|sending|finding|getting|i(?:['’]m| am) (?:doing|opening|searching|looking|checking|"
    r"starting|sending|working|finding|getting|going to)|i(?:['’]ll| will) (?:do|open|search|look|find|check|start|send|get|play|close|"
    r"take care|see to))\b|^\W*(?:hemen|derhal|tabii(?: ki)?|elbette|olur|peki)(?:\W+(?:hemen|sir|efendim))*\W*$", re.I)
_ASKS_TO = re.compile(
    r"\b(?:open|find|search|look (?:for|up)|play|close|send|set|show|go to|check|get|start|stop|pause|write|add|delete|remove|compare|buy|"
    r"a[çc]\w*|bul\w*|ara|arat\w*|arar|[çc]al|[çc]alar|kapat\w*|g[öo]nder\w*|g[öo]ster\w*|kur|kurar|sil|siler|ekle\w*|oynat\w*|git|gir|"
    r"gider|girer|bak|bakar|yap|yapar|yapsana|se[çc]\w*|kar[şs][ıi]la[şs]t[ıi]r\w*|durdur\w*|getir\w*|yaz|yazar)\b", re.I)
_ASKS_WHAT = re.compile(r"^\W*(?:(?:hey|jarvis|so|and|but|ok|okay)\W+)*(?:are|do|does|did|is|was|were|have|has|had|why|what\w*|how|when|"
                        r"who|which|where)\b|yor ?mu|\b(?:neden|niye|nas[ıi]l)\b", re.I)


_A_QUESTION = re.compile(r"\?\s*$|\b(?:ne|neler|neyim|ka[çc]\w*|hangi\w*|kim|nerede\w*|var m[ıi])\b|what(?:'s| is)|"
                         r"^\W*(?:good morning|g[üu]nayd[ıi]n|i'?m back|ben geldim|geldim|selam|naber|hi|hello)\b", re.I)
_A_REQUEST = re.compile(r"\b(?:can|could|will|would) you\b|\bplease\b|\bl[üu]tfen\b|\w+[ae]?[ıiuü]?r m[ıiuü]s[ıiuü]n",
        re.I)     # "can you wake me?"
_BARE = re.compile(r"^\W*(?:(?:very well|certainly|of course|tamam|sir)\W+)*(?:added|opened|cancel+ed|removed|deleted|sent|saved|set|"
                   r"closed|booked|scheduled|paused|resumed|muted|unmuted|played|locked|corrected|fixed|updated|changed|adjusted)(?: "
                   r"it)?(?: now)?\W*(?:sir)?\W*$", re.I)


def asks_what(text):
    """A question about what is, not something to be done."""
    return bool(_ASKS_WHAT.search(text))


# What he is told at once when a job begins, and his yes: said by code. In the history it looks like an answer without a tool, and the
# model copies it.
_ONLY_SAID = re.compile(r"^\W*(?:on it|bak[ıi]yorum|hemen(?: yap[ıi]yorum)?|right away|very well|tamam)\W+sir\W*$", re.I)
# A tool that did nothing says FAILED. 30 Dec: "get off full screen" was no command of the laptop, and he heard "Exiting full screen now".
# Any "not", "sorry" or question in the answer will do; only one without a doubt in it is held back.
_ADMITS = re.compile(r"\b(?:not|cannot|never|nothing|no|none|unable|fail\w*|unfortunately|sorry|afraid|offline|unreachable|error|problem|"
                     r"missing|yours\w*|de[ğg]il|yok|maalesef|malesef|[üu]zg[üu]n\w*|hata\w*|sorun\w*|kapal[ıi]|kendin|sende)\b|n['’]t\b|\?|"
                     r"\w{2,}m[aeıiuü](?:d[ıi]|yor|z\b|y[ıi]|m[ıi][şs])\w*", re.I)
_I_SEE = re.compile(r"\bI(?:'m| am)? (?:can |do )?(?:see|seeing|read|reading|notice|looking|think|believe|would|suggest)\b", re.I)


def _violation(question, reply, called):
    """(kind, reason) if this answer cannot be trusted, else None.
    kind "claim": the reply says something was done, but no matching tool ran -> must never reach him.
    kind "live":  a live-data question answered without any tool -> retried once, then accepted
                  (the question may not really need live data, e.g. "how much is 5+5")."""
    called = set(called)
    if called & registry.SHOWS:                   # what is on his screen may well be "set" or "playing": only what Jarvis did counts
        reply = " ".join(s for s in re.split(r"(?<=[.!?])\s+|\n+", reply) if _I_DID.search(s) and not _I_SEE.search(s))
    asked = (asks_what(question) or bool(_A_QUESTION.search(question))) and not _A_REQUEST.search(question)
    for rx, tools in registry.CLAIMS:
        if asked and getattr(rx, "state", False):
            continue
        if rx.search(reply) and not (called & tools):
            return "claim", "claims an action without calling " + "/".join(sorted(tools)) if tools else (
                "says you changed how you work, which nothing in this chat can do")
    for rx, tools in registry.MUST:
        if rx.search(question) and not called & tools:
            return "claim", "does not do what has to be done here: call " + " or ".join(sorted(tools))
    if not called - registry.READS and any(_YAPTIM.search(s) and not claims.LONG_AGO.search(s) for s in claims.sentences(reply)):
        return "claim", "says in Turkish that something was done, without calling a tool that does it"
    if not called - registry.READS and not asked and _AN_ORDER.search(question) and any(
            _IT_IS_DONE.search(s) and not claims.LONG_AGO.search(s) and not re.search(r"\b1\d{3}\b", s) for s in claims.sentences(reply)):
        return "claim", "says that what he ordered is done, without calling a tool that does it"
    if not called - registry.READS and _KEPT.search(reply):
        if _TO_KEEP.search(question) or memory.ASKED.search(question):
            return "claim", "says that it was written down, without calling a tool that does it"
        if _NOTED.search(reply):          # he cannot know that it was not done: once more, and then that sentence goes out (answer)
            return "live", "says that it was noted, without a tool: call the one for it, or answer without saying so"
    if not called:
        if _BARE.search(reply):
            return "claim", "says that it is done, but no tool was called, so nothing happened"
        if _LATER.search(reply):
            return "claim", "promises to do something later, without calling any tool"
        if len(reply.split()) <= 12 and _AT_IT.search(reply) and _ASKS_TO.search(question) and not asks_what(question):
            return "claim", "says that you are doing it, but no tool was called, so nothing happens"
        for rx in registry.LIVE:
            if rx.search(question):
                return "live", "live-data question answered without any tool"
    return None


def _hides_a_failure(res):
    """"Cancelled, sir." when cancel_reminder found nothing to cancel, also when a list was looked up besides."""
    acts = set(res.called) - registry.READS
    if (res.failed or acts and not acts & res.did) and not _ADMITS.search(res.text):
        return "claim", "sounds as if it was done, but the tool said FAILED: nothing was done"
    return None


SPOKEN_WAIT = 12          # seconds: who stands there with the phone at his ear is told after this long that it does not work (1 Jan: 25)


def _generate(contents, deep, spoken_to=False):
    """llm.Result for these contents. Deep questions race the strong models first, with the fast models
    joining later as backups; if a fast model ends up answering, the strong ones rest for a while.
    spoken_to: he stands there and waits, so the fast models join after the first strong one (not for the MARKET)."""
    system, step = prompt.build(registry.rules()), SPOKEN_WAIT if spoken_to else None
    patience = config.PATIENCE if CURRENT.get("via") is None else 5
    if deep and time.time() >= _strong_rest_until[0]:
        # two strong models first, then the fast ones join: a stalled strong chain costs at most ~8 s, spoken ~4 s
        fast = [m for m in llm.quick(config.FAST_MODELS) if m not in config.STRONG_MODELS]
        first = 1 if spoken_to else 2             # (30 Dec: "what's your opinion?" was answered after ten seconds)
        chain = config.STRONG_MODELS[:first] + fast + config.STRONG_MODELS[first:]
        res = llm.run(contents, models=chain, deadline_s=config.FAST_DEADLINE, system=system, tools=registry.TOOLS,
                      hedge_after=config.SPOKEN_HEDGE if spoken_to else config.DEEP_HEDGE, step_s=step, patience=patience)
        if res.model not in config.STRONG_MODELS and not spoken_to:
            _strong_rest_until[0] = time.time() + config.STRONG_REST
            log("brain", "strong models too slow (%s answered); strong rest %d min" % (res.model, config.STRONG_REST // 60))
        return res
    return llm.run(contents, models=llm.quick(config.FAST_MODELS), deadline_s=config.FAST_DEADLINE,
                   system=system, tools=registry.TOOLS, hedge_after=config.CHAT_HEDGE, step_s=step, patience=patience)


# 24 Dec: spoken to on the laptop, the model said "we are talking on WhatsApp": both send the same /ask
PC_NOTE = (
    "(Channel: he is talking to you by voice on his laptop right now, not on WhatsApp. Your answer is read aloud there and shown on the "
    "laptop screen; keep it short and speakable. Ask back only when you need the answer to do what he wants: a question keeps the "
    "microphone open, and he has to answer before he is rid of you. What he said was written down by a machine and may hold a misheard "
    "word, above all a name, a coin or a Turkish word: take it as he must have meant it and do not mention it; if it makes no sense at "
    "all, ask him in one short sentence what he meant.)")
TYPED_NOTE = ("(Channel: he is typing to you in the Jarvis window on his laptop right now, not on WhatsApp. Your answer is "
              "shown in that small window; keep it short.)")


CALL_NOTE = ("(Channel: he is on the phone with you right now and hears your answer; he sees nothing. Talk as one does on the phone: "
             "one to three short sentences, the thing he asked for first, no list, no link, no symbols, and numbers rounded unless he "
             "wants them exactly. Something long belongs on WhatsApp: say the point of it here. What he said was written down by a "
             "machine and may hold a misheard word: take it as he must have meant it. When it is no sensible request or answer after what "
             "you two said just before, do not build on it and do not explain yourself: say only that you did not catch it, like \"Sorry, "
             "sir, once more?\" or \"Anlayamadım efendim, bir daha?\".)")
TWO_NOTE = ("(Two machines wrote down what he said, and they do not agree. The other one has: \"%s\". Take the one that makes sense after "
            "what you two said just before, answer in its language, and do not mention this.)")
AHEAD_NOTE = ("(Read just now with %s, so do not call it again. It is only for the case that he means this:\n%s)")
# 2 Jan: "Sinema keyfi iyi gelecektir, sir; umarım güzel bir film seçmişsinizdir." Nobody speaks like that.
IN_TURKISH = (
    "(His message is in Turkish, so answer in Turkish, even when the messages before it are in English. Speak it, do not write it: short "
    "sentences, the words one says at a table, no semicolon, no dash, no -ecektir, no -mektedir, no \"keyfi\", \"toplam\", \"ortalık "
    "sakin\", no compliment and no wish at the end. Rather \"Soğuk, sir. Atkı alın.\" than \"Hava soğuk olacaktır.\")")
IN_ENGLISH = ("(His message is in English, so answer in English, even when the messages before it are in Turkish. Only headlines from "
              "Turkey stay as they are.)")
_PLAIN = str.maketrans("ıİöÖüÜçÇşŞğĞ", "iIoOuUcCsSgG")               # he often types without the Turkish letters
_TR = set("bir bi bu su ve ne neden niye nasil nasilsin kac kim nerede var yok mi mu misin musun de da icin cok ben sen bana sana beni "
          "seni benim senin bunu sunu simdi bugun yarin dun ama yani kanka evet hayir tamam lutfen tesekkurler tesekkur sagol merhaba "
          "selam naber gunaydin iyi hava saat sonra kadar lazim ac kapat goster yap soyle oku yaz acikla anlat tikla hangi olur olsun oldu "
          "ile daha gibi sey bak abi knk suan suanki okmu dimi yada zaten artik kendi hicbir hicbisi hersey buyur al napiyon napiyorsun "
          "noldu nolur ise uzun kisa karda zararda acik kapali degil bulundu buldum actim bul ara gir gel peki eski yeni kur sil hadi "
          "gonder getir durdur baslat bitti gitti geldi aldi verdi dedi kesti kaldi nedir nerde nereye nereden aferin iptal bozuk soru sor "
          "listeye ekle temizle yapma etme olma atma yazma arama olunca haber ver sessiz geri dur devam yarim aksam sabah gece "
          "miyim muyum miyiz muyuz midir mudur miydi muydu efendim".split())
_TR_END = re.compile(r"\w{2,}(?:larim|lerim|[iu]yor\w*|[iu]yo[mn]|mak|mek|misin|imda|imde|dim|dum|(?<!c)tim|(?<=[st])tum|"
                     r"madi|medi|acak|ecek|[iu]n[iu]z|"
                     r"[dt][ae]y[iu]m|[iu]c[ae]m|[lrnpt]c[ae]k)$|"
                     r"\w{2,}'(?:[ae]|y[aeiu]|[dt][ae](?:n|ki)?|n?[iu]n?|y?l[ae]|n[ae])$")              # "Amazon'a", "Spotify'da"
_EN = set("the is are am was what what's how who why when where which do does did you your my me i i'm it to of on in for and can could "
          "would should please open close show tell this that there have has now today about with any play a an not no yes thanks thank "
          "hello next price more see know think want need help good great sorry they we our from if then them these those her his just got "
          "out buy bought add remind make give take find let be been will going after before finished speak until "
          "cancel all every tomorrow tonight yesterday reminder reminders task tasks exam exams list".split())


def _signs(text):
    """How many of its words are surely Turkish, and how many English. (A title or a name in the other language does not decide.)"""
    words = re.findall(r"[\w']+", (text or "").replace("’", "'"))
    plain = [w.translate(_PLAIN).lower() for w in words]
    turkish = sum(bool(re.search("[ığşİĞŞöüçÖÜÇ]", w)) or p in _TR or bool(_TR_END.search(p)) for w, p in zip(words, plain))
    return turkish, sum(p in _EN or bool(re.search(r"\w'(?:s|m|re|ve|ll|t|d)$", p)) for p in plain)


def in_turkish(text):
    turkish, english = _signs(text)
    return turkish > english


def language(text, spoken=False):
    """"tr", "en", or None when it cannot be told. Aloud it is English unless it is Turkish (354 of his 394 sentences up to 30 Dec)."""
    turkish, english = _signs(text)
    return "tr" if turkish > english else "en" if english > turkish or spoken and not turkish else None


OTHER = re.compile(r"translat|[çc]evir|turkish|t[üu]rk[çc]e|english|[iİı]ngilizce|\bmail|news|haber|lyrics|draft|headline", re.I)


def in_language(want, reply, text=""):
    """The reply in the language he spoke. 30 Dec: "What are my trades now?" was answered in Turkish because the talk before it was.
    When the note in the prompt does not help, the finished answer is put into the right language; nothing is looked up or done again."""
    turkish, english = _signs(re.sub(r"[“\"][^”\"]*[”\"]", " ", reply))          # the title of a video may be in any language
    long = len(re.findall(r"\w+", reply)) > 4
    wrong = (turkish > english and (turkish > 2 or long and not english) if want == "en" else
             english > turkish and (english > 3 or long and not turkish) if want == "tr" else False)
    if not wrong or OTHER.search(text):
        return reply
    ask = ("Say this in %s, with the same meaning, names and numbers unchanged, no longer than it is. He is addressed as \"sir\". "
           "Answer only with it:\n%s" % ("English" if want == "en" else "Turkish", reply))
    try:
        said = llm.text_of(llm.call([ask], models=llm.quick(config.FAST_MODELS), deadline_s=8, hedge_after=config.CHAT_HEDGE))
    except (llm.LLMUnavailable, llm.LLMBadRequest):
        said = ""
    log("brain", "answered in the wrong language, put into", want, "" if said else "(that failed)")
    return said or reply


LIFE = re.compile(
    r"\bwhat (?:did|have) i (?:do|done)\b|\bhow (?:was|is) my (?:day|week)\b|\bwhat(?:'s| is| do i have) (?:on |up |ahead )?(?:for )?"
    r"(?:me )?(?:today|tomorrow|tonight|this week)\b|\bwhat (?:should|can) i do\b|"
    r"\b(?:bug[üu]n|d[üu]n|yar[ıi]n|bu hafta|bu ak[şs]am)\b.{0,25}"
    r"\b(?:ne (?:yapt[ıi]m|var|yapay[ıi]m|yapsam|yapaca[ğg][ıi]m)|nas[ıi]l ge[çc]ti|plan\w*)\b|"
    r"\bg[üu]n[üu]m nas[ıi]l|\bne yapay[ıi]m\b|\bne yapsam\b", re.I)
_SIR = re.compile(r",?[ \t]+(?:sir|efendim)\b(?=\s*[.,!?;:…)]|\s*$)", re.I | re.M)


def _plain(reply, text=""):
    """The small ticks of a machine that no instruction drives out of the small models."""
    if len(reply) > 900 or OTHER.search(text):
        return reply
    from . import words
    reply = words.natural(reply)
    reply = re.sub(r"\b(you|it|is|are|am|\w+['’](?:s|re|m)) currently\b", r"\1", reply, flags=re.I)
    return _one_sir(reply, text)


def _one_sir(reply, text=""):
    """"Certainly, sir. ... with that message, sir.": once is polite, twice is a machine."""
    hits = list(_SIR.finditer(reply))
    if len(hits) < 2 or len(reply) > 900 or OTHER.search(text):                  # (a letter he is drafting may hold some of its own)
        return reply
    for m in reversed(hits[1:]):
        reply = reply[:m.start()] + reply[m.end():]
    return reply


def answer(text, doc_part=None, deep=None, via=None):
    """The model's checked reply to text (no history saved). via: where he said it, see spoken.py."""
    if deep is None:
        deep = needs_thinking(text) or bool(LIFE.search(text))        # his day takes a model that can put two things together
    contents = _contents(text, doc_part)
    want = language(text, via in spoken.SPOKEN)
    other = spoken.other_reading(text) if via == "call" else None
    if other:
        contents[-1].parts.append(llm.part_text(TWO_NOTE % other))
        want = want if language(other, True) == want else None
    if want:
        contents[-1].parts.append(llm.part_text(IN_TURKISH if want == "tr" else IN_ENGLISH))
    note = {"pc": TYPED_NOTE, "pc-voice": PC_NOTE, "call": CALL_NOTE}.get(via)
    if note:
        contents[-1].parts.append(llm.part_text(note))
    contents[-1].parts.extend(llm.part_text(x) for x in registry.notes())
    ahead = registry.ahead(text)
    for name, said in ahead:
        contents[-1].parts.extend([llm.part_text(AHEAD_NOTE % (name, said))] if isinstance(said, str) else said)
    hurry = via in ("pc-voice", "call") and not MARKET.search(GROCERY.sub(" ", text))
    res = _generate(contents, deep, hurry)
    reply, called = res.text, [name for name, _ in ahead] + res.called
    problem = _violation(text, reply, called) or _hides_a_failure(res)
    if problem is None:
        return _plain(in_language(want, reply, text), text) or "I have nothing to say, sir."
    why = problem[1]
    log("brain", "untrustworthy answer (%s), retrying once: %r" % (why, reply[:120]))
    note = ("\n\n(Your previous draft was rejected because it %s. Call the right tool now, or say plainly "
            "that you cannot.)" % why)
    contents[-1].parts.append(llm.part_text(note))
    try:
        res2 = _generate(contents, deep, hurry)
    except (llm.LLMUnavailable, llm.LLMBadRequest):
        return HONEST_FAIL_TR if in_turkish(text) else HONEST_FAIL
    reply2, called2 = res2.text, called + res2.called
    problem2 = _violation(text, reply2, called2) or _hides_a_failure(res2)
    if reply2 and (problem2 is None or problem2[0] == "live"):
        if problem2 and _NOTED.search(reply2):
            reply2 = " ".join(s for s in claims.sentences(reply2) if not _NOTED.search(s)) or (
                "Anladım, sir." if in_turkish(text) else "I see, sir.")
        return _plain(in_language(want, reply2, text), text)
    begun = None if res.called + res2.called else registry.instead(text)
    log("brain", "still claims an action without a tool after retry -> " + ("begun by code" if begun else "honest failure"))
    return begun or (HONEST_FAIL_TR if in_turkish(text) else HONEST_FAIL)


# "Jarvis, trade dur" is the command, and so is "hemen trade kapat HOME": until 30 Dec both went to the model, and nothing was done
NAME = re.compile(r"^\W*(?:(?:hey|hi|ok|okay)\W+)?jarvis\s*[,:;.!-]*\s+(?=\w)", re.I)              # ("Jarvis'le uğraşıyorum" is none)
BEFORE_TRADE = re.compile(r"^\W*(?:(?:hey|hadi|ok|okay|tamam|l[üu]tfen|please|kanka|abi|hemen|acil|[şs]imdi|sen|bi|bir)\W+){1,4}"
                          r"(?=trades?\W)", re.I)


def ask(text, store=True, doc_part=None, via=None):
    """Full handling of one user message. Never raises; always returns something to say."""
    from . import words
    reply = _ask(text, store, doc_part, via)
    try:
        return reply if OTHER.search(text or "") else words.title(reply)           # (a letter in Turkish may hold a word of its own)
    except Exception as e:
        log("brain", "left as it was:", repr(e)[:100])
        return reply


def _ask(text, store, doc_part, via):
    text = (text or "").strip()
    if not text:
        return "I did not catch that, sir."
    text = spoken.steady(text) if via in spoken.SPOKEN else text
    CURRENT["text"], CURRENT["via"] = text, via
    said, text = text, BEFORE_TRADE.sub("", NAME.sub("", text))
    try:
        text, reply = spoken.before(text, via)  # money is never moved on a spoken sentence alone
    except Exception as e:                      # then a spoken one must not go on unasked; a typed one can
        log("brain", "not checked whether it is a spoken command:", repr(e)[:200])
        events.record("bug", "spoken commands: " + repr(e)[:150])
        reply = "Something went wrong on my side, sir. Please type it." if via in spoken.SPOKEN else None
    if reply:
        if store:
            _remember(said, reply, via)
        return reply
    for rx, handler in registry.COMMANDS:
        m = rx.search(text)
        if m:
            try:
                reply = handler(text, m)
            except Exception as e:     # e.g. BingX does not answer: he must hear that, not silence
                log("brain", "command failed:", repr(e)[:200])
                events.record("tool", "%s: %s" % (getattr(handler, "__name__", "command"), str(e)[:120]))
                reply = "Bu komut şu an çalışmadı (%s). Biraz sonra tekrar yaz." % str(e)[:100]
            if reply is None:          # the command does not apply right now (e.g. "send" with no draft)
                continue
            if store:
                _remember(said, reply, via)
            return reply
    deep = None
    for prefix in ("think:", "deep:", "detail:"):
        if text.lower().startswith(prefix):
            text, deep = text[len(prefix):].strip(), True
    if doc_part is None:
        doc_part = _doc_part()
    CURRENT["text"] = text
    t0 = time.monotonic()
    try:
        reply = answer(text, doc_part, deep, via)
        events.ok("model")
    except llm.LLMUnavailable as e:
        log("brain", "no model answered:", e)
        events.record("model", str(e))
        secs = int(-(-e.again // 5) * 5)                                       # in round numbers
        reply = (TOO_FAST_TR if in_turkish(text) else TOO_FAST) % secs if secs else BRAIN_DOWN_TR if in_turkish(text) else BRAIN_DOWN
    except llm.LLMBadRequest:
        reply = "Something in my set-up is broken (the request was rejected), sir. I have logged it."
    except Exception as e:
        log("brain", "error:", repr(e)[:300])
        events.record("bug", "answering crashed: " + repr(e)[:150])
        reply = "Something went wrong on my side, sir: " + str(e)[:150]
    log("ask", "%.1fs %r" % (time.monotonic() - t0, text[:60]))
    if store:
        _remember(text, reply, via)
    return reply


def _doc_part():
    for mod in registry.skills:
        fn = getattr(mod, "current_doc_part", None)
        if fn:
            return fn()
    return None


# ---------------------------------------------------------------- core commands (memory)
def _cmd_memory(text, m):
    items = memory.lines()
    return "\n".join("%d. %s" % (i + 1, l) for i, l in enumerate(items)) or "Nothing saved yet, sir."


def _cmd_forget(text, m):
    removed = memory.remove(int(m.group(1)))
    return ("Forgot: " + removed) if removed else "There is no memory with that number, sir."


def _cmd_forget_all(text, m):
    memory.clear()
    return "Memory cleared, sir."


def _cmd_remember(text, m):
    memory.add(m.group(1))
    return "Noted. I will remember that, sir."


def _cmd_time(text, m):
    now = datetime.datetime.now(config.TZ)
    return "It is %d:%s, sir." % (now.hour % 12 or 12, now.strftime("%M %p"))


# The clock is read by code: on 29 Dec at 15:53 the model said "3:56 PM".
_TIME = re.compile(r"^\W*(?:(?:hey|ok(?:ay)?|so|and|please|jarvis|can you|could you|do you|tell me|know)\W+)*"
                   r"(?:what(?:'?s| is) the time|what time is it|what time it is|the time|saat ka[çc](?: oldu)?)"
                   r"(?:\W+(?:now|right now|please|jarvis|sir|[şs]imdi))*\W*$", re.I)

CORE_COMMANDS = [
    (_TIME, _cmd_time),
    (re.compile(r"^\s*(?:memory|hafıza|hafiza)\s*\?\s*$", re.I), _cmd_memory),
    (re.compile(r"^\s*forget\s+(\d+)\s*$", re.I), _cmd_forget),
    (re.compile(r"^\s*(?:forget everything|hepsini unut)\s*$", re.I), _cmd_forget_all),
    (re.compile(r"^\s*(?:remember|hatırla|hatirla)\s*:\s*(.+)$", re.I | re.S), _cmd_remember),
]
