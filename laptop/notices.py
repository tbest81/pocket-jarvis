"""WhatsApp alerts on the laptop: the server sends each proactive WhatsApp message here too (pc_remote /notify).
It slides in at the top of the screen in Jarvis's own red bubble, with a short chime, whether the HUD is open,
behind other windows, minimised or shrunk to the small orb, and it is kept in the HUD's small notifications box
under the JARVIS title (scroll it with the mouse wheel)."""
import html
import threading

URGENT = "\U0001F6A8"
RATE = 44100


def attach(bridge, hud, bubble):
    bridge.notify.connect(lambda text: popup(bubble, hud, text))


def split(text):
    """(title, body): a one-line alert has no title, a longer one uses its first line as the title."""
    lines = (text or "").strip().splitlines() or [""]
    if len(lines) == 1:
        return "", lines[0][:300]
    return lines[0][:80], "\n".join(lines[1:])[:300]


def as_html(text):
    title, body = split(text)
    body = html.escape(body).replace("\n", "<br>")
    # always inside a tag, so the label reads it as rich text and shows "&lt;" as "<"
    return "<span>%s</span>" % (("<b>%s</b><br>%s" % (html.escape(title), body)) if title else body)


def seconds(text):
    return 15 if text.startswith(URGENT) else 8


def chime_wave(urgent=False):
    """Two soft notes (three for urgent ones), faded in and out so they never click."""
    import numpy as np
    notes = [880.0, 1318.5] + ([1760.0] if urgent else [])
    parts = []
    for f in notes:
        t = np.arange(int(RATE * 0.13)) / RATE
        env = np.minimum(1.0, t / 0.01) * np.exp(-t * 18)
        parts.append(0.22 * env * np.sin(2 * np.pi * f * t))
    return np.concatenate(parts).astype("float32")


def chime(urgent=False):
    def play():
        try:
            import sounddevice as sd
            sd.play(chime_wave(urgent), RATE)
        except Exception:
            pass                                    # no sound device: the bubble alone is enough
    threading.Thread(target=play, daemon=True).start()


def popup(bubble, hud, text):
    bubble.show_text(as_html(text), seconds(text))
    chime(text.startswith(URGENT))
    box = getattr(hud, "notices", None) or hud.log
    box.push(" ".join(text.split())[:300])
