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
        a = make() if name in ("ball", "mind") else make("19") if name in ("book", "words") else make("")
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


def solid(out):
    """The window at a scale of 125%, as on his laptop: may anything that is behind it shine through? grab() paints anew, so this looks at
    what is really on the screen."""
    import time
    import numpy as np
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    import jarvis_hud as h
    h.fetch_status = lambda: {"alerts": [[time.time() - 100 * i, "a line that needs two rows in this narrow box"] for i in range(9)]}
    app = QApplication(sys.argv)

    class Screen(h.QGuiApplication):
        @staticmethod
        def primaryScreen():
            return type("S", (), {"availableGeometry": lambda self: QRect(0, 0, 1161, 777)})()
    h.QGuiApplication = Screen
    ctl = type("C", (), {"state": {"ui": "idle", "level": 0.0, "caption": None}, "on_click_talk": lambda self: None})()
    w = h.HUD(ctl)
    w.show()
    out["ratio"], out["least"] = w.devicePixelRatioF(), []
    for text in ("", "The exam is close, sir.", "Bitcoin is quiet."):
        if text:
            ctl.state.update(ui="speaking", caption=(text, time.time(), 9.0))
        end = time.time() + .9
        while time.time() < end:
            app.processEvents()
            time.sleep(.004)
        for x, y in ((0, 0), (700, 0), (0, 400), (700, 400)):     # the screen of the test is smaller than the window
            img = app.primaryScreen().grabWindow(w.winId(), x, y, 460, 376).toImage()
            img = img.convertToFormat(img.Format.Format_ARGB32)
            a = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), -1, 4)
            out["least"].append(int(a[:, :, 3].min()))
            out["seen"] = [img.width(), img.height()]


def window(out):
    import time
    from PySide6.QtCore import QRect, QRectF
    from PySide6.QtWidgets import QApplication
    import jarvis_hud as h
    now = time.time()
    data = {"bingx": {"equity": "1,128.40", "balance": "96.10", "positions": [
        {"symbol": "DOGE-USDT", "side": "SHORT", "leverage": 4, "pnl": 3.21, "pnl_pct": 6.4}]},
        "curve": [[now - 90000, 900.0], [now - 50000, 1200.0], [now - 9000, 1100.0]], "lines": {"BTC": [0, 40, 99]},
        "today": [["Studied", "2 h 05 min"], ["Outside", "5°, clear sky"]],
        "exams": [{"name": "Algebra", "ts": now + 5 * 86400, "days": 5}, {"name": "Without a time", "days": 9}],
        "tasks": [{"text": "Buy eggs"}], "talk": [{"t": now - 60, "via": "wa", "u": "hi", "a": "hello"}],
        "market": [{"symbol": "C%d" % i if i else "BTC", "price": "94,210", "change_pct": None if i == 1 else 1.2} for i in range(24)],
        "alerts": [[now - 7000, "an older one"], [now - 6000, "a newer one"]]}
    h.fetch_status = lambda: data
    logged = []
    h.cards.log = lambda *a: logged.append(" ".join(map(str, a)))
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
    m = w.card_bingx
    out["track"] = [len(m.track), m.track[0][1], len(m.course), round(m.value, 2)]
    m.set_data(data["bingx"])
    m.set_data({"equity": "-"})
    m.set_data(None)
    out["track again"] = len(m.track)
    m.set_data(dict(data["bingx"], equity=1200))
    m.step(.5)
    out["runs to it"] = round(m.value, 2)
    for _ in range(20):
        m.step(.5)
    out["runs to it"] = [out["runs to it"], m.value]
    m.set_data(data["bingx"], data["curve"])
    empty = type(m)()                                             # 31 Dec: he had taken his money out, and every frame failed
    empty.setFixedSize(460, 400)
    empty.track.extend([(now - 500, 0.0), (now, 0.0)])
    empty.set_data({"equity": 0.0, "balance": 0.0, "positions": []})
    empty.grab()
    out["empty"] = empty.failed
    empty.set_data({"equity": 5, "positions": [{"symbol": "X", "pnl": "?"}]})
    empty.grab()
    out["broken"] = [bool(empty.failed), sum("box BingX" in x for x in logged)]
    empty.grab()
    out["broken"].append(sum("box BingX" in x for x in logged))
    out["old lines"] = [list(w.log.items), len(w.stage.words), [x.split("  ")[1] for x in w.notices.items]]
    pic = {n: x.grab().toImage() for n, x in w.cards.items()}
    red = lambda img, x0, y0, x1, y1: sum(img.pixelColor(x, y).red() > 200 for x in range(x0, x1) for y in range(y0, y1))      # noqa: E731
    out["drawn"] = {"course": red(pic["bingx"], 20, 100, 200, 320), "its end": red(pic["bingx"], 380, 100, 440, 320),
                    "price": red(pic["market"], 106, 42, 340, 86),
                    "no price line": red(pic["market"], 106, 90, 340, 132), "bar": red(pic["exam"], 300, 66, 440, 74),
                    "day": red(pic["today"], 300, 40, 460, 70)}
    down = type("Down", (), {"y": lambda self: -120, "angleDelta": lambda self: self, "accept": lambda self: None})
    w.card_market.wheelEvent(down())
    out["wheel"] = [w.card_market.first, w.card_market.shown]
    w.card_market.first = 99
    w.card_market.grab()
    out["wheel"].append(w.card_market.first)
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
    out["on top"] = w.notices.items[-1].split("  ")[1]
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
    ball, w.holo = w.holo, None
    w.light_up(time.time())
    h.QMenu = type("Menu", (), {"__init__": lambda self, *a: None, "setStyleSheet": lambda self, s: None, "addAction": lambda self, s: s,
                                "exec": lambda self, pos: "Quit"})
    ctl.on_quit = lambda: out["trial"].append(os.path.exists(h.TRIAL))
    w.show_menu(None)                                             # he quits in the first seconds: nothing was wrong with the card
    w.holo = ball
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
    elif sys.argv[1] == "solid":
        solid(out)
    else:
        app = QApplication(sys.argv)                              # letters need one
        figures_and_light(out)
        ground(out)
        app.quit()
    print("RESULT " + json.dumps(out), flush=True)
    os._exit(0)


# ---------------------------------------------------------------- the tests
def look(what, tmp_path_factory, **more):
    home = str(tmp_path_factory.mktemp("home"))
    env = dict(os.environ, HOME=home, USERPROFILE=home, QT_QPA_PLATFORM="offscreen", **more)
    got = subprocess.run([sys.executable, os.path.abspath(__file__), what], env=env, capture_output=True, text=True, timeout=120)
    lines = [x for x in got.stdout.splitlines() if x.startswith("RESULT ")]
    assert "Traceback" not in got.stderr, got.stderr[-3000:]      # what goes wrong while painting is only printed by Qt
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


def test_nothing_shines_through_the_window(tmp_path_factory):
    """31 Dec: "a white line right across the screen". Two parts met in the middle of a row of dots, and it was half transparent."""
    got = look("solid", tmp_path_factory, QT_SCALE_FACTOR="1.25")
    assert got["ratio"] == 1.25 and set(got["least"]) == {255}, got


def test_every_figure_is_made_of_the_same_points(drawn):
    assert len(drawn["shapes"]) == 14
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
    assert shown["lit"] == {"bingx": [1, 0], "exam": [0, 1], "tasks": [0, 1], "market": [0, 1], "today": [0, 1]}
    assert shown["words"] == SAID.split() and shown["inside"]
    assert shown["steps back"][0] > shown["steps back"][1]
    assert shown["over"] == ["ball", 0, [0.0] * 5]


def test_what_needs_him(shown):
    assert shown["alert"] == ["warn", 1, True, 0.0] and shown["no alert"] == "DOGE is close to its stop."
    assert shown["old line"] is None                              # what was said while the window was closed starts no scene


def test_what_is_in_the_boxes(shown):
    drawn = shown["drawn"]
    assert drawn["course"] > 200 and drawn["its end"] > 50 and drawn["price"] > 150 and drawn["no price line"] == 0, drawn
    assert drawn["bar"] > 100 and drawn["day"] > 50, drawn
    assert shown["wheel"] == [1, 7, 17]                           # one row down, seven fit, and it ends with the last one


def test_an_empty_account_and_a_number_that_is_none(shown):
    assert shown["empty"] == "" and shown["broken"] == [True, 1, 1]             # said once in the log, not sixty times a second


def test_there_is_no_list_of_what_was_said(shown):
    """31 Dec: "what he says stands under the orb, the log is needless". Old lines start no scene, the old alerts keep their list."""
    lines, words, alerts = shown["old lines"]
    assert lines == ["You (WhatsApp): hi", "Jarvis: hello"] and words == 0 and alerts == ["an older one", "a newer one"]
    assert shown["on top"].endswith("DOGE is close to its stop.")


def test_a_graphics_driver_that_fails_takes_jarvis_down_only_once(shown):
    assert shown["trial"] == [True, False, True, False, False, 0.0, False]


def test_the_window_is_laid_out(shown):
    assert shown["fits"] and not shown["cards moved over"]
    assert shown["track"] == [1, 1128.4, 3, 1128.4] and shown["track again"] == 1
    assert shown["runs to it"] == [1164.2, 1200.0]                # the big number runs to its new value
    assert shown["small"] == [200, "mini", False, True] and shown["full"] == [1536, "full", True] and shown["old ball"]


if __name__ == "__main__":
    main()
