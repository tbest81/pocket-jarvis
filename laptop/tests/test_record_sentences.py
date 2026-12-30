"""Reading the sentences for the two transcribers: how the mistakes are counted, and what is switched."""
import contextlib
import io
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.modules.setdefault("sounddevice", types.ModuleType("sounddevice"))

import record_sentences as rs  # noqa: E402

ALL = sum(len(rs.words(t)) for t in rs.SENTENCES)


@pytest.mark.parametrize("want, got, wrong", [
    ("How is our HOME short doing?", "How's our home short doing?", 0), ("How is our HOME short doing?", "How is ARC HOME short doing?", 1),
    ("trade durum", "Trade durum.", 0), ("trade durum", "treat the room", 3), ("Yarın bana hatırlat.", "YARIN bana hatırlat", 0),
    ("Bugün hava nasıl olacak?", "Bugün hava olacak", 1), ("", "", 0), ("", "Thank you.", 2), ("trade durum", "", 2)])
def test_mistakes_are_counted_in_words(want, got, wrong):
    assert rs.mistakes(want, got) == wrong


@pytest.mark.parametrize("gemini, scribe, better", [
    ([(2, 1.5)], [(1, 3.0)], True), ([(1, 1.5)], [(2, 0.5)], False), ([(1, 1.5)], [(1, 1.4)], False), ([(1, 1.5)], [(1, 0.8)], True)])
def test_scribe_must_be_better_not_only_different(gemini, scribe, better):
    assert rs.better({"gemini": gemini, "scribe": scribe}) is better and rs.better({"gemini": gemini}) is False


@pytest.fixture
def run(monkeypatch, tmp_path):
    """One round; hears(engine, sentence) answers for the server. Returns what was printed and what the server was asked."""
    monkeypatch.setattr(rs, "FILE", str(tmp_path / "s.npz"))
    monkeypatch.setattr(rs, "LOG", str(tmp_path / "voice.log"))
    monkeypatch.setattr(rs.server_link, "log", rs.server_link.log)

    def go(hears, yes="e", argv=()):
        asked, said, read, turn = [], [], [], iter(rs.SENTENCES)

        def call(path, payload):
            asked.append((path, payload.get("engine") or payload["audio_b64"]))
            if path == "/stt_use":
                return {"engine": payload["engine"]}
            want = next(turn)
            return {k: hears(k, want) for k in rs.NAMES}
        monkeypatch.setattr(rs.server_link, "server_call", call)
        monkeypatch.setattr(rs, "_record", lambda: read.append(1) or rs.np.full(1600, len(read) / 100, "float32"))
        monkeypatch.setattr("builtins.input", lambda q="": yes if "kullanayım" in q else "")
        monkeypatch.setattr(sys, "argv", ["record_sentences.py", *argv])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rs.main()
        said = out.getvalue()
        return said, asked, len(read)
    go.log = lambda: (tmp_path / "voice.log").read_text("utf-8")
    return go


def test_he_decides_when_scribe_is_better(run):
    def hears(engine, want):
        return {"text": want if engine == "scribe" else want.replace(" our ", " ARC "), "secs": 1.0}
    said, asked, read = run(hears)
    assert "Gemini: %d kelimeden 1 yanlış" % ALL in said and "Scribe: %d kelimeden 0 yanlış" % ALL in said and read == 12
    assert asked[-1] == ("/stt_use", "scribe") and "sentences: Gemini: %d kelimeden 1 yanlış" % ALL in run.log()
    said, asked, _ = run(hears, yes="h")
    assert "Gemini kalıyor" in said and asked[-1][0] == "/stt_try"


def test_without_scribe_gemini_is_measured_all_the_same(run):
    """30 Dec: the key was not allowed to listen, and after one sentence of twelve it was over."""
    said, asked, _ = run(lambda k, want: {"error": "ElevenLabs 401: missing_permissions"} if k == "scribe" else {"text": want, "secs": 1.0})
    assert len(asked) == len(rs.SENTENCES) and said.count("izni yok") == 1 and "Scribe:" not in said
    assert "Gemini: %d kelimeden 0 yanlış, cevap 1.0 saniyede" % ALL in said


def test_when_gemini_misses_one_nothing_is_compared(run):
    said, asked, _ = run(lambda k, want: {"error": "503"} if k == "gemini" and not want else {"text": want, "secs": 1.0})
    assert "her cümleyi yazamadı: 503" in said and "Gemini: %d" % ALL not in said and all(p == "/stt_try" for p, _ in asked)


def test_the_same_recordings_again(run):
    def right(engine, want):
        return {"text": want, "secs": 1.0}
    first = run(right)[1]
    said, asked, read = run(right, argv=["again"])
    assert read == 0 and asked == first and len({a for _, a in asked}) == 12 and "Gemini: %d" % ALL in said


def test_a_server_that_does_not_answer_is_told(run, monkeypatch):
    def gone(engine, want):
        raise OSError("no way through")
    said, asked, _ = run(gone)
    assert "no way through" in said and "kelimeden" not in said


def test_the_way_back(run):
    said, asked, read = run(None, argv=["gemini"])
    assert asked == [("/stt_use", "gemini")] and "Gemini" in said and not read
