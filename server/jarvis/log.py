"""One logging style for the whole server (goes to the systemd journal)."""


def log(area, *parts):
    print("[%s]" % area, *parts, flush=True)
