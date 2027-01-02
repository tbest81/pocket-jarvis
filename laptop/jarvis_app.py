import time as _t0mod; _T0 = _t0mod.time()  # launch timestamp, for startup timing in voice.log
"""Jarvis on the laptop: the main loop (wake word -> command -> local action or server -> spoken answer) and the
window. The parts live in common, speech_text, server_link, audio and bubble; the HUD in jarvis_hud."""
import os
import re
import socket
import sys
import threading
import time

import common
from common import LOG

os.makedirs(os.path.dirname(LOG), exist_ok=True)
sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)

import numpy as np  # noqa: E402  (after the log redirect, so import errors land in voice.log)
from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import audio as audio_mod  # noqa: E402
import activity  # noqa: E402
import hands  # noqa: E402
import server_link  # noqa: E402
from audio import BLOCK, NOISE, flush, listen, open_stream, say, wait_for_wake  # noqa: E402,F401
from bubble import Bubble  # noqa: E402
import notices  # noqa: E402
import talk  # noqa: E402
import voice_id  # noqa: E402
from instance import LOCK_PORT, _bring_to_front, _show_requests, _wake_running_copy  # noqa: E402
from common import SERVER, SR, STATE, TO_SAY, bubble, log, recent  # noqa: E402,F401
from server_link import ensure_tunnel, think, transcribe, tunnel_watchdog  # noqa: E402,F401
from speech_text import (CLOSE_DOC_RE, HALLUC, NONSPEECH, SHORT_CMD_RE, WAKE_RE, YES_NO_RE,  # noqa: E402,F401
                         _fix_misheard, _local_failed, _speakable, _tts_chunks, call_only, ends, farewell, made_up)
import jarvis_hud
try:
    import local_commands as lc
except Exception as e:
    lc = None
    print("local_commands failed:", e, flush=True)
FOLLOW_UP = 4  # seconds after a reply in which a follow-up needs no 'hey jarvis'; then he listens no longer, thanked or not


def run_text(text):
    STATE["busy"] = True
    STATE["ui"] = "thinking"
    STATE["level"] = 0.0
    try:
        # typed "jarvis wake up" -> "wake up": drop a leading wake word so local commands still match
        cmd = re.sub(r"^\s*" + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", text, flags=re.I).strip() or text
        local = hands.here(lc, cmd)
        reply = talk.note(cmd, local) if local is not None else think(text)
    except Exception as e:
        log("typed command error", e)
        reply = "Something went wrong, sir."
    log("typed:", text, "->", reply)
    recent("Jarvis: " + reply)
    bubble(reply)
    STATE["busy"] = False
    STATE["ui"] = "idle"


def _get_ready():
    """Tunnel, wake-word model, microphone. False when something of it is not there yet."""
    steps, t = [], time.time()

    def step(name):
        nonlocal t
        steps.append("%s %.1fs" % (name, time.time() - t))
        t = time.time()

    try:
        ensure_tunnel()
        step("tunnel")
        Model = audio_mod.wake_model_class()
        step("wake import")
        if not audio_mod.wake_model_present():
            audio_mod.fetch_wake_model()
            step("wake download")
        audio_mod.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        step("wake model")
        open_stream()
        levels = [float(np.sqrt(np.mean(audio_mod.stream.read(BLOCK)[0] ** 2))) for _ in range(20)]
        NOISE["floor"] = max(0.002, float(np.mean(levels)))
        step("microphone")
        log("start-up steps:", ", ".join(steps))
        return True
    except Exception as e:
        log("startup error", e)
        return False


def _next_sound():
    """Waits for "hey jarvis", or right after an answer for his next words: (sound, words it must have, was he called?) or None."""
    cut = STATE.pop("cut", False)                 # he called while Jarvis was speaking: he is heard at once
    if TO_SAY and not cut:
        return talk.speak_up(say, FOLLOW_UP)
    if not STATE["listening"]:
        STATE["ui"] = "paused"
        STATE["level"] = 0.0
        flush()
        time.sleep(0.5)
        return None
    if not cut and STATE["follow"] and time.time() < STATE.get("follow_until", 0):
        sound = listen(max(0.5, STATE["follow_until"] - time.time()))
        need = max(1, STATE.get("follow_min", 2))
        STATE["follow"] = False
        return None if sound is None else (sound, need, False)
    STATE["follow"] = False
    if not cut and not wait_for_wake() or talk.on_the_phone():
        return None
    STATE["ui"] = "listening"
    STATE["ack"] = time.time()
    sound = listen(5.0, long_ok=True)
    if sound is None:
        log("wake word, but no command followed")
        return None
    return sound, 1, True


def _understood(sound, need, called):
    """(what he said, the goodbye if it ends the talk), or None when it was nothing for him to do."""
    clicked = STATE.pop("clicked", False)
    if len(sound) < 6400 or STATE["busy"]:
        return None
    peak, like = float(np.max(np.abs(sound))), voice_id.talk(sound)
    log("captured: %.1fs peak=%.3f%s" % (len(sound) / SR, peak, "" if like is None else ", his voice %.2f" % like))
    if like is not None and like < voice_id.NOT_HIM and not called and not clicked:
        log("not him, ignored")               # after an answer he listens on without a call: a song or a film is not meant
        STATE["ui"] = "idle"
        return None
    sound = (sound * min(8.0, 0.9 / max(peak, 1e-6))).astype("float32")
    STATE["ui"] = "thinking"
    STATE["level"] = 0.0
    if (need > 1 or STATE.get("asked") and not called) and peak < 0.045:
        log("follow-up capture too quiet (%.3f), ignored" % peak)
        STATE["ui"] = "idle"
        return None
    raw = call_only(transcribe(audio_mod.with_wake(sound), audio_mod.unsure())) if called else transcribe(sound)
    if WAKE_RE.search(raw[:25] or ""):
        need = 1                   # "hey jarvis, ..." in the follow-up window is a new command
    before = r"^.{0,60}?" if called else r"^\s*(?:hey|hi|ok|okay)?[\s,]*"     # what was said just before the call goes too
    text = re.sub(before + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", raw, flags=re.I).strip()
    if not text and WAKE_RE.search(raw or ""):
        # only "hey jarvis" was caught: keep listening for the actual question
        log("heard only the wake word, waiting for the question")
        STATE.update(follow=True, follow_min=1, follow_until=time.time() + FOLLOW_UP, ui="listening")
        return None
    said = text.strip(" .,!?")
    short_ok = (SHORT_CMD_RE.fullmatch(said) or lc and lc.browser.knows(said)           # "pause", "durdur", "next tab"... in follow-up
                or STATE.get("asked") and YES_NO_RE.fullmatch(said))        # or the answer to Jarvis's own question
    need = min(need, 2) if (like or 0) >= voice_id.SURELY_HIM else need           # "hatırlatmalarım ne?"; 3 words where it may be a film
    over, STATE["ends"] = farewell(text, not called), ends(text)         # "okay, thank you"; "Wake me at ten. Thanks.": then quiet
    if not over and (not text or not short_ok and (
            len(text.split()) < need or re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUC)):
        log("heard: <nothing useful>", text[:40])
        STATE["ui"] = "idle"
        return None
    if made_up(text, len(sound) / SR + 0.5 * called):            # (called: his first words may lie before the recording)
        log("heard: <made up, more words than fit into %.1fs>" % (len(sound) / SR), text[:60])
        STATE["ui"] = "idle"
        return None
    log("heard:", text)
    if called:                          # answered: so it was a call of his
        threading.Thread(target=voice_id.remember, args=(np.concatenate(list(audio_mod._woken_by) or [sound]),), daemon=True).start()
    command = _fix_misheard(text)
    return "close doc" if CLOSE_DOC_RE.match(command) else command, over


def _carry_out(command, over):
    """Does it here or asks the server, says the answer, and listens on for a moment."""
    recent("You: " + command)
    local = hands.command(command) or (over if over and not STATE.get("asked") else hands.here(lc, command))
    if local is not None:
        reply = talk.note(command, local)
    else:
        t0 = time.time()
        reply = think(command, spoken=True)
        log("reply (%.1fs):" % (time.time() - t0), reply)
    recent("Jarvis: " + reply)
    STATE["asked"] = reply.rstrip().endswith("?")
    if local is None or over or _local_failed(local):
        say(reply)
    else:
        STATE["ack"] = time.time()
    playing = bool(lc and lc.music_on(local or ""))                          # a song would be heard as his next words
    # What is done here ("pause", "volume 50") ends the talk; he listens on only after an answer, a question or a failure
    STATE["follow"] = not (over or STATE.get("ends") or playing) and (
        local is None or STATE["asked"] or _local_failed(local) or lc.browser.goes_on(local))
    STATE["follow_min"] = 1 if STATE["asked"] else 3                         # "What did you get done?" - "Redox." is an answer
    STATE["follow_until"] = time.time() + FOLLOW_UP + 2 * STATE["asked"] if STATE["follow"] else 0.0
    STATE["ui"] = "idle"


def voice_loop():
    if not _get_ready():
        STATE["ui"] = "paused"
        return threading.Timer(15, voice_loop).start()        # no microphone yet? before 28 Dec he stayed deaf
    STATE["ui"] = "idle"
    log("ready (cloud voice, wake word: hey jarvis)")
    voice_id.start_later(audio_mod.new_ear)
    errors = 0
    while True:
        try:
            heard = _next_sound()
            if heard is None:
                continue
            errors = 0
            said = _understood(*heard)
            if said:
                _carry_out(*said)
        except Exception as e:
            log("error", e)
            STATE["ui"] = "idle"
            STATE["level"] = 0.0
            errors += 1
            time.sleep(1)
            if errors >= 3:
                try:
                    open_stream()
                    log("microphone stream reopened")
                except Exception as e2:
                    log("reopen failed", e2)
                errors = 0


class Bridge(QObject):
    bubble = Signal(str, float)
    recent = Signal(str)
    shot = Signal(object)          # a queue: the GUI thread puts a JPEG screenshot into it
    show = Signal()                # bring the window back (Jarvis was opened again while running)
    notify = Signal(str)           # a WhatsApp alert: Jarvis's own bubble at the top, with a chime


class Controller:
    demo = False

    def __init__(self, app):
        self.app = app
        self.state = STATE

    def on_click_talk(self):
        if STATE["listening"]:
            STATE["follow"] = STATE["clicked"] = True               # who clicks may speak, whoever it is
            STATE["follow_min"] = 1
            STATE["follow_until"] = time.time() + FOLLOW_UP

    def on_text(self, text):
        threading.Thread(target=run_text, args=(text,), daemon=True).start()

    def on_toggle_listening(self):
        STATE["listening"] = not STATE["listening"]
        STATE["follow"] = False
        STATE["ui"] = "idle" if STATE["listening"] else "paused"

    def on_quit(self):
        activity.farewell()
        try:
            if server_link.tunnel is not None:
                server_link.tunnel.terminate()
        except Exception:
            pass
        self.app.quit()


APP_ID = "Karat.Jarvis"


def main():
    global LOCK_SOCK
    LOCK_SOCK = socket.socket()
    try:
        LOCK_SOCK.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        if _wake_running_copy():
            log("Jarvis is already running, brought its window to the front")
        else:
            log("another Jarvis is already running, exiting")
        os._exit(0)
    try:   # own taskbar identity, so the pinned "Jarvis" shortcut and the running window are one button
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Jarvis"), app.setApplicationDisplayName("Jarvis")
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis.ico")
    if os.path.exists(icon_path):
        from PySide6.QtGui import QIcon
        app.setWindowIcon(QIcon(icon_path))
    ctl = Controller(app)
    orb = jarvis_hud.HUD(ctl)  # full-screen red HUD by default; right-click to minimize to a small orb
    bub = Bubble(orb)
    bridge = common.BRIDGE = Bridge()
    bridge.bubble.connect(bub.show_text)
    bridge.recent.connect(orb.log.push)
    bridge.show.connect(lambda: _bring_to_front(orb))
    notices.attach(bridge, orb, bub)            # WhatsApp alerts slide in at the top, with a chime
    threading.Thread(target=_show_requests, args=(LOCK_SOCK, bridge), daemon=True).start()
    orb.show()
    log("window shown %.1fs after launch" % (time.time() - _T0))
    for job in (voice_loop, tunnel_watchdog, activity.loop):
        threading.Thread(target=job, daemon=True).start()
    try:     # WhatsApp -> PC control (server reaches this through a reverse tunnel)
        import pc_remote
        bridge.shot.connect(pc_remote.grab_screen)
        pc_remote.serve(lc, pc_remote.screenshot_jpeg)
        if SERVER:
            threading.Thread(target=pc_remote.reverse_tunnel_loop, args=(SERVER, log), daemon=True).start()
        log("pc remote ready")
    except Exception as e:
        log("pc remote failed", e)
    os._exit(app.exec())


if __name__ == "__main__":
    main()
