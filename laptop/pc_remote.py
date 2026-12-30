"""Remote control of this PC for the server-side Jarvis (WhatsApp).

The laptop opens a reverse SSH tunnel, so the server reaches this small API at 127.0.0.1:8768
on the server side. Nothing listens on the network: the API is bound to 127.0.0.1 here, and on
the server only processes of that server can reach the tunnel end. Requests must carry the shared
token from jarvis-data/pc_token.txt.

Routes (POST, JSON):
  /ping                          -> {"ok": true}
  /cmd       {"text"}           -> run a local command (music, volume, open site/app, YouTube)
  /screenshot {"without_me"?, "to_click"?} -> {"jpg_b64"}; without_me: what is behind the Jarvis window instead of the window;
                                    to_click: {"error": "money"} on a page where nothing is clicked
  /click     {"x","y"}          -> clicks that point of the screen (0 to 1), {"title"} of the window or {"error"}
  /type      {"text","enter"?}  -> types it where the cursor is, {"title"} or {"error"} (both: browser.py)
  /step      {"job","do","note"} -> one step of a job in the browser, and the page after it (hands.py)
  /tell      {"text","aloud","asks"} -> what Jarvis says by himself: how that job ended, or his question about it
  /power     {"action","target"} -> lock | sleep | shutdown | restart | cancel | close_app
  /file      {"name"}           -> {"name","mime","b64"} from Desktop / Downloads / Documents
  /save      {"name","b64"}     -> saves a file sent on WhatsApp into Downloads (never overwrites)
  /notify    {"text"}           -> the WhatsApp alert he was just sent, shown as a Windows pop-up with its sound
"""
import base64
import json
import mimetypes
import os
import queue
import re
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8768
HOME = os.path.expanduser("~")
TOKEN_FILE = os.path.join(HOME, "jarvis-data", "pc_token.txt")
FILE_DIRS = [os.path.join(HOME, d) for d in ("Desktop", "Downloads", "Documents")]
MAX_FILE = 15 * 1024 * 1024
MAX_SAVE = 50 * 1024 * 1024
NO_WINDOW = 0x08000000


def token():
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
        if t:
            return t
    except OSError:
        pass
    t = secrets.token_hex(24)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(t)
    return t


def _power(action, target=""):
    if action == "lock":
        import ctypes
        ctypes.windll.user32.LockWorkStation()
        return "PC locked."
    if action == "sleep":
        threading.Timer(3, lambda: subprocess.run(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=NO_WINDOW)).start()
        return "PC going to sleep in 3 seconds."
    if action == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", "30"], creationflags=NO_WINDOW)
        return "PC shutting down in 30 seconds (say cancel to stop it)."
    if action == "restart":
        subprocess.run(["shutdown", "/r", "/t", "30"], creationflags=NO_WINDOW)
        return "PC restarting in 30 seconds (say cancel to stop it)."
    if action == "cancel":
        r = subprocess.run(["shutdown", "/a"], creationflags=NO_WINDOW, capture_output=True)
        return "Shutdown cancelled." if r.returncode == 0 else "There was no shutdown to cancel."
    if action == "close_app":
        name = os.path.basename((target or "").strip()).lower()
        if not name or any(c in name for c in '\\/:*?"<>|'):
            return "Which app should I close?"
        if not name.endswith(".exe"):
            name += ".exe"
        if name in ("pythonw.exe", "python.exe", "ssh.exe", "explorer.exe", "winlogon.exe", "csrss.exe"):
            return "I won't close " + name + ", it keeps me or Windows running."
        r = subprocess.run(["taskkill", "/IM", name, "/F"], creationflags=NO_WINDOW, capture_output=True)
        return ("Closed " + name + ".") if r.returncode == 0 else ("No running app called " + name + ".")
    return "Unknown power action: " + action


def _find_file(name):
    norm = lambda x: re.sub(r"[\s_\-.]+", "", x.lower())
    want = norm(name or "")
    if not want:
        return None
    best = None
    for root in FILE_DIRS:
        for dirpath, dirs, files in os.walk(root):
            if dirpath.count(os.sep) - root.count(os.sep) >= 2:
                dirs[:] = []                       # top folder + 2 levels is enough
            for f in files:
                fl = norm(f)
                if want == fl or want == norm(os.path.splitext(f)[0]):
                    return os.path.join(dirpath, f)
                if want in fl:
                    p = os.path.join(dirpath, f)
                    if best is None or os.path.getmtime(p) > os.path.getmtime(best):
                        best = p                   # newest partial match
    return best


def save_download(name, data, folder=None):
    """Save a file into Downloads under its own name; only the bare file name is used (no folders, no '..'),
    and an existing file is never overwritten: 'notes.pdf' -> 'notes (1).pdf'."""
    folder = folder or os.path.join(HOME, "Downloads")
    os.makedirs(folder, exist_ok=True)
    base = os.path.basename((name or "").replace("\\", "/"))
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .") or "file"
    stem, ext = os.path.splitext(safe)
    path, i = os.path.join(folder, safe), 1
    while os.path.exists(path):
        path, i = os.path.join(folder, "%s (%d)%s" % (stem, i, ext)), i + 1
    with open(path, "wb") as f:
        f.write(data)
    return path


def _hide_me(hide):
    """The Jarvis windows stay on the monitor but are left out of pictures: when he types "explain this error" into the window, the
    error is behind it. Where Windows cannot do that, they are simply in the picture."""
    try:
        import ctypes
        from PySide6.QtGui import QGuiApplication
        for w in QGuiApplication.topLevelWindows():
            if w.isVisible():
                ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(w.winId())), 0x11 if hide else 0)
        if hide:                                   # the next picture Windows puts together is the first one without them
            for _ in range(3):
                ctypes.windll.dwmapi.DwmFlush()
    except Exception as e:
        print("the Jarvis window could not be left out of the picture:", repr(e)[:120], flush=True)


def grab_screen(q):
    """Runs in the GUI thread (Qt can only grab the screen there): puts a JPEG, or what went wrong, into the queue."""
    alone = getattr(q, "without_me", False)
    try:
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QGuiApplication
        if alone:
            _hide_me(True)
        try:
            pm = QGuiApplication.primaryScreen().grabWindow(0)
        finally:
            if alone:
                _hide_me(False)
        if pm.width() > 1600:
            pm = pm.scaledToWidth(1600, Qt.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "JPG", 80)
        q.put(bytes(buf.data()))
    except Exception as e:
        q.put(e)


def screenshot_jpeg(without_me=False):
    import common
    q = queue.Queue()
    q.without_me = without_me
    common.BRIDGE.shot.emit(q)
    item = q.get(timeout=10)
    if isinstance(item, Exception):
        raise item
    return item


def notify_on_pc(text):
    """Hand the alert to the window (Qt only draws in its own thread): pop-up, sound, and a line in Recent."""
    import common
    if common.BRIDGE is not None:
        common.BRIDGE.notify.emit(text)


def serve(lc, screenshot):
    """lc: the local_commands module (or None); screenshot(without_me): returns JPEG bytes, thread-safe."""
    tok = token()

    class H(BaseHTTPRequestHandler):
        def _reply(self, code, obj):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.headers.get("X-Token") != tok:
                return self._reply(403, {"error": "bad token"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/ping":
                    return self._reply(200, {"ok": True})
                if self.path == "/cmd":
                    text = (req.get("text") or "").strip()
                    quiet = getattr(lc, "QUIET", None)
                    if quiet is not None:
                        quiet.on = True        # don't speak greetings out loud on the PC for WhatsApp commands
                    try:
                        out = lc.handle(text) if lc is not None else None
                    finally:
                        if quiet is not None:
                            quiet.on = False
                    print(time.strftime("%m-%d %H:%M:%S"), "from the server:", text[:120], "->", str(out)[:120], flush=True)
                    return self._reply(200, {"reply": out or "That is not a PC command I know."})
                if self.path == "/screenshot":
                    if req.get("to_click"):
                        import browser
                        if browser.money_in_front():
                            return self._reply(200, {"error": "money"})
                    return self._reply(200, {"jpg_b64": base64.b64encode(screenshot(bool(req.get("without_me")))).decode("ascii")})
                if self.path == "/click":
                    import browser
                    return self._reply(200, browser.click(float(req.get("x", -1)), float(req.get("y", -1))))
                if self.path == "/type":
                    import browser
                    return self._reply(200, browser.write(req.get("text", ""), bool(req.get("enter"))))
                if self.path == "/step":
                    import hands
                    return self._reply(200, hands.step(req, screenshot))
                if self.path == "/tell":
                    import talk
                    talk.tell(str(req.get("text") or ""), bool(req.get("aloud")), bool(req.get("asks")))
                    return self._reply(200, {"ok": True})
                if self.path == "/power":
                    return self._reply(200, {"reply": _power(req.get("action", ""), req.get("target", ""))})
                if self.path == "/file":
                    p = _find_file(req.get("name", ""))
                    if not p:
                        return self._reply(200, {"error": "No file like that in Desktop, Downloads or Documents."})
                    if os.path.getsize(p) > MAX_FILE:
                        return self._reply(200, {"error": os.path.basename(p) + " is larger than 15 MB."})
                    with open(p, "rb") as f:
                        data = f.read()
                    return self._reply(200, {"name": os.path.basename(p),
                                             "mime": mimetypes.guess_type(p)[0] or "application/octet-stream",
                                             "b64": base64.b64encode(data).decode("ascii")})
                if self.path == "/notify":
                    text = (req.get("text") or "").strip()
                    if text:
                        notify_on_pc(text)
                    return self._reply(200, {"ok": True})
                if self.path == "/save":
                    data = base64.b64decode(req.get("b64", ""))
                    if not data:
                        return self._reply(200, {"error": "the file was empty"})
                    if len(data) > MAX_SAVE:
                        return self._reply(200, {"error": "the file is larger than 50 MB"})
                    p = save_download(req.get("name", "file"), data)
                    return self._reply(200, {"reply": "saved to Downloads as " + os.path.basename(p)})
                return self._reply(404, {"error": "unknown route"})
            except Exception as e:
                return self._reply(500, {"error": str(e)[:300]})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def reverse_tunnel_loop(server, log):
    """Keep `ssh -R 8768:127.0.0.1:8768` alive (separate from the main tunnel, so a problem here
    can never break normal Jarvis questions)."""
    # A previous Jarvis run leaves its ssh -R process behind; it holds the server port, so a new
    # tunnel can't open (and once that old app is gone, the server only reaches a dead end). Kill it.
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process -Filter \"name='ssh.exe'\" | "
                        "Where-Object { $_.CommandLine -match '-R %d:' } | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" % PORT],
                       creationflags=NO_WINDOW, timeout=20, capture_output=True)
        time.sleep(2)
    except Exception as e:
        log("pc remote: old tunnel cleanup failed", e)
    proc, fails, last_log = None, 0, 0.0
    while True:
        try:
            if proc is None or proc.poll() is not None:
                if proc is not None:
                    fails += 1
                    if time.time() - last_log > 600:       # don't flood the log every 20 s
                        log("pc remote tunnel exited (%d times), restarting" % fails)
                        last_log = time.time()
                proc = subprocess.Popen(
                    ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15",
                     "-o", "ServerAliveCountMax=3", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                     "-R", "%d:127.0.0.1:%d" % (PORT, PORT), server],
                    creationflags=NO_WINDOW)
        except Exception as e:
            log("pc remote tunnel error", e)
        time.sleep(20)
