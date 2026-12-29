import time as _t0mod; _T0 = _t0mod.time()  # launch timestamp, for startup timing in voice.log
"""Jarvis on the laptop: the main loop (wake word -> command -> local action or server -> spoken answer) and the
window. The parts live in common, speech_text, server_link, audio and bubble; the HUD in jarvis_hud."""
import os
import queue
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
from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import audio as audio_mod  # noqa: E402  (not "audio": the main loop has a local variable of that name)
import activity  # noqa: E402
import server_link  # noqa: E402
from audio import BLOCK, NOISE, flush, listen, open_stream, say, wait_for_wake  # noqa: E402,F401
from bubble import Bubble  # noqa: E402
import notices  # noqa: E402
import talk  # noqa: E402
from instance import LOCK_PORT, _bring_to_front, _show_requests, _wake_running_copy  # noqa: E402
from common import SERVER, SR, STATE, bubble, log, recent  # noqa: E402,F401
from server_link import ensure_tunnel, think, transcribe, tunnel_watchdog  # noqa: E402,F401
from speech_text import (CLOSE_DOC_RE, HALLUC, NONSPEECH, SHORT_CMD_RE, WAKE_RE, YES_NO_RE,  # noqa: E402,F401
                         _fix_misheard, _local_failed, _speakable, _tts_chunks, farewell)
import jarvis_hud
try:
    import local_commands as lc
except Exception as e:
    lc = None
    print("local_commands failed:", e, flush=True)
FOLLOW_UP = 5  # seconds after a reply in which a follow-up needs no 'hey jarvis'
VOICE_SUBTITLES = False
SPEAK_LOCAL = False


def run_text(text):
    STATE["busy"] = True
    STATE["ui"] = "thinking"
    STATE["level"] = 0.0
    try:
        # typed "jarvis wake up" -> "wake up": drop a leading wake word so local commands still match
        cmd = re.sub(r"^\s*" + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", text, flags=re.I).strip() or text
        local = lc.handle(cmd) if lc else None
        reply = talk.note(cmd, local) if local is not None else think(text)
    except Exception as e:
        log("typed command error", e)
        reply = "Something went wrong, sir."
    log("typed:", text, "->", reply)
    recent("Jarvis: " + reply)
    bubble(reply)
    STATE["busy"] = False
    STATE["ui"] = "idle"


def voice_loop():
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
            try:
                import openwakeword.utils as owu
                owu.download_models(["hey_jarvis"])
            except Exception as e:
                log("wake model download skipped:", e)
            step("wake download")
        audio_mod.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        step("wake model")
        open_stream()
        levels = [float(np.sqrt(np.mean(audio_mod.stream.read(BLOCK)[0] ** 2))) for _ in range(20)]
        threshold = max(0.005, float(np.mean(levels)) * 2.5)
        NOISE["floor"] = max(0.002, float(np.mean(levels)))
        step("microphone")
        log("start-up steps:", ", ".join(steps))
    except Exception as e:
        log("startup error", e)
        STATE["ui"] = "paused"
        return threading.Timer(15, voice_loop).start()        # no microphone yet? before 28 Dec he stayed deaf
    STATE["ui"] = "idle"
    log("ready (cloud voice, wake word: hey jarvis)")
    errors = 0
    while True:
        try:
            if not STATE["listening"]:
                STATE["ui"] = "paused"
                STATE["level"] = 0.0
                flush()
                time.sleep(0.5)
                continue
            if STATE["follow"] and time.time() < STATE.get("follow_until", 0):
                # follow-up: answer without the wake word for a few seconds after a reply
                audio = listen(threshold, max(0.5, STATE["follow_until"] - time.time()))
                min_words, woken = max(1, STATE.get("follow_min", 2)), False
                STATE["follow"] = False
                if audio is None:
                    continue
            else:
                STATE["follow"] = False
                if not wait_for_wake():
                    continue
                STATE["ui"] = "listening"
                STATE["ack"] = time.time()
                audio = listen(threshold, 5.0, long_ok=True)
                min_words, woken = 1, True
                if audio is None:
                    log("wake word, but no command followed")
                    continue
            errors = 0
            if len(audio) < 6400 or STATE["busy"]:
                continue
            peak = float(np.max(np.abs(audio)))
            log("captured: %.1fs peak=%.3f" % (len(audio) / SR, peak))
            audio = (audio * min(8.0, 0.9 / max(peak, 1e-6))).astype("float32")
            STATE["ui"] = "thinking"
            STATE["level"] = 0.0
            if min_words > 1 and peak < 0.045:
                log("follow-up capture too quiet (%.3f), ignored" % peak)
                STATE["ui"] = "idle"
                continue
            text = transcribe(audio_mod.with_wake(audio), audio_mod.unsure()) if woken else transcribe(audio)
            raw = text
            if WAKE_RE.search(raw[:25] or ""):
                min_words = 1          # "hey jarvis, ..." in the follow-up window is a new command
            before = r"^.{0,60}?" if woken else r"^\s*(?:hey|hi|ok|okay)?[\s,]*"     # what was said just before the call goes too
            text = re.sub(before + WAKE_RE.pattern + r"[\s,.:;!?-]*", "", text, flags=re.I).strip()
            if not text and WAKE_RE.search(raw or ""):
                # only "hey jarvis" was caught: keep listening for the actual question
                log("heard only the wake word, waiting for the question")
                STATE["follow"] = True
                STATE["follow_min"] = 1
                STATE["follow_until"] = time.time() + FOLLOW_UP
                STATE["ui"] = "listening"
                continue
            short_ok = bool(SHORT_CMD_RE.fullmatch(text.strip(" .,!?")))   # "pause", "next", "durdur"... in follow-up
            if not short_ok and STATE.get("asked") and YES_NO_RE.fullmatch(text.strip(" .,!?")):
                short_ok = True        # answering Jarvis's own question ("yes", "evet", "no")
            over = farewell(text)      # "okay, thank you": answered, and then he waits to be called again
            if not over and (not text or (len(text.split()) < min_words and not short_ok)
                             or not short_ok and re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUC):
                log("heard: <nothing useful>", text[:40])
                STATE["ui"] = "idle"
                continue
            log("heard:", text)
            command = _fix_misheard(text)
            if CLOSE_DOC_RE.match(command):
                command = "close doc"
            recent("You: " + command)
            if VOICE_SUBTITLES:
                bubble("> " + command, 2.5)
            local = over if over and not STATE.get("asked") else lc.handle(command) if lc else None
            if local is not None:
                reply = talk.note(command, local)
            else:
                t0 = time.time()
                reply = think(command, spoken=True)
                log("reply (%.1fs):" % (time.time() - t0), reply)
            recent("Jarvis: " + reply)
            STATE["asked"] = reply.rstrip().endswith("?")
            if VOICE_SUBTITLES:
                bubble(reply)
            if local is None or over or SPEAK_LOCAL or _local_failed(local):
                say(reply)
            else:
                STATE["ack"] = time.time()
            STATE["follow"] = not over and not (lc and lc.music_on(local or ""))     # a song would be heard as his next words
            STATE["follow_min"] = 3
            STATE["follow_until"] = time.time() + FOLLOW_UP if STATE["follow"] else 0.0
            STATE["ui"] = "idle"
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


def _grab_screen(q):
    """Runs in the GUI thread (Qt can only grab the screen there)."""
    try:
        from PySide6.QtCore import QBuffer, QIODevice
        pm = QGuiApplication.primaryScreen().grabWindow(0)
        if pm.width() > 1600:
            pm = pm.scaledToWidth(1600, Qt.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "JPG", 80)
        q.put(bytes(buf.data()))
    except Exception as e:
        q.put(e)


def screenshot_jpeg():
    q = queue.Queue()
    common.BRIDGE.shot.emit(q)
    item = q.get(timeout=10)
    if isinstance(item, Exception):
        raise item
    return item


class Controller:
    demo = False

    def __init__(self, app):
        self.app = app
        self.state = STATE

    def on_click_talk(self):
        if STATE["listening"]:
            STATE["follow"] = True
            STATE["follow_min"] = 1
            STATE["follow_until"] = time.time() + FOLLOW_UP

    def on_text(self, text):
        threading.Thread(target=run_text, args=(text,), daemon=True).start()

    def on_toggle_listening(self):
        STATE["listening"] = not STATE["listening"]
        STATE["follow"] = False
        STATE["ui"] = "idle" if STATE["listening"] else "paused"

    def on_quit(self):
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
    app.setApplicationName("Jarvis")
    app.setApplicationDisplayName("Jarvis")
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
        bridge.shot.connect(_grab_screen)
        pc_remote.serve(lc, screenshot_jpeg)
        if SERVER:
            threading.Thread(target=pc_remote.reverse_tunnel_loop, args=(SERVER, log), daemon=True).start()
        log("pc remote ready")
    except Exception as e:
        log("pc remote failed", e)
    os._exit(app.exec())


if __name__ == "__main__":
    main()
