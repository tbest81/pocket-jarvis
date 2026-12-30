"""Who writes him down better, Gemini or ElevenLabs Scribe? He reads the sentences below, both listen to the same recording, and if Scribe
makes fewer mistakes he may switch to it (server: skills/scribe.py). Jarvis may stay open. In this folder:

    .venv\\Scripts\\python.exe record_sentences.py

About two minutes. "record_sentences.py gemini" goes back to Gemini. Nothing is kept but the numbers in voice.log."""
import re
import sys

import numpy as np
import sounddevice as sd

import server_link
from common import SR, log

SENTENCES = (
    "How is our HOME short doing?", "What are my trades right now?", "trade durum", "What is your opinion, should I close it?",
    "Bugün hava nasıl olacak?", "Open Spotify and play Travis Scott.", "Müziği biraz kıs, sonra kaldığım yerden devam et.",
    "Are you listening only to my voice?", "Take a note, I have to study for the chemistry exam.",
    "Yarın bana alışverişi hatırlat.", "Lower the volume a little and tell me the news.", "")          # "" = he says nothing
NAMES = {"gemini": "Gemini", "scribe": "Scribe"}


def words(text):
    """The words alone: no capitals, no punctuation, "what's" as "what is", i with and without its dot the same."""
    text = re.sub(r"['’]s\b", " is", text.replace("İ", "i")).lower().replace("ı", "i").replace("i̇", "i")
    return re.findall(r"\w+", re.sub(r"['’]", "", text))


def mistakes(want, got):
    """How many words are wrong, missing or too many."""
    a, b = words(want), words(got)
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def _record():
    parts = []
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32", callback=lambda d, *_: parts.append(d[:, 0].copy())):
        input("   🎙️ Bitince Enter'a bas. ")
    return np.concatenate(parts or [np.zeros(SR, "float32")])


def verdict(got):
    """got: {"gemini": [(mistakes, seconds)], "scribe": [...]} -> (line for him, is Scribe worth switching to?)"""
    wrong = {k: sum(m for m, _ in v) for k, v in got.items()}
    wait = {k: float(np.median([s for _, s in v])) for k, v in got.items()}
    line = ", ".join("%s: %d yanlış kelime, %.1f saniye" % (NAMES[k], wrong[k], wait[k]) for k in NAMES)
    better = wrong["scribe"] < wrong["gemini"] or (wrong["scribe"] == wrong["gemini"] and wait["scribe"] < wait["gemini"] - 0.3)
    return line, better


def main():
    if sys.argv[1:] in (["gemini"], ["scribe"]):
        print("✅ Bundan sonra seni %s yazacak." % NAMES[server_link.server_call("/stt_use", {"engine": sys.argv[1]})["engine"]])
        return
    print("%d cümle var. Enter'a bas, cümleyi normal konuşur gibi oku, bitince yine Enter'a bas." % len(SENTENCES))
    got = {k: [] for k in NAMES}
    for n, want in enumerate(SENTENCES, 1):
        input("\n%d/%d  %s\n   Hazırsan Enter'a bas. " % (n, len(SENTENCES), want or "(Bu sefer HİÇBİR ŞEY söyleme, 3 saniye bekle.)"))
        heard = server_link.server_call("/stt_try", {"audio_b64": server_link._wav_b64(_record()), "mime": "audio/wav"})
        for k, name in NAMES.items():
            one = heard.get(k) or {"error": "cevap yok"}
            if "error" in one:
                print("   ⚠️ %s dinleyemedi: %s" % (name, one["error"]))
                if k == "scribe":
                    print("\nBu satırı Claude'a at. Jarvis eskisi gibi Gemini ile çalışmaya devam ediyor.")
                    return
                continue
            bad = mistakes(want, one["text"])
            got[k].append((bad, one["secs"]))
            print("   %s %s: %s" % ("✅" if not bad else "❌", name, one["text"] or "(boş)"))
            log("sentence %d, %s, %d wrong, %.1fs: %s" % (n, k, bad, one["secs"], one["text"][:80]))
    if len(got["gemini"]) < len(SENTENCES):
        print("\nGemini her cümlede cevap vermedi, karşılaştırma eksik. Bu ekranı Claude'a at.")
        return
    line, better = verdict(got)
    log("sentences:", line)
    print("\n" + line)
    if not better:
        print("Gemini senin sesinde daha kötü değil, her şey olduğu gibi kalıyor.")
    elif input("Scribe seni daha iyi anlıyor. Onu kullanayım mı? (e/h) ").strip().lower().startswith("e"):
        print("✅ Bundan sonra seni %s yazacak." % NAMES[server_link.server_call("/stt_use", {"engine": "scribe"})["engine"]])
    else:
        print("Tamam, Gemini kalıyor.")


if __name__ == "__main__":
    try:
        main()
    finally:
        if server_link.tunnel is not None:            # its own way to the server, opened because Jarvis was closed
            server_link.tunnel.terminate()
