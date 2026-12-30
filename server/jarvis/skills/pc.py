"""Control his laptop from WhatsApp: commands (music, volume, sites), screenshots, files, lock/sleep/shutdown.

The laptop's Jarvis app keeps a reverse SSH tunnel open, so its small API is reachable here on
127.0.0.1:8768 (only from this server), protected by a shared token. Screenshots and files go to his
WhatsApp through the bridge. Sleep, shutdown, restart and closing apps need his "yes" in the NEXT message:
the check reads his actual words, so the model cannot confirm on its own.
"""
import base64
import json
import re
import time
import urllib.error
import urllib.request

from .. import config, storage
from ..claims import claim
from ..log import log


def _said():
    from .. import brain
    return brain.CURRENT.get("text", "")


PC_URL = "http://127.0.0.1:8768"
TOKEN_FILE = config.secret_path("pc_token.txt")
WA_MEDIA = "http://127.0.0.1:8767/media"
CONFIRM = {"shutdown", "restart", "sleep", "close_app"}
YES = re.compile(r"^\W*(?:yes|yeah|yep|sure|do it|go ahead|confirm(?:ed)?|ok(?:ay)?|evet|tamam|olur|yap)\b", re.I)
OFFLINE = ("FAILED - nothing was done: the PC is not reachable right now (it is off, asleep, offline, or the Jarvis app is closed), "
           "so I cannot do that, sir.")

_pending = {}          # {"action", "target", "t"}


def _short(body):
    """What to write in the log: long values (file contents) are only counted, never written out."""
    return {k: (v if len(str(v)) <= 120 else "<%d chars>" % len(str(v))) for k, v in (body or {}).items()}


def _pc(path, body=None, timeout=25):
    try:
        d = _pc_raw(path, body, timeout)
        log("pc", path, _short(body), "->", str(d.get("reply", "ok"))[:120])
        return d
    except Exception as e:
        log("pc", path, _short(body), "-> FAILED", str(e)[:150])
        raise


def save_to_pc(name, data):
    """Put a file he sent on WhatsApp into the laptop's Downloads folder (not a tool: used by the docs commands)."""
    try:
        d = _pc("/save", {"name": name, "b64": base64.b64encode(data).decode("ascii")}, timeout=110)   # below the WhatsApp bridge's 120 s
        return "Done, sir: %s on your PC." % d.get("reply", "saved to Downloads")
    except ConnectionError:
        return OFFLINE
    except Exception as e:
        return "FAILED - could not save it on the PC: %s" % str(e)[:120]


def _pc_raw(path, body=None, timeout=25):
    tok = open(TOKEN_FILE, encoding="utf-8").read().strip()
    req = urllib.request.Request(PC_URL + path, data=json.dumps(body or {}).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "X-Token": tok})
    try:
        d = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise RuntimeError("the PC rejected the token (pc_token.txt differs)")
        raise
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        raise ConnectionError(OFFLINE)
    if d.get("error"):
        raise RuntimeError(d["error"])
    return d


def _wa_media(kind, b64, caption="", filename="", mimetype=""):
    body = json.dumps({"kind": kind, "b64": b64, "caption": caption, "filename": filename,
                       "mimetype": mimetype}).encode("utf-8")
    req = urllib.request.Request(WA_MEDIA, data=body, method="POST", headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=60).read()


def pc_command(command: str) -> str:
    """Run a command on the user's laptop: play music on Spotify, pause/resume/next song, set the volume,
    open a website or app, play or search something on YouTube, "wake up" workspace.
    Use when the user asks for something to happen ON THE PC / computer / laptop.

    Args:
        command: the command in plain English as the laptop understands it, e.g. "play Get Lucky Daft Punk",
                 "pause", "volume 40", "open youtube", "open youtube lofi beats",
                 "play the newest video of MKBHD in full screen" (the newest of that channel, not of a search), "wake up".
    """
    try:
        said = _pc("/cmd", {"text": command}, timeout=40).get("reply", "")
        if said.startswith("That is not a PC command"):
            return ("FAILED - nothing was done: the laptop has no command “%s”. For something on its screen there are click_on_screen "
                    "and do_in_browser." % command[:80])
        return "PC: " + said
    except ConnectionError as e:
        return str(e)
    except Exception as e:
        return "FAILED - nothing was done: " + str(e)[:200]


def pc_screenshot() -> str:
    """Take a screenshot of the user's laptop screen and send it to them on WhatsApp."""
    try:
        d = _pc("/screenshot")
        _wa_media("image", d["jpg_b64"], caption="Your screen, sir.")
        return "Screenshot taken and sent to WhatsApp."
    except ConnectionError as e:
        return str(e)
    except Exception as e:
        return "Screenshot failed: " + str(e)[:200]


def pc_send_file(name: str) -> str:
    """Find a file on the user's laptop (Desktop, Downloads or Documents) by name and send it to them on
    WhatsApp. Files up to 15 MB.

    Args:
        name: the file name or part of it, e.g. "analysis notes" or "cv.pdf".
    """
    try:
        d = _pc("/file", {"name": name}, timeout=60)
        kind = "image" if d["mime"].startswith("image/") else "document"
        _wa_media(kind, d["b64"], filename=d["name"], mimetype=d["mime"])
        return "Sent " + d["name"] + " to WhatsApp."
    except ConnectionError as e:
        return str(e)
    except Exception as e:
        return "Could not send the file: " + str(e)[:200]


def pc_power(action: str, target: str = "") -> str:
    """Lock, sleep, shut down or restart the user's laptop, cancel a pending shutdown, or close an app.

    lock and cancel happen at once. sleep, shutdown, restart and close_app ALWAYS need the user's
    confirmation: the first call only registers the request and tells you to ask; call it again with the
    same arguments only after the user replied yes in their next message.

    Args:
        action: one of "lock", "sleep", "shutdown", "restart", "cancel", "close_app".
        target: for close_app, the app's process name, e.g. "chrome", "spotify", "discord".
    """
    action = (action or "").strip().lower()
    target = (target or "").strip()
    if action not in CONFIRM | {"lock", "cancel"}:
        return "Unknown action. Use lock, sleep, shutdown, restart, cancel or close_app."
    if action in CONFIRM:
        p = _pending
        same = p.get("action") == action and p.get("target", "").lower() == target.lower()
        confirmed = same and time.time() - p.get("t", 0) < 180 and YES.match(_said())
        if not confirmed:
            _pending.clear()
            _pending.update({"action": action, "target": target, "t": time.time()})
            what = {"shutdown": "shut down the PC", "restart": "restart the PC", "sleep": "put the PC to sleep",
                    "close_app": "close " + (target or "that app") + " on the PC"}[action]
            return ("CONFIRMATION NEEDED: nothing was done yet. Ask the user exactly: 'Shall I " + what +
                    ", sir? (yes/no)' and do not call pc_power again unless their next message says yes.")
        _pending.clear()
    try:
        return "PC: " + _pc("/power", {"action": action, "target": target}).get("reply", "")
    except ConnectionError as e:
        return str(e)
    except Exception as e:
        return "PC power command failed: " + str(e)[:200]



TOOLS = [pc_command, pc_screenshot, pc_send_file, pc_power]
HEARS = "pc_hears.json"                    # {"who": whose "hey jarvis" wakes the laptop, "t": when it said so}


def hears(who):
    """The laptop tells it with everything it sends: "him" (his voice is checked there) or "everybody"."""
    if who:
        storage.save(HEARS, {"who": str(who)[:60], "t": time.time()})


def NOW():
    st = storage.load(HEARS, None)
    if not st:
        return ""
    whose = ('only his own voice wakes you: every "hey jarvis" is compared with his voice on the laptop, anybody else\'s is ignored '
             "(no lock: a very similar voice may get in)" if st["who"] == "him" else 'anybody who says "hey jarvis" wakes you' + (
                 ", because his voice has not been learned there yet" if "not known" in st["who"] else ""))
    return "HIS LAPTOP'S MICROPHONE: %s. %s; pc_command does the same with 'only listen to me' and 'listen to everyone'.%s" % (
        whose, "He switches it there by saying 'only listen to me' / 'sadece beni dinle' or 'listen to everyone' / 'herkesi dinle'",
        "" if time.time() - st["t"] < 600 else " (That was so when the Jarvis app last ran; it is not running now.)")


RULE = ("PC: his laptop can be controlled with pc_command, pc_screenshot, pc_send_file and pc_power when he asks for "
        "something ON THE PC (usually from WhatsApp). You can see his screen, but only when he asks about something on it "
        "(look_at_screen, or its picture is already in the chat); pc_screenshot sends him the picture. Report the tool's "
        "actual result; if it starts with FAILED, say it did NOT work. A powered-off PC cannot be turned on remotely. For "
        "pc_power confirmations ask him and wait for his reply.")
CLAIMS = [claim(r"PC|computer|laptop|spotify|screen(?:shot)?", {"pc_command", "pc_screenshot", "pc_send_file", "pc_power",
                                                                             "do_in_browser"})]
