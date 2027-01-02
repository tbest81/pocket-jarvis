"""Five days of an invented life (simulate.py), in a program of its own because the clock is turned there."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def test_five_days_of_his_life():
    env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, os.path.join(HERE, "simulate.py"), "1", "5"], capture_output=True, text=True, encoding="utf-8",
            env=env,
                       timeout=400)
    assert r.returncode == 0 and "PROBLEMS: none" in r.stdout, r.stdout[-3000:] + r.stderr[-1500:]
    assert "places wrong: 0 of" in r.stdout and "reminders late: 0 of" in r.stdout
