"""Paths, settings and secrets locations. Everything configurable lives here."""
import datetime
import os
import re
from zoneinfo import ZoneInfo

HOME = os.environ.get("JARVIS_HOME", "/home/jarvis")
DATA = os.environ.get("JARVIS_DATA", os.path.join(HOME, "jarvis-data"))
SECRETS = os.environ.get("JARVIS_SECRETS", os.path.join(HOME, "secrets"))
os.makedirs(DATA, exist_ok=True)


def _load_env():
    """KEY=VALUE lines from jarvis-data/.env (e.g. GEMINI_API_KEY) become environment variables."""
    try:
        with open(os.path.join(DATA, ".env"), encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
    except FileNotFoundError:
        pass


_load_env()

# Personal settings live in DATA/.env (or the environment), never in the code:
#   JARVIS_OWNER_NAME, JARVIS_CITY, JARVIS_TZ, JARVIS_BILL_DAY (day of month for a server-invoice reminder, 0 = off)
#   and JARVIS_BILL_NOTE (what that reminder says)
TZ = ZoneInfo(os.environ.get("JARVIS_TZ", "UTC"))
OWNER_NAME = os.environ.get("JARVIS_OWNER_NAME", "the user")
CITY = os.environ.get("JARVIS_CITY", "London")
BILL_DAY = int(os.environ.get("JARVIS_BILL_DAY", "0") or 0)
# the address an outside watcher (healthchecks.io) gave us; it mails him when our signal stops. Empty = off
HEARTBEAT_URL = os.environ.get("JARVIS_HEARTBEAT_URL", "").strip().rstrip("/")
BILL_NOTE = os.environ.get("JARVIS_BILL_NOTE", "the server invoice is due soon.")


def _traders(text):
    """"Name=word;Name=word" -> {"Name": "word"}: whose trades are copied, and the word their names and accounts contain."""
    pairs = [p.split("=", 1) for p in str(text or "").split(";") if "=" in p]
    return {n.strip()[:20]: w.strip().lower() for n, w in pairs if n.strip() and re.fullmatch(r"[\w.-]{3,30}", w.strip())}


# JARVIS_TRADERS=Alfa=alfa;Beta=beta  - the first one is copied, the others are only reported. Real names stay out of the code
TRADERS = _traders(os.environ.get("JARVIS_TRADERS"))
TRADERS_SET = bool(TRADERS)
TRADERS = TRADERS or {"Alfa": "alfa", "Beta": "beta"}

# How he is addressed in Turkish: "sir" as in English (13 Nov: in every reply, like in the films), or JARVIS_TITLE_TR=efendim
TITLE_TR = "efendim" if os.environ.get("JARVIS_TITLE_TR", "sir").strip().lower() == "efendim" else "sir"
URGENT = "\U0001F6A8 "   # leads every message that needs him now: money moved, a position hit stop/liquidation,
                          # a price alert; quiet news, reminders and digests never carry it


def today_text():
    """e.g. "Friday 18 December 2026" in his time zone; put next to web and news results."""
    import datetime
    return datetime.datetime.now(TZ).strftime("%A %d %B %Y")

# Gemini model chains: the first that answers wins.
# The fast chain ends with a bigger model as a third racer for moments when both lite models are slow.
FAST_MODELS = [os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"), "gemini-3.1-flash-lite", "gemini-3.5-flash"]
STRONG_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash"]

FAST_DEADLINE = 45        # seconds for a normal answer incl. tool calls (PC file transfer can take ~30 s)
MODEL_WAIT = 25           # seconds one model step may take (all models raced); then give up honestly instead of 45 s
QUOTA_REST = 10 * 60      # a model whose quota of the day is used up is skipped for this long (that of a minute: as long as Google says)
PATIENCE = 40             # seconds: so long a question he typed waits for the limit of a minute, rather than "ask me again"; spoken 5
STRONG_REST = 15 * 60     # after the strong chain stalls, deep questions use the fast chain for this long
CHAT_HEDGE = 1.5          # an answer or a transcription he waits for: a healthy lite model needs 0.6-1.2 s; after this the next joins
SPOKEN_HEDGE = 1.2        # a deep question asked aloud, not about the market: he stands there, so the fast models join soon (with 2.5, on
                          # 2 Jan, the strong one never was the first and every such question took 3 to 6 seconds)
DEEP_HEDGE = 4.0          # deep questions: strong models get 4 s each before the next joins (fast ones join at 8 s)
HISTORY_MESSAGES = 24     # chat messages sent as context (12 exchanges)

API_HOST, API_PORT = "127.0.0.1", 8765          # bot API (laptop reaches it through an SSH tunnel)
WHATSAPP_PUSH = "http://127.0.0.1:8767"         # WhatsApp bridge push endpoint


def secret_path(name):
    return os.path.join(SECRETS, name)


def data_path(name):
    return os.path.join(DATA, name)

DAY_BEGINS = 5            # o'clock: he goes to bed at three, and what he does until then still belongs to the day before


def his_day(t):
    """The date of the day he would say it was."""
    return (datetime.datetime.fromtimestamp(t, TZ) - datetime.timedelta(hours=DAY_BEGINS)).date().isoformat()
