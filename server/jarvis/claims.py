"""Helpers for skills to describe "the reply says X was done" so the brain can verify a tool really ran.

claim(objects, tools) -> (matcher, tools) for registry.CLAIMS. The matcher fires when ONE sentence both
says something was done (set, created, sent, locked ...) and names one of the objects, and the sentence
is not a refusal ("I could not set ...").
"""
import re

ACTION = re.compile(r"\b(?:set|created|added|scheduled|saved|cancel+ed|removed|deleted|completed|marked|noted|done|"
                    r"sent|send|played|playing|paused|resumed|opened|locked|closed|started|initiated|taken|"
                    r"all set|taken care|active|in place|already|still|clicked|typed|pressed)\b", re.I)
REFUSAL = re.compile(r"\b(?:could ?n[o']t|can ?n[o']t|cannot|unable|not able|did ?n[o']t|failed|no (?:active|pending)|"
                     r"there (?:is|are) no|don'?t have|nothing)\b", re.I)


_VERBS = r"(?:added|put|set|created|saved|noted|removed|deleted|cancel+ed|crossed|marked|ticked|moved|scheduled|booked|cleared)"
JUST_NOW = re.compile(
    r"\bI(?:['’]ve| have)?(?: just| now| also){0,2} %s\b|\b(?:has|have) been (?:now )?%s\b|\bis now (?:on|in|set)\b|"
    r"^\W*(?:(?:done|very well|of course|certainly|sir|okay|ok|alright|all set|consider it)\W+)*%s\b|"
    r"\b(?:ekledi[mk]|eklendi|kaydetti[mk]|kaydedildi|sildi[mk]|silindi|kurdu[mk]|ayarlad[ıi][mk]|ayarland[ıi]|iptal (?:ettim|edildi)|"
    r"not (?:ald[ıi][mk]|etti[mk]|edildi)|i[şs]aretledi[mk]|i[şs]aretlendi|koydu[mk]|[çc][ıi]kard[ıi][mk]|"
    r"olu[şs]turdu[mk])\b" % ((_VERBS,) * 3), re.I)
LONG_AGO = re.compile(r"\b(?:earlier|yesterday|this (?:morning|afternoon)|ago|already|when you|last (?:night|week)|"
                      r"d[üu]n|bu sabah|demin|az [öo]nce|zaten|[öo]nceden|ge[çc]en)\b", re.I)


def sentences(text):
    return re.split(r"(?<=[.!?])\s+|\n+", text or "")


class _SentenceMatcher:
    state = False

    def __init__(self, objects, action=ACTION, unless=REFUSAL):
        self.objects, self.action, self.unless = re.compile(r"\b(?:%s)\b" % objects, re.I), action, unless

    def search(self, text):
        for sentence in sentences(text):
            if self.action.search(sentence) and self.objects.search(sentence) and not self.unless.search(sentence):
                return True
        return None


def claim(objects, tools):
    return (_SentenceMatcher(objects), set(tools))


def state(objects, tools):
    """The same for what stands in every prompt (HIS LIFE: reminders, tasks, exams, the shopping list). Asked about it he may say "your
    alarm is set for nine" without a tool; only when he was told to do something, the tool has to have run."""
    rx, tools = claim(objects, tools)
    rx.state = True
    return rx, tools


def did(objects, tools):
    """"I have added it to your tasks" is a deed of this minute: a tool that only reads the tasks does not make it true (1 Jan)."""
    return (_SentenceMatcher(objects, JUST_NOW, re.compile("%s|%s" % (REFUSAL.pattern, LONG_AGO.pattern), re.I)), set(tools))


def live(pattern):
    return re.compile(pattern, re.I)
