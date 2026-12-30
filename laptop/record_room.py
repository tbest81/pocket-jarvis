"""Records him and what the laptop plays, side by side. From it the app learns his voice (voice_id.py), and "hey jarvis" and the music
filter (echo.py) can be tried on the real room instead of a computed one. With Jarvis closed, in this folder:

    .venv\\Scripts\\python.exe record_room.py

About a minute and a half. The recording stays on this computer: ~/jarvis-data/room-test.npz"""
import json
import os
import threading
import time

import numpy as np
import sounddevice as sd

import echo
from common import DATA, SR

BLOCK = echo.BLOCK
FILE = os.path.join(DATA, "room-test.npz")


class Everything(echo.Loopback):
    """The loopback of the app, which here keeps all it hears and not only the last seconds."""

    def __init__(self):
        super().__init__()
        self.all = []

    def add(self, chunk):
        super().add(chunk)
        self.all.append(np.array(chunk, dtype="float32"))


def _names():
    try:
        return {"mic": sd.query_devices(kind="input")["name"], "speaker": sd.query_devices(kind="output")["name"],
                "api": sd.query_hostapis(sd.query_devices(kind="input")["hostapi"])["name"]}
    except Exception as e:
        return {"devices": repr(e)[:100]}


def _int16(parts):
    return (np.clip(np.concatenate(parts or [np.zeros(1)]), -1, 1) * 32767).astype("int16")


def main(quiet=20, music=35):
    loop = Everything()
    loop.start()
    stream = sd.InputStream(samplerate=SR, channels=1, dtype="float32", blocksize=BLOCK)          # as the app opens it
    stream.start()
    mic, at, marks, on, broken = [], [], {}, [True], []

    def keep():
        try:
            while on[0]:
                block = stream.read(BLOCK)[0][:, 0].copy()
                at.append(loop.total)                         # so much of the loopback was there when this block came
                mic.append(block)
        except Exception as e:
            broken.append(e)

    reader = threading.Thread(target=keep, daemon=True)
    reader.start()

    def part(name, ask, what, seconds):
        input("\n" + ask + " Hazırsan Enter'a bas. ")
        print(what)
        for n in (3, 2, 1):
            print(n, end=" ", flush=True)
            time.sleep(1)
        print("BAŞLA (%d saniye)" % seconds, flush=True)
        marks[name] = [len(mic), 0]
        time.sleep(seconds)
        marks[name][1] = len(mic)
        print("Tamam.")

    part("quiet", "1) Müzik KAPALI olsun.", "5 kere \"hey jarvis\" de, her birinden sonra 2 saniye sus.", quiet)
    part("music", "2) Şimdi laptoptan müzik aç, her zamanki yüksek sesinde.",
         "8 kere \"hey jarvis\" de, her birinden sonra 2 saniye sus. Bağırma, normal söyle.", music)
    on[0] = False
    reader.join(2)
    stream.stop()
    a, b = marks["music"]
    if broken or b - a < 10:
        print("\n⚠️ Mikrofon okunamadı (%s). Jarvis'i kapatıp bir daha dene." % (repr(broken[0])[:80] if broken else "ses gelmedi"))
        return False
    played = np.concatenate(loop.all or [np.zeros(1)])[at[a]:at[b - 1]]
    np.savez_compressed(FILE, mic=_int16(mic), loop=_int16(loop.all), at=np.array(at), marks=json.dumps(marks),
                        info=json.dumps(dict(_names(), latency=float(np.max(stream.latency)), ready=loop.ready)))
    if not len(played) or float(np.max(np.abs(played))) < 0.01:
        print("\n⚠️ Laptoptan müzik sesi gelmedi. Şarkı telefonda ya da başka cihazda çalıyor olabilir: laptopta aç, bir daha dene.")
        return False
    print("\n✅ Kaydedildi. Jarvis'i yeniden aç, sesini bundan öğrenecek.")
    return True


if __name__ == "__main__":
    main()
