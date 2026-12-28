"""End-to-end test of the WhatsApp side: the real bridge code (bridge/wa_bridge.mjs, run by Node with a fake
WhatsApp socket) talks to the real Jarvis API (fake Gemini, fake voices). Covers text, who may talk to Jarvis,
voice notes, PDFs and photos, /voice, and the push endpoints Jarvis uses to message him."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types as pytypes
from http.server import ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jarvis import api, llm, registry, storage  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = next((p for p in (os.path.join(HERE, "..", "bridge"), os.path.join(HERE, "..", "..", "bridge"))
               if os.path.exists(os.path.join(p, "wa_bridge.mjs"))), None)
NODE = shutil.which("node")


def _user_text_and_media(contents):
    last = contents[-1]
    texts, mimes = [], []
    for p in getattr(last, "parts", None) or []:
        if getattr(p, "text", None):
            texts.append(p.text)
        if getattr(p, "inline_data", None):
            mimes.append(p.inline_data.mime_type)
    return " ".join(texts), mimes


class FakeGemini:
    """Echoes the question so the test can see what reached the model; transcribes 'SAY:<words>' audio."""

    def generate_content(self, model, contents, config=None):
        first = contents[0] if isinstance(contents, list) else None
        if getattr(first, "inline_data", None) and first.inline_data.mime_type.startswith("audio/"):
            data = first.inline_data.data.decode()
            return pytypes.SimpleNamespace(text=data[4:] if data.startswith("SAY:") else "", function_calls=None,
                                           candidates=[])
        text, mimes = _user_text_and_media(contents)
        if "slow" in text:
            time.sleep(0.5)
        reply = "**Echo** " + text + "".join(" [saw %s]" % m for m in mimes)
        if "long answer" in text:
            reply += " " + "This is a long sentence for testing. " * 15
        return pytypes.SimpleNamespace(text=reply, function_calls=None, candidates=[])


def _fake_make(text, v, fmt, strict):
    if "TTSFAIL" in text:
        raise RuntimeError("voice service down")
    return ("AUDIO:" + text).encode(), v


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _node(env_extra, *args):
    tmp = tempfile.mkdtemp()
    shutil.copy(os.path.join(BRIDGE, "wa_bridge.mjs"), tmp)
    shutil.copytree(os.path.join(BRIDGE, "tests", "fake_modules"), os.path.join(tmp, "node_modules"))
    with open(os.path.join(tmp, "config.env"), "w") as f:
        f.write("OWNER_NUMBER=15555550101\nBOT_NUMBER=15555550102\n")
    env = dict(os.environ, WA_DIR=tmp, BRIDGE_FILE=os.path.join(tmp, "wa_bridge.mjs"),
               WA_PUSH_PORT=str(_free_port()), **env_extra)
    return subprocess.run([NODE, os.path.join(BRIDGE, "tests", "driver.mjs"), *args], env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(not NODE or not BRIDGE, reason="node or bridge/ not available")
def test_whatsapp_bridge_end_to_end():
    from jarvis.skills import voice
    registry.load()
    saved = llm._client, voice._make
    llm._client = pytypes.SimpleNamespace(models=FakeGemini())
    voice._make = _fake_make
    ask = api.brain.ask
    api.brain.ask = lambda text, via=None: ask(text, via=via) + (" VIA:%s" % via if "which way" in text else "")
    port = _free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), api.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = _node({"WA_BOT": "http://127.0.0.1:%d" % port})
        print(r.stdout[-6000:], r.stderr[-3000:])
        assert r.returncode == 0, "bridge checks failed:\n" + "\n".join(
            l for l in r.stdout.splitlines() if l.startswith("FAIL")) + r.stderr[-1500:]
        assert r.stdout.count("PASS ") >= 40
        # what Jarvis itself saw
        hist = json.dumps(storage.load("history.json", []))
        assert "stranger" not in hist and "group: hello" not in hist and "unknown lid" not in hist
        assert "hello by voice" in hist                                   # voice question reached the brain
        assert storage.read_text(voice.VOICE_FILE).startswith("eleven:fnYMz3F5gMEDGMWcH1ex")
        assert storage.load("current_doc.json", None) is None             # "close doc" really closed it
    finally:
        srv.shutdown()
        llm._client, voice._make = saved
        api.brain.ask = ask
        storage.write_text(voice.VOICE_FILE, "")


@pytest.mark.skipif(not NODE or not BRIDGE, reason="node or bridge/ not available")
def test_whatsapp_bridge_when_jarvis_is_down():
    r = _node({"WA_BOT": "http://127.0.0.1:%d" % _free_port()}, "offline")
    assert r.returncode == 0, r.stdout + r.stderr
