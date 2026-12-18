"""One Jarvis at a time. Starting it again while it runs (e.g. after closing the window with X, which only
hides it) asks the running copy to show its window instead of silently doing nothing."""
import socket

LOCK_PORT = 8766                   # one Jarvis at a time; a second start asks the running one to show itself


def _wake_running_copy():
    """Called when another Jarvis already holds the lock: ask it to show its window. True if it answered."""
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)    # let the running copy come to the front
    except Exception:
        pass
    try:
        socket.create_connection(("127.0.0.1", LOCK_PORT), timeout=1).close()
        return True
    except OSError:
        return False


def _show_requests(lock, bridge):
    """Each connection to the lock port means "Jarvis was opened again": show the window."""
    lock.listen(4)
    while True:
        try:
            conn, _ = lock.accept()
            conn.close()
            bridge.show.emit()
        except OSError:
            return


def _bring_to_front(win):
    if win.isMinimized():
        win.showNormal()
    else:
        win.show()
    win.raise_()
    win.activateWindow()
