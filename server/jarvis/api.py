"""The local HTTP API (127.0.0.1:8765) used by the WhatsApp bridge and, through an SSH tunnel, the laptop.

  POST /ask {"text", "via"?} -> {"reply"}  (via: "pc" typed on the laptop, "pc-voice" spoken there, "wa-voice" a voice note,
       "call" said on the phone)
  POST /note {"user", "reply", "via"} -> {}  (something the laptop did without asking: kept in the shared memory)
  GET /status -> HUD data (bingx, market, exams, tasks, talk = the last exchanges on both sides, alerts)
  + every route a skill registers (/tts, /transcribe, /set_voice, /doc ...)
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import brain, config, notify, registry
from .log import log
from .skills import pc

_status = {"t": 0.0, "body": None}
_status_lock = threading.Lock()
STATUS_CACHE = 0.5


def _status_body():
    with _status_lock:
        if _status["body"] is None or time.time() - _status["t"] > STATUS_CACHE:
            data = {}
            for key, fn in list(registry.STATUS.items()) + [("talk", brain.talk), ("alerts", notify.last)]:
                try:
                    data[key] = fn()
                except Exception as e:
                    log("api", "status", key, "failed:", str(e)[:100])
                    data[key] = None
            _status["body"], _status["t"] = json.dumps(data).encode("utf-8"), time.time()
        return _status["body"]


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj=None, body=None):
        body = body if body is not None else json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/status":
            return self._send(200, body=_status_body())
        self._send(404, {"error": "unknown route"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return self._send(400, {"error": "bad JSON"})
        if self.path in ("/ask", "/activity"):
            pc.hears(req.get("hears"))
        if self.path == "/ask":
            return self._send(200, {"reply": brain.ask(req.get("text", ""), via=req.get("via"))})
        if self.path == "/note":
            brain.note(str(req.get("user", "")), str(req.get("reply", "")), req.get("via"))
            return self._send(200, {})
        fn = registry.ROUTES.get("POST " + self.path)
        if fn is None:
            return self._send(404, {"error": "unknown route"})
        try:
            self._send(200, fn(req))
        except Exception as e:
            log("api", self.path, "failed:", repr(e)[:200])
            self._send(200, {"error": str(e)[:300]})

    def log_message(self, *args):
        pass


def serve():
    srv = ThreadingHTTPServer((config.API_HOST, config.API_PORT), Handler)
    log("api", "listening on %s:%d" % (config.API_HOST, config.API_PORT))
    srv.serve_forever()
