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


class _SentenceMatcher:
    def __init__(self, objects):
        self.objects = re.compile(r"\b(?:%s)\b" % objects, re.I)

    def search(self, text):
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
            if ACTION.search(sentence) and self.objects.search(sentence) and not REFUSAL.search(sentence):
                return True
        return None


def claim(objects, tools):
    return (_SentenceMatcher(objects), set(tools))


def live(pattern):
    return re.compile(pattern, re.I)
