"""Problems noticed while Jarvis runs (tool crashes, rejected model requests, model outages), kept in memory
for the health check. record() never fails and never blocks for long."""
import collections
import threading
import time

_lock = threading.Lock()
_events = collections.deque(maxlen=500)          # (time, kind, text)
_ok = {}                                         # kind -> last time it worked


def record(kind, text):
    with _lock:
        _events.append((time.time(), kind, str(text)[:200]))


def ok(kind):
    with _lock:
        _ok[kind] = time.time()


def last_ok(kind):
    with _lock:
        return _ok.get(kind, 0.0)


def since(seconds, kind=None):
    t = time.time() - seconds
    with _lock:
        return [e for e in _events if e[0] >= t and (kind is None or e[1] == kind)]


def clear():
    with _lock:
        _events.clear()
        _ok.clear()
