"""'Send this to my PC': a file he sends on WhatsApp goes straight to the laptop's Downloads - any type, never
read or summarized by the model - either with that caption or as his next message."""
import base64
import os
import sys
import types as pytypes

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import brain, llm, registry, storage  # noqa: E402
from jarvis.skills import docs, pc  # noqa: E402

PDF = b"%PDF-1.4 private lab results"


class NoModel:
    """Fails the test if the model is asked anything."""
    def generate_content(self, **k):
        raise AssertionError("the model must not see this file")


@pytest.fixture
def laptop():
    registry.load()
    got = []

    def fake_raw(path, body=None, timeout=25):
        got.append((path, body))
        return {"reply": "saved to Downloads as " + body["name"]}

    saved = pc._pc_raw, llm._client
    pc._pc_raw = fake_raw
    llm._client = pytypes.SimpleNamespace(models=NoModel())
    storage.save(docs.LAST, None)
    docs.close()
    yield got
    pc._pc_raw, llm._client = saved
    storage.save(docs.LAST, None)
    docs.close()


def send(data, name, mime, caption=""):
    return docs._route_doc({"data_b64": base64.b64encode(data).decode(), "name": name, "mime": mime,
                            "caption": caption})["reply"]


@pytest.mark.parametrize("caption", ["Jarvis send this to my pc", "save it on my laptop", "bunu pc'ye gönder",
                                     "bilgisayarıma kaydet", "laptopa at"])
def test_caption_sends_straight_to_the_pc_without_the_model(laptop, caption):
    reply = send(PDF, "17.12.2026.pdf", "application/pdf", caption)
    assert reply == "Done, sir: saved to Downloads as 17.12.2026.pdf on your PC."
    path, body = laptop[0]
    assert path == "/save" and base64.b64decode(body["b64"]) == PDF


def test_any_file_type_can_go_to_the_pc(laptop):
    assert send(b"PK\x03\x04 word", "cv.docx", "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document", "send this to my pc").startswith("Done, sir")


def test_send_it_as_the_next_message(laptop):
    send(b"PK zip", "notes.zip", "application/zip")              # not readable: just kept
    assert brain.ask("send this to my pc", store=False).startswith("Done, sir")
    assert laptop[-1][1]["name"] == "notes.zip"
    assert brain.ask("Bunu bilgisayara gönder", store=False).startswith("Done, sir")


def test_without_a_recent_file_it_is_an_ordinary_message(laptop):
    llm._client = pytypes.SimpleNamespace(models=pytypes.SimpleNamespace(
        generate_content=lambda **k: pytypes.SimpleNamespace(text="Which file, sir?", function_calls=None,
                                                              candidates=[])))
    assert brain.ask("send this to my pc", store=False) == "Which file, sir?"
    assert laptop == []


def test_other_captions_are_not_pc_transfers():
    for c in ("summarize this", "send the summary to Ali", "take a screenshot of my pc", "what is on page 2?",
              "is this on my exam?"):
        assert not docs.TO_PC.search(c), c


def test_pc_offline_is_said_plainly(laptop):
    def offline(*a, **k):
        raise ConnectionError(pc.OFFLINE)

    pc._pc_raw = offline
    assert send(PDF, "a.pdf", "application/pdf", "send this to my pc") == pc.OFFLINE


def test_file_contents_never_go_into_the_log():
    assert pc._short({"name": "a.pdf", "b64": "x" * 5000}) == {"name": "a.pdf", "b64": "<5000 chars>"}


def test_the_laptop_gets_alerts_without_whatsapp_stars(monkeypatch, tmp_path):
    import json
    from jarvis import config, notify
    (tmp_path / "pc_token.txt").write_text("t")
    monkeypatch.setattr(config, "SECRETS", str(tmp_path))
    sent = []
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda req, timeout: sent.append(json.loads(req.data)["text"]) or 1 / 0)
    notify.to_pc("🏁 *INJ SHORT kapatıldı*\n💰 +3 USDT").join(5)
    notify.to_pc("**Ders** 3*4=12 ve 5*2").join(5)
    assert sent == ["🏁 INJ SHORT kapatıldı\n💰 +3 USDT", "Ders 3*4=12 ve 5*2"]
