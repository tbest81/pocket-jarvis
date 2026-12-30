"""How well is he written down? He reads twelve sentences, the server's transcriber (Gemini) writes them down, and the wrong words are
counted. ElevenLabs Scribe hears the same recordings when its key may do that; if it makes fewer mistakes he can switch to it
(server: skills/scribe.py). Jarvis may stay open. In this folder:

    .venv\\Scripts\\python.exe record_sentences.py            read them (about two minutes)
    .venv\\Scripts\\python.exe record_sentences.py again      the same recordings once more, nothing to read
    .venv\\Scripts\\python.exe record_sentences.py gemini     back from Scribe to Gemini

The recordings stay on this computer: ~/jarvis-data/sentences.npz. The result is on the screen and in voice.log."""
import os
import re
import sys
import time

import numpy as np
import sounddevice as sd

import server_link
from common import DATA, LOG, SR

FILE = os.path.join(DATA, "sentences.npz")
SENTENCES = (
    "How is our HOME short doing?", "What are my trades right now?", "trade durum", "What is your opinion, should I close it?",
    "Bugün hava nasıl olacak?", "Open Spotify and play Travis Scott.", "Müziği biraz kıs, sonra kaldığım yerden devam et.",
    "Are you listening only to my voice?", "Take a note, I have to study for the chemistry exam.",
    "Yarın bana alışverişi hatırlat.", "Lower the volume a little and tell me the news.", "")          # "" = he says nothing
NAMES = {"gemini": "Gemini", "scribe": "Scribe"}


def note(*a):
    """Into voice.log like the app's own lines; the screen is for him."""
    with open(LOG, "a", encoding="utf-8") as f:
        print(time.strftime("%m-%d %H:%M:%S"), *a, file=f)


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


def read_aloud():
    print("%d cümle var. Enter'a bas, cümleyi normal konuşur gibi oku, bitince yine Enter'a bas." % len(SENTENCES))
    sounds = []
    for n, want in enumerate(SENTENCES, 1):
        input("\n%d/%d  %s\n   Hazırsan Enter'a bas. " % (n, len(SENTENCES), want or "(Bu sefer HİÇBİR ŞEY söyleme, 3 saniye bekle.)"))
        sounds.append(_record())
    np.savez_compressed(FILE, *[(np.clip(s, -1, 1) * 32767).astype("int16") for s in sounds], texts=np.array(SENTENCES))
    return SENTENCES, sounds


def kept():
    """What he read the last time: (texts, sounds)."""
    with np.load(FILE) as f:
        texts = [str(t) for t in f["texts"]]
        return texts, [f["arr_%d" % i].astype("float32") / 32767 for i in range(len(texts))]


def listen(texts, sounds):
    """Both on every recording. Returns {"gemini": [(mistakes, seconds)], "scribe": [...]}, without those who could not listen to all."""
    got, lost = {k: [] for k in NAMES}, {}
    for n, (want, sound) in enumerate(zip(texts, sounds), 1):
        try:
            heard = server_link.server_call("/stt_try", {"audio_b64": server_link._wav_b64(sound), "mime": "audio/wav"})
        except Exception as e:
            heard = {k: {"error": repr(e)[:150]} for k in NAMES}
        for k, name in NAMES.items():
            one = heard.get(k) or {"error": "no answer"}
            if "error" in one:
                note("sentence %d, %s failed: %s" % (n, k, one["error"]))
                lost.setdefault(k, one["error"])
                continue
            bad = mistakes(want, one["text"])
            got[k].append((bad, one["secs"]))
            note("sentence %d, %s, %d wrong, %.1fs: %s" % (n, k, bad, one["secs"], one["text"][:80]))
            print("%s %2d. %s: %s" % ("✅" if not bad else "❌", n, name, one["text"] or "(boş)"))
    if "gemini" in lost:
        print("\n⚠️ Gemini her cümleyi yazamadı: %s" % lost["gemini"])
    if "scribe" in lost:
        print("\nℹ️ Scribe dinleyemedi (%s). Sorun değil, Jarvis zaten Gemini ile çalışıyor." % (
            "ElevenLabs anahtarının buna izni yok" if "401" in lost["scribe"] else lost["scribe"][:100]))
    return {k: v for k, v in got.items() if k not in lost}


def line(name, one, total):
    return "%s: %d kelimeden %d yanlış, cevap %.1f saniyede" % (
        name, total, sum(m for m, _ in one), float(np.median([s for _, s in one])))


def better(got):
    """Is Scribe worth switching to? Fewer mistakes, or as many and clearly quicker."""
    if len(got) < 2:
        return False
    (g, gs), (s, ss) = (((sum(m for m, _ in v), float(np.median([t for _, t in v]))) for v in (got["gemini"], got["scribe"])))
    return s < g or s == g and ss < gs - 0.3


def use(engine):
    print("✅ Bundan sonra seni %s yazacak." % NAMES[server_link.server_call("/stt_use", {"engine": engine})["engine"]])


def main():
    server_link.log = note
    if sys.argv[1:] in (["gemini"], ["scribe"]):
        return use(sys.argv[1])
    texts, sounds = kept() if sys.argv[1:] == ["again"] else read_aloud()
    print("\nDinliyor, yarım dakika sürer.\n")
    got = listen(texts, sounds)
    print()
    for k in got:
        said = line(NAMES[k], got[k], sum(len(words(t)) for t in texts))
        note("sentences:", said)
        print(said)
    if better(got):
        if input("Scribe seni daha iyi anlıyor. Onu kullanayım mı? (e/h) ").strip().lower().startswith("e"):
            return use("scribe")
        print("Tamam, Gemini kalıyor.")


if __name__ == "__main__":
    try:
        main()
    finally:
        if server_link.tunnel is not None:            # its own way to the server, opened because Jarvis was closed
            server_link.tunnel.terminate()
