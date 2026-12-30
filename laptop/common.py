"""Shared by the laptop app: settings (from ~/jarvis-data/laptop.env), the log, and the live STATE the HUD draws."""
import os
import time


HOME = os.path.expanduser("~")
DATA = os.path.join(HOME, "jarvis-data")
LOG = os.path.join(DATA, "voice.log")
BOT_URL = "http://127.0.0.1:8765"
API = BOT_URL + "/ask"


def setting(name, default=""):
    """A setting from the environment or ~/jarvis-data/laptop.env (personal values never live in the code)."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(os.path.join(DATA, "laptop.env"), encoding="utf-8-sig") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k.strip() == name and v.strip():
                    return v.strip()
    except FileNotFoundError:
        pass
    return default


SERVER = setting("JARVIS_SERVER")          # e.g. root@203.0.113.10 (the server Jarvis runs on)

STATE = {"ui": "starting", "level": 0.0, "listening": True, "follow": False, "follow_min": 3, "busy": False, "follow_until": 0.0}


def log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, flush=True)     # with the date: voice.log spans many days


BRIDGE = None
TO_SAY = []                                # (text, is it a question): what the server wants him to hear although he did not ask just now


def recent(text):
    if BRIDGE is not None:
        BRIDGE.recent.emit(text)


def bubble(text, secs=None):
    if BRIDGE is not None:
        BRIDGE.bubble.emit(text, secs if secs else min(6.0, max(2.5, len(text) / 30.0)))


SR = 16000
