"""Small JSON files in jarvis-data, written atomically and guarded by per-file locks."""
import json
import os
import threading

from . import config, events
from .log import log

_locks = {}
_locks_guard = threading.Lock()


def lock(name):
    """The lock for one data file; hold it around read-modify-write sequences."""
    with _locks_guard:
        return _locks.setdefault(name, threading.RLock())


def load(name, default):
    path = config.data_path(name)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError:                            # a damaged file (power cut): starting anew without a word would forget his open copies
        try:
            os.replace(path, path + ".broken")
        except OSError:
            pass
        events.record("file", "%s was damaged and begins anew, what stood in it is gone (the old one is kept as %s.broken)" % (name, name))
        log("storage", name, "damaged, kept as .broken")
        return default


def save(name, data):
    write_text(name, json.dumps(data, ensure_ascii=False))


def append_line(name, text):
    with open(config.data_path(name), "a", encoding="utf-8") as f:
        f.write(text.rstrip("\n") + "\n")


def read_text(name, default=""):
    try:
        with open(config.data_path(name), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return default


def write_text(name, text):
    path = config.data_path(name)
    tmp = "%s.%d.tmp" % (path, threading.get_ident())             # two threads at once must not take each other's file away
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
