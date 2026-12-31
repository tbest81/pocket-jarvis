"""The window itself, with the real PySide6 in a process of its own (the other tests put a fake one in its place). Where PySide6 is not
installed these tests are left out; without a graphics card the points of light are, and the old ball is looked at."""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAID = "Your trade is in profit, sir, and nothing else needs you before the evening."


# ---------------------------------------------------------------- what runs in the other process
def figures_and_light(out):
    import numpy as np
    import figures
    import holo
    out["shapes"] = {}
    for name, make in figures.FIGURES.items():
        a = make() if name in ("ball", "vortex") else make("19") if name in ("book", "words") else make("")
        out["shapes"][name] = [len(a), bool(np.isfinite(a).all()), float(np.abs(a).max()), a.shape[1], str(a.dtype)]
    up, down = figures.candles(), figures.candles("down")
    rise = lambda a: float(a[a[:, 0] > .8][:, 1].mean() - a[a[:, 0] < -.8][:, 1].mean())                      # noqa: E731
    out["candles"] = [rise(up), rise(down)]
    out["book"] = [[float(f(figures.book(x)[:, 1])) for f in (np.min, np.max)] for x in ("19", "")]

    h = holo.Holo()
    out["graphics"] = h.ok
    for _ in range(200):
        h.step(.02, .5, 0)
    h.go("candles")
    for _ in range(30):
        h.step(.02, .5, 0)

    def where():                                                  # as the graphics card works it out
        e = np.clip((h.k - h.seeds[:, :1] * .38) / .62, 0, 1)
        return h.a + (h.b - h.a) * (e ** 3 * (e * (e * 6 - 15) + 10))
    before = where()
    h.go("moon")                                                  # on their way to the candles: no point may jump
    out["jump"] = float(np.abs(where() - before).max())
    h.go("moon")
    out["again"] = h.k
    h.step(.5, .5, 0)
    k = h.k
    h.go("moon")
    out["restarted"] = h.k != k
    h.go("no such figure")
    out["unknown"] = h.name
    for i in range(60):
        h.go("words", str(i))
    out["kept"] = len(h.known)
    h.go("ball")
    for _ in range(200):
        h.step(.02, .5, 0)
    colours = ((235, 18, 32), (78, 6, 10), (255, 70, 56))
    img = h.picture(100, 1.0, colours, 1.25)
    if img is not None:
        n = img.height()
        a = np.frombuffer(img.constBits(), np.uint8).reshape(n, -1, 4)         # blue, green, red; nothing in it covers anything (alpha 0)
        out["light"] = [n, int((a[:, :, 2] > 40).sum()), int(a[:4].max()), int(a[n // 2, n // 2, 2]),
                        bool(a[:, :, 0].max() > a[:, :, 2].max()), int(a[:, :, 3].max())]
        h.go("candles")
        for _ in range(200):
            h.step(.02, .5, 0)
        img = h.picture(100, 1.0, colours, 1.25)
        out["points"] = int((np.frombuffer(img.constBits(), np.uint8).reshape(n, -1, 4)[:, :, 2] > 40).sum())


def ground(out):
    import numpy as np
    from backdrop import Backdrop
    once, twice = Backdrop(400, 300, 1.25, [1, 2, 3, 4]), Backdrop(400, 300, 1.25, [1, 2, 3, 4])
    once.move(9.0)
    for t in (1.0, 5.5, 9.0):
        twice.move(t)
    out["leftovers"] = int((once.now != twice.now).sum())
    out["waves"] = int((once.now != once.still).sum())
    out["size"] = [once.w, once.h]
    b = Backdrop(60, 20, 1.0, [1, 2, 3, 4])                       # so low that the waves leave it: they stay inside
    b.move(3.0)
    out["solid"] = bool((np.asarray(once.now) >> 24 == 255).all())


def window(out):
    import time
    from PySide6.QtCore import QRect, QRectF
    from PySide6.QtWidgets import QApplication
    import jarvis_hud as h
    now = time.time()
    data = {"bingx": {"equity": "1,128.40", "balance": "96.10", "positions": [
        {"symbol": "DOGE-USDT", "side": "SHORT", "leverage": 4, "pnl": 3.21, "pnl_pct": 6.4}]},
        "exams": [{"name": "Algebra", "ts": now + 5 * 86400, "days": 5}], "tasks": [{"text": "Buy eggs"}],
        "market": [{"symbol": "BTC", "price": "94,210", "change_pct": 1.2}], "talk": [], "alerts": []}
    h.fetch_status = lambda: data
    app = QApplication(sys.argv)

    class Screen(h.QGuiApplication):
        @staticmethod
        def primaryScreen():
            return type("S", (), {"availableGeometry": lambda self: QRect(0, 0, 1536, 912)})()
    h.QGuiApplication = Screen
    ctl = type("C", (), {"state": {"ui": "idle", "level": 0.0, "caption": None}, "on_click_talk": lambda self: None})()
    w = h.HUD(ctl)
    w.show()

    def run(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(.004)
    run(1.6)
    out["trial"] = [os.path.exists(h.TRIAL)]
    works = w.holo.ok
    out["track"] = [len(w.card_bingx.track), w.card_bingx.track[0][1]]
    w.card_bingx.set_data(data["bingx"])
    w.card_bingx.set_data({"equity": "-"})
    w.card_bingx.set_data(None)
    out["track again"] = len(w.card_bingx.track)
    w.card_bingx.set_data(data["bingx"])
    out["cards moved over"] = any(w.free.intersects(QRect(c.geometry())) for c in (*w.cards.values(), w.notices))
    m = w.middle()
    c, r = w.orb_center(), w.orb_radius()
    out["fits"] = m.contains(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r + w.TEXT_H))
    quiet = w.grab().toImage()
    ctl.state.update(ui="speaking", level=.5, caption=(SAID, time.time(), 2.0))
    run(1.9)
    out["lit"] = {n: [round(x.lit), round(x.back)] for n, x in w.cards.items()}
    out["words"] = [x[2] for x in w.laid[1]]
    out["inside"] = all(abs(x[0]) < m.width() / 2 for x in w.laid[1])
    busy = w.grab().toImage()
    spot = w.card_market.geometry().topLeft()
    out["steps back"] = [img.pixelColor(spot.x() + 40, spot.y() + 57).lightness() for img in (quiet, busy)]
    ctl.state.update(ui="idle", level=0.0, caption=None)
    run(3.4)
    out["over"] = [w.stage.figure, len(w.stage.words), [round(x.lit + x.back, 1) for x in w.cards.values()]]
    w.log.push("Jarvis: an old line about Bitcoin.", at="10:00")
    out["old line"] = w.stage.answer
    w.notices.push(h.URGENT + " DOGE is close to its stop.")
    run(.6)
    out["alert"] = [w.stage.mood, round(w.card_bingx.lit), w.card_bingx.amber > .5, w.card_market.amber]
    w.notices.push("New mail from somebody")
    run(.1)
    out["no alert"] = " ".join(x[0] for x in w.stage.words)
    w.toggle_mode()
    run(.3)
    out["small"] = [w.width(), w.mode, w.card_bingx.isVisible(), w.grab().toImage().pixelColor(100, 100).red() > 20]
    w.toggle_mode()
    run(.3)
    out["full"] = [w.width(), w.mode, w.card_bingx.isVisible()]
    end = w.trial + 1
    while time.time() < end:
        run(.2)
    out["trial"] += [os.path.exists(h.TRIAL), w.holo.ok == works]
    open(h.TRIAL, "w").close()                                    # Jarvis went down while the graphics card was tried
    w.light_up(time.time())
    out["trial"] += [os.path.exists(h.TRIAL), w.holo.ok, w.trial]
    run(.2)                                                       # without the graphics card: the old ball in the same place
    dot = w.grab().toImage().pixelColor(int(c.x()), int(c.y()))
    out["old ball"] = dot.red() > 60


def main():
    sys.path.insert(0, HERE)
    out = {}
    try:
        import numpy  # noqa: F401
        from PySide6.QtGui import QGuiApplication  # noqa: F401
    except ImportError:
        return print("RESULT null")
    from PySide6.QtWidgets import QApplication
    if sys.argv[1] == "window":
        window(out)
    else:
        app = QApplication(sys.argv)                              # letters need one
        figures_and_light(out)
        ground(out)
        app.quit()
    print("RESULT " + json.dumps(out), flush=True)
    os._exit(0)


# ---------------------------------------------------------------- the tests
def look(what, tmp_path_factory):
    home = str(tmp_path_factory.mktemp("home"))
    env = dict(os.environ, HOME=home, USERPROFILE=home, QT_QPA_PLATFORM="offscreen")
    got = subprocess.run([sys.executable, os.path.abspath(__file__), what], env=env, capture_output=True, text=True, timeout=120)
    lines = [x for x in got.stdout.splitlines() if x.startswith("RESULT ")]
    assert lines, got.stdout[-500:] + got.stderr[-3000:]
    out = json.loads(lines[-1][7:])
    if out is None:
        pytest.skip("PySide6 is not installed here")
    return out


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    return look("drawing", tmp_path_factory)


@pytest.fixture(scope="module")
def shown(tmp_path_factory):
    return look("window", tmp_path_factory)


def test_every_figure_is_made_of_the_same_points(drawn):
    assert len(drawn["shapes"]) == 13
    for name, (n, finite, far, wide, kind) in drawn["shapes"].items():
        assert finite and far < 1.7 and wide == 3 and kind == "float32" and 8000 < n <= 9000, name
        assert n == 9000 or name in ("moon", "city", "globe"), name                               # those are cut out by chance


def test_the_candles_go_the_way_the_money_goes(drawn):
    up, down = drawn["candles"]
    assert up > .5 and down < -.5
    assert drawn["book"][0][0] < -.6 and drawn["book"][0][1] > .3   # the number stands over the book, which lies lower then
    assert -.4 < drawn["book"][1][0] and drawn["book"][1][1] < .1


def test_the_points_never_jump(drawn):
    assert drawn["jump"] < 1e-5 and drawn["again"] == 0 and not drawn["restarted"]
    assert drawn["unknown"] == "ball" and drawn["kept"] <= 25


def test_the_light(drawn):
    if not drawn["graphics"]:
        pytest.skip("no graphics card here")
    size, bright, edge, middle, not_red, covers = drawn["light"]
    assert size == 450 and bright > 10000 and edge == 0 and middle > 60 and not not_red and covers == 0
    assert drawn["points"] > 4000                                  # 8400; 700 when each point is only as big as a dot


def test_the_waves_leave_nothing_behind(drawn):
    assert drawn["leftovers"] == 0 and 2000 < drawn["waves"] < 20000 and drawn["size"] == [500, 375] and drawn["solid"]


def test_the_card_he_speaks_about_is_lit(shown):
    assert shown["lit"] == {"bingx": [1, 0], "exam": [0, 1], "tasks": [0, 1], "market": [0, 1], "log": [0, 1]}
    assert shown["words"] == SAID.split() and shown["inside"]
    assert shown["steps back"][0] > shown["steps back"][1]
    assert shown["over"] == ["ball", 0, [0.0] * 5]


def test_what_needs_him(shown):
    assert shown["alert"] == ["warn", 1, True, 0.0] and shown["no alert"] == "DOGE is close to its stop."
    assert shown["old line"] is None                              # what was said while the window was closed starts no scene


def test_a_graphics_driver_that_fails_takes_jarvis_down_only_once(shown):
    assert shown["trial"] == [True, False, True, False, False, 0.0]


def test_the_window_is_laid_out(shown):
    assert shown["fits"] and not shown["cards moved over"]
    assert shown["track"] == [1, 1128.4] and shown["track again"] == 1
    assert shown["small"] == [200, "mini", False, True] and shown["full"] == [1536, "full", True] and shown["old ball"]


if __name__ == "__main__":
    main()
