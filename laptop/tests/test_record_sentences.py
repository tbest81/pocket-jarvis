"""Reading the sentences for the two transcribers: how the mistakes are counted, and what is switched."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import record_sentences as rs  # noqa: E402


@pytest.mark.parametrize("want, got, wrong", [
    ("How is our HOME short doing?", "How's our home short doing?", 0), ("How is our HOME short doing?", "How is ARC HOME short doing?", 1),
    ("trade durum", "Trade durum.", 0), ("trade durum", "treat the room", 3), ("Yarın bana hatırlat.", "YARIN bana hatırlat", 0),
    ("Bugün hava nasıl olacak?", "Bugün hava olacak", 1), ("", "", 0), ("", "Thank you.", 2), ("trade durum", "", 2)])
def test_mistakes_are_counted_in_words(want, got, wrong):
    assert rs.mistakes(want, got) == wrong


@pytest.mark.parametrize("gemini, scribe, better", [
    ([(2, 1.5)], [(1, 3.0)], True), ([(1, 1.5)], [(2, 0.5)], False), ([(1, 1.5)], [(1, 1.4)], False), ([(1, 1.5)], [(1, 0.8)], True)])
def test_scribe_must_be_better_not_only_different(gemini, scribe, better):
    assert rs.verdict({"gemini": gemini, "scribe": scribe})[1] is better


@pytest.fixture
def run(monkeypatch):
    """One round; hears(engine, sentence) answers for the server. Returns what was printed and what the server was asked."""
    def go(hears, yes="e", argv=()):
        asked, said, turn = [], [], iter(rs.SENTENCES)

        def call(path, payload):
            asked.append((path, payload.get("engine")))
            if path == "/stt_use":
                return {"engine": payload["engine"]}
            want = next(turn)
            return {k: hears(k, want) for k in rs.NAMES}
        monkeypatch.setattr(rs.server_link, "server_call", call)
        monkeypatch.setattr(rs, "_record", lambda: rs.np.zeros(1600, "float32"))
        monkeypatch.setattr(rs, "log", lambda *a: None)
        monkeypatch.setattr("builtins.input", lambda q="": yes if "kullanayım" in q else "")
        monkeypatch.setattr("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a))))
        monkeypatch.setattr(sys, "argv", ["record_sentences.py", *argv])
        rs.main()
        return "\n".join(said), asked
    return go


def test_he_decides_when_scribe_is_better(run):
    def hears(engine, want):
        return {"text": want if engine == "scribe" else want.replace(" our ", " ARC "), "secs": 1.0}
    said, asked = run(hears)
    assert "Gemini: 1 yanlış kelime" in said and "Scribe: 0 yanlış kelime" in said and asked[-1] == ("/stt_use", "scribe")
    assert "Gemini kalıyor" in run(hears, yes="h")[0] and run(hears, yes="h")[1][-1][0] == "/stt_try"


def test_nothing_is_switched_when_scribe_cannot_listen(run):
    said, asked = run(lambda k, want: {"error": "ElevenLabs 401: missing_permissions"} if k == "scribe" else {"text": want, "secs": 1.0})
    assert "401" in said and "Claude'a at" in said and len(asked) == 1
    said, asked = run(lambda k, want: {"error": "503"} if k == "gemini" else {"text": want, "secs": 1.0})
    assert "eksik" in said and all(p == "/stt_try" for p, _ in asked)


def test_the_way_back(run):
    said, asked = run(None, argv=["gemini"])
    assert asked == [("/stt_use", "gemini")] and "Gemini" in said
