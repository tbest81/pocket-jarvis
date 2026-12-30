"""The small detector for "hey jarvis" (openwakeword): loading it fast, and having it on disk."""
import os
import sys
import time
import types

from common import log


def wake_model_class():
    """openwakeword's Model without its training part. The package also loads scikit-learn and scipy, only to train
    new voices, which Jarvis never does: after a reboot that made "hey jarvis" ready only after 38 s (25 Dec)."""
    name = "openwakeword.custom_verifier_model"
    if name not in sys.modules:
        stub = types.ModuleType(name)
        stub.train_custom_verifier = None
        sys.modules[name] = stub
    t0 = time.time()
    import onnxruntime  # noqa: F401  (openwakeword needs it anyway; here only to see its share in voice.log)
    log("onnxruntime loaded in %.1fs" % (time.time() - t0))
    from openwakeword.model import Model
    return Model


def fetch_wake_model():
    try:
        import openwakeword.utils as owu
        owu.download_models(["hey_jarvis"])
    except Exception as e:
        log("wake model download skipped:", e)


def wake_model_present():
    """True if the "hey jarvis" model is already on disk, so start-up needs no download check online."""
    try:
        import openwakeword
        folder = os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models")
        return any(f.startswith("hey_jarvis") for f in os.listdir(folder))
    except Exception:
        return False
