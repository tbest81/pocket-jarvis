#!/usr/bin/env python3
"""How does he sound? Says everyday sentences to the RUNNING Jarvis and prints what he answers, to be read by a person.

Run on the server as root:   bash deploy.sh try
Nothing of it stays: the chat, the memory, the lists are put back, and the reminders it has set are taken out again. Nobody is called, no
message is sent, and neither trades nor the laptop are touched. While it runs (five minutes) he should be left alone."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

import selftest

BOT = "http://127.0.0.1:8765"
DATA = "/home/jarvis/jarvis-data"
KEEP = ["history.json", "archive.jsonl", "memory.txt", "tasks.json", "shopping.json", "manners.json", "mind.json", "coach.json",
        "spending.json"]
SAYS = [  # (where, what): None typed on WhatsApp, "pc-voice" aloud at the laptop, "call" on the phone
    (None, "selam naber"), (None, "where am i"), (None, "where is the nearest market, is it open now"),
    (None, "sütüm bitmiş ekmek de lazım"), (None, "what do i need to buy"), (None, "ekmeği aldım"),
    (None, "call me in 90 minutes and say test"), (None, "yarın 9 da beni uyandır"),
    (None, "remind me to do the laundry when i get home"),
    (None, "her gün 10 da su içmeyi hatırlat"), (None, "what are my reminders"), (None, "hatırlatmaların hepsini iptal et"),
    (None, "thanks"), (None, "bugün ne yaptım"), (None, "what's tomorrow"), (None, "how is the weather tomorrow"), (None, "i'm bored"),
    (None, "add a task: call the dentist"), (None, "markete 12 euro verdim"), (None, "bu ay ne kadar harcadım"),
    (None, "yarın akşam arkadaşlarla sinemaya gidiyoruz"), (None, "ben geldim"), (None, "napıyon"), (None, "sen kimsin aslında"),
    (None, "redox konusunu bitirdim ama bufferlar hala oturmadı"), (None, "bana bugün bi şey sorma ya"),
    ("pc-voice", "what should i study tonight"), ("pc-voice", "how long until my next exam"), ("pc-voice", "çok yoruldum ya"),
    ("call", "what's the weather"), ("call", "did you call me today"), ("call", "yarın ne var"), ("call", "okay thank you"), (None,
            "ben yatıyorum iyi geceler")]


TALK = ["selam naber", "napıyon", "yarın akşam arkadaşlarla sinemaya gidiyoruz", "yarın ne var", "bugün ne yaptım", "çok yoruldum ya",
        "canım sıkıldı", "markete 12 euro verdim", "bu ay ne kadar harcadım", "sen kimsin aslında", "ben geldim", "bugün hiç çalışasım yok",
        "where am i", "i'm bored", "sence bu akşam ne yapayım", "ben yatıyorum iyi geceler"]                 # bash deploy.sh try talk


def ask(text, via):
    req = urllib.request.Request(BOT + "/ask", data=json.dumps({"text": text, "via": via}).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=90).read().decode("utf-8")).get("reply", "")


def used(since):
    """Which tools he took for it, from the log: a wrong answer begins there."""
    try:
        log = subprocess.run(["journalctl", "-u", "jarvis", "--since", "@%d" % since, "--no-pager", "-o", "cat"], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    odd = [x for x in ("untrustworthy", "wrong language", "still claims") if x in log]
    return " ".join(re.findall(r"^\[tool\] (\w+)", log, re.M) + ["(%s)" % x for x in odd])


def reminders(change=None):
    path = os.path.join(DATA, "reminders.json")
    rows = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else []
    if change is None:
        return rows
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(change(rows), f, ensure_ascii=False)
    shutil.chown(path + ".new", "jarvis", "jarvis")
    os.replace(path + ".new", path)


def main():
    backup = "/tmp/jarvis_conversation_backup"
    shutil.rmtree(backup, ignore_errors=True)
    os.makedirs(backup, mode=0o700)
    there = [n for n in KEEP if os.path.exists(os.path.join(DATA, n))]
    for n in there:
        shutil.copy2(os.path.join(DATA, n), backup)
    before = reminders()
    took = []
    try:
        for via, text in [(None, x) for x in TALK] if "talk" in sys.argv[1:] else SAYS:
            for again in (True, False):
                selftest.breathe()
                time.sleep(1.1)                               # the log is read by the second: no tools of the last answer
                t0 = time.time()
                try:
                    reply = ask(text, via)
                except Exception as e:
                    reply = "### " + str(e)[:150]
                if not (again and selftest.no_answer(reply)):
                    break
                time.sleep(60)
            took.append(time.time() - t0)
            print("%-5s %s\n %4.1fs  %s\n        [%s]\n" % ({"pc-voice": "PC", "call": "TEL"}.get(via, "WA"), text, took[-1],
                                                          reply.replace("\n", "\n        "), used(t0)), flush=True)
    finally:
        for n in KEEP:
            path = os.path.join(DATA, n)
            if n in there:
                shutil.copy2(os.path.join(backup, n), path)
                shutil.chown(path, "jarvis", "jarvis")
            elif os.path.exists(path):
                os.remove(path)
        old = {r["id"]: r for r in before}                # what he has set himself stays, also when it was cancelled just now
        reminders(lambda now: [r for r in now if r["id"] in old] + [
            r for i, r in old.items() if i not in {x["id"] for x in now}])
    print("in the middle %.1f s, the slowest %.1f s. Everything is as it was before." % (sorted(took)[len(took) // 2], max(took)))


if __name__ == "__main__":
    sys.exit(main())
