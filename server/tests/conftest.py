"""Loaded by pytest before any test file: every test run uses empty temporary folders for data and secrets,
so tests can never read real keys or change real data, whichever test file is imported first."""
import os
import tempfile

os.environ["JARVIS_DATA"] = tempfile.mkdtemp(prefix="jarvis-test-data-")
os.environ["JARVIS_SECRETS"] = tempfile.mkdtemp(prefix="jarvis-test-secrets-")
os.environ["JARVIS_TRADERS"] = "Alfa=alfa;Beta=beta"
os.environ.pop("GEMINI_API_KEY", None)
