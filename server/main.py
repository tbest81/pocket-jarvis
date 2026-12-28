#!/usr/bin/env python3
"""Start Jarvis: load the skills, start their background work, serve the local API."""
import types

from jarvis import api, notify, registry
from jarvis.log import log


def main():
    registry.load()
    ctx = types.SimpleNamespace(notify=notify.whatsapp, sure=notify.sure)
    for mod in registry.skills:
        start = getattr(mod, "start", None)
        if start:
            try:
                start(ctx)
            except Exception as e:
                log("main", "could not start", mod.__name__, str(e)[:150])
    log("main", "Jarvis is running: %d skills, %d tools" % (len(registry.skills), len(registry.TOOLS)))
    api.serve()


if __name__ == "__main__":
    main()
