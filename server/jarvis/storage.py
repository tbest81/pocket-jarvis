"""Small JSON files in jarvis-data, written atomically and guarded by per-file locks."""
import json
import os
import threading

from . import config

_locks = {}
_locks_guard = threading.Lock()


def lock(name):
    """The lock for one data file; hold it around read-modify-write sequences."""
    with _locks_guard:
        return _locks.setdefault(name, threading.RLock())


def load(name, default):
    try:
        with open(config.data_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


def save(name, data):
    path = config.data_path(name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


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
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
