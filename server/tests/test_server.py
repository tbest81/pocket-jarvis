"""Start the whole server offline (fake Gemini, no network) and check wiring, schemas and endpoints."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import types as pytypes
import urllib.request

os.environ["JARVIS_DATA"] = tempfile.mkdtemp()
os.environ["JARVIS_SECRETS"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google.genai import types  # noqa: E402

from jarvis import api, config, llm, registry  # noqa: E402

with socket.create_server(("127.0.0.1", 0)) as free:              # any free port: two test runs at once must not talk to each other
    config.API_PORT = free.getsockname()[1]
API = "http://127.0.0.1:%d" % config.API_PORT
registry.load()


class FakeModels:
    def generate_content(self, model, contents, config=None):
        return pytypes.SimpleNamespace(text="Fine, sir.", automatic_function_calling_history=[])


llm._client = pytypes.SimpleNamespace(models=FakeModels())
threading.Thread(target=api.serve, daemon=True).start()
time.sleep(0.5)


def post(path, body):
    llm._client = pytypes.SimpleNamespace(models=FakeModels())
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def test_all_skills_load():
    names = [m.__name__.split(".")[-1] for m in registry.skills]
    assert names == registry.ORDER, names


def test_tool_names_unique_and_schemas_valid():
    seen = set()
    for fn in registry.TOOLS:
        assert fn.__name__ not in seen
        seen.add(fn.__name__)
        assert (fn.__doc__ or "").strip(), fn.__name__ + " has no description"
        types.FunctionDeclaration.from_callable(client=pytypes.SimpleNamespace(vertexai=False), callable=fn)
    assert len(seen) >= 30


def test_prompt_has_every_rule_once():
    from jarvis import prompt
    p = prompt.build(registry.RULES)
    for rule in registry.RULES:
        assert p.count(rule) == 1
    assert "Slack" not in p and "usually unavailable" not in p


def test_routes_registered():
    for r in ("POST /tts", "POST /transcribe", "POST /set_voice", "POST /doc", "POST /activity"):
        assert r in registry.ROUTES


def test_ask_endpoint_and_commands():
    assert post("/ask", {"text": "hello"})["reply"] == "Fine, sir."
    assert "Nothing saved" in post("/ask", {"text": "memory?"})["reply"]
    assert post("/ask", {"text": "close doc"})["reply"] == "Document closed, sir."
    from jarvis import storage
    from jarvis.skills import activity, pc
    for path, who in (("/ask", "him"), ("/activity", "everybody")):                    # whose "hey jarvis" wakes the laptop
        activity._change(lambda s: s.update(on=False))
        post(path, {"text": "memory?", "spans": [], "hears": who})
        assert storage.load(pc.HEARS, {})["who"] == who
    activity._change(lambda s: s.update(on=True))
    assert post("/ask", {"text": "remember: likes tea"})["reply"].startswith("Noted")
    assert "likes tea" in post("/ask", {"text": "memory?"})["reply"]
    assert post("/ask", {"text": "forget 1"})["reply"].startswith("Forgot")


def test_status_endpoint_shape():
    d = json.loads(urllib.request.urlopen(API + "/status", timeout=10).read())
    assert set(d) == {"bingx", "market", "exams", "tasks", "talk", "alerts", "today", "curve", "lines", "on_call", "welcome"}


def test_what_the_laptop_did_by_itself_is_noted():
    assert post("/note", {"user": "play jazz", "reply": "Playing jazz.", "via": "pc"}) == {}
    api._status["body"] = None
    d = json.loads(urllib.request.urlopen(API + "/status", timeout=10).read())
    assert (d["talk"][-1]["u"], d["talk"][-1]["a"], d["talk"][-1]["via"]) == ("play jazz", "Playing jazz.", "pc")


def test_unknown_route():
    try:
        post("/nope", {})
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 404


def test_set_voice_validation():
    assert "error" in post("/set_voice", {"voice": "rm -rf"})
    assert post("/set_voice", {"voice": "ryan"})["voice"] == "edge:en-GB-RyanNeural"
