"""The figure in the middle of the HUD: 9000 points of light. They are the ball, and turn into candles, a book, a moon ... while Jarvis
speaks about such things (figures.py). The graphics card draws them out of sight into a picture and the HUD lays it over its own, so the
window itself stays an ordinary one. Without a graphics card (ok is False) the HUD draws the old ball."""
import math

import numpy as np
from PySide6.QtCore import QSize
from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QVector3D

try:
    from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLFramebufferObject, QOpenGLShader, QOpenGLShaderProgram,
                                  QOpenGLVertexArrayObject)
except ImportError:                                               # an installation without this part: Holo.ok is False then
    QOpenGLBuffer = None

from figures import FIGURES, KNOT, N, NERVES, SEEDS, TAU, THREAD, _rng, ball

REACH = 1.8                     # half the width of the picture, in radii of the ball: on their way the points fly far out
MOVE = 1.7                      # seconds from one figure to the next
# how far each leans to him, and how fast it turns; those with a front only sway (0)
POSE = {"ball": (.12, .22), "mind": (.16, .3), "globe": (.3, .45), "city": (.5, 0), "cup": (.3, 0), "book": (.2, 0)}

_POINTS = """attribute vec3 a; attribute vec3 b; attribute vec4 s;
uniform float t, k, live, beat, turn, tilt, px, reach, fly, mind; varying float v, h, spark;
void main() {
 float e = clamp((k - s.x * .38) / .62, 0., 1.); e = e * e * e * (e * (e * 6. - 15.) + 10.);
 vec3 p = mix(a, b, e);
 float w = sin(3.14159 * e) * fly, g = w * (.9 + s.y * 1.7), c = cos(g), q = sin(g);
 p = vec3(c * p.x + q * p.z, p.y, c * p.z - q * p.x) * (1. + w * .22 * s.z);
 p += w * .16 * vec3(sin(s.y * 40. + t * 1.3), sin(s.z * 40. + t * 1.1), sin(s.w * 40. - t));
 float r = length(p) + .0001, n = sin(p.x * 3.1 + t * 1.2) * sin(p.y * 2.7 - t) * sin(p.z * 3.3 + t * .8);
 p += p / r * (n * .16 * live + beat * live * .11 * sin(r * 7. - t * 6.));
 p += .011 * vec3(sin(t * 1.7 + s.x * 60.), cos(t * 1.3 + s.y * 60.), sin(t * 1.9 + s.z * 60.));
 c = cos(turn); q = sin(turn); p = vec3(c * p.x + q * p.z, p.y, c * p.z - q * p.x);
 c = cos(tilt); q = sin(tilt); p = vec3(p.x, c * p.y - q * p.z, c * p.z + q * p.y);
 // a thought: light that runs along a thread now and then, and a knot that lights up
 float own = fract(floor(s.z * NERVES) * .618), run = fract(t / 4.2 + own) * 3.8 - s.y;
 spark = mind * (s.x < KNOT ? .75 * exp(-5. * fract(t / 3.4 + own)) : s.x < THREAD ? step(0., run) * exp(-7. * run) : 0.);
 float z = 3.4 / (3.4 - p.z);
 gl_Position = vec4(p.xy * z / reach, 0., 1.); gl_PointSize = px * (.75 + 1.5 * s.w * s.w * (1. - .6 * mind) + .9 * w + .9 * spark) * z;
 h = .5 + .5 * sin(p.x * 1.9 + t * .7 + sin(p.y * 2.3 - t * .5) * 1.6);
 v = (.34 + .42 * smoothstep(-1., 1., p.z)) * (1. - mind * (s.x < KNOT ? .45 : .1))
  * (.72 + .28 * sin(t * (1. + 2. * s.y) + s.z * 50.)) * (1. + .5 * beat);
}"""
_LIGHT = """uniform vec3 c0, c1, c2; uniform float lum; varying float v, h, spark;
void main() {
 vec2 d = gl_PointCoord - .5; float a = exp(-dot(d, d) * 15.) - .024; if (a <= 0.) discard;
 vec3 c = mix(mix(c1 * 2.1, c0, smoothstep(.05, .6, h)), c2, smoothstep(.62, 1., h));
 gl_FragColor = vec4((c * v * lum + (c2 + .25) * spark * .8) * a, 0.);
}"""
_WHOLE = """attribute vec2 a; varying vec2 q; uniform float reach; void main() { q = a * reach; gl_Position = vec4(a, 0., 1.); }"""
# the soft body of the ball: colours that wander inside it. No rim, no ring and nothing around it, he wanted none of that.
_BODY = """varying vec2 q; uniform vec3 at0, at1, at2, at3, b0, b1, b2, b3; uniform float t;
float soft(vec3 at) { float d = min(1., length(q - at.xy) / at.z); d = cos(1.5708 * d); return d * d; }
void main() {
 vec3 c = b0 * soft(at0) + b1 * soft(at1) + b2 * soft(at2) + b3 * soft(at3);
 float grain = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233)) + t) * 43758.5453) - .5;
 gl_FragColor = vec4(c + step(.004, c.r) * grain / 180., 0.);
}"""


class Holo:
    """go(figure, text) says what the points become; picture(...) gives the next frame."""

    def __init__(self, graphics=True):
        self.ok, self.name, self.k, self.turn, self.tilt, self.live, self.beat, self.body = False, "ball", 0.0, 0.0, .9, .5, 0.0, 0.0
        self.seeds, self.fly, self.mind = SEEDS, 1.0, 0.0
        self.a, self.b = ball() * 2.3, ball()                     # when Jarvis is opened, the light gathers into the ball
        self.fbo, self.known = None, {}
        try:
            if not graphics:
                raise RuntimeError("not tried this time")
            self._open()
            self.ok = True
        except Exception as e:                                    # no graphics card, an old driver: the old ball is drawn
            print("no graphics for the figure:", str(e)[:200], flush=True)

    def _open(self):
        if QOpenGLBuffer is None:
            raise RuntimeError("PySide6 without QtOpenGL")
        self.ctx, self.surface = QOpenGLContext(), QOffscreenSurface()
        if not self.ctx.create():
            raise RuntimeError("no OpenGL")
        self.surface.setFormat(self.ctx.format())
        self.surface.create()
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("OpenGL does not start")
        try:
            self.gl = self.ctx.functions()
            self.vao = QOpenGLVertexArrayObject()
            if self.vao.create():
                self.vao.bind()
            self.points, self.whole = self._program(_POINTS, _LIGHT), self._program(_WHOLE, _BODY)
            self.buf = [self._buffer(d) for d in (self.a, self.b, self.seeds, np.array([-1, -1, 1, -1, -1, 1, 1, 1], np.float32))]
        finally:
            self.ctx.doneCurrent()

    def _program(self, vertex, light):
        p = QOpenGLShaderProgram()
        small = self.ctx.isOpenGLES()                             # the two kinds of OpenGL want another first line
        for name, v in (("NERVES", NERVES), ("KNOT", KNOT), ("THREAD", THREAD)):
            vertex = vertex.replace(name, "%.2f" % v)
        vertex, light = ((("precision highp float;\n" if small else "#version 120\n") + x) for x in (vertex, light))
        if not (p.addShaderFromSourceCode(QOpenGLShader.Vertex, vertex) and p.addShaderFromSourceCode(QOpenGLShader.Fragment, light)
                and p.link()):
            raise RuntimeError("shader: " + p.log())
        return p

    def _buffer(self, data):
        b = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        b.create()
        b.bind()
        b.allocate(data.tobytes(), data.nbytes)
        return b

    def go(self, name, text=""):
        """The points become this figure, from wherever each one is now."""
        name = name if name in FIGURES else "ball"
        if (name, text) == getattr(self, "now", ("ball", "")):
            return
        self.fly = .25 if {self.name, name} == {"ball", "mind"} else 1.0         # he begins to think: a small, quiet change
        self.now, self.name = (name, text), name
        e = np.clip((self.k - self.seeds[:, :1] * .38) / .62, 0, 1)
        self.a = (self.a + (self.b - self.a) * (e ** 3 * (e * (e * 6 - 15) + 10))).astype(np.float32)
        if self.now not in self.known:
            if len(self.known) > 24:
                self.known.clear()
            made = FIGURES[name]() if name in ("ball", "mind") else FIGURES[name](text)
            # (one that is cut out by chance may be a few points short)
            self.known[self.now] = made if len(made) == N else made[_rng.integers(0, len(made), N)]
        self.b, self.k = self.known[self.now], 0.0
        if self.ok and self.ctx.makeCurrent(self.surface):
            for b, d in zip(self.buf, (self.a, self.b)):
                b.bind()
                b.write(0, d.tobytes(), d.nbytes)
            self.ctx.doneCurrent()

    def step(self, dt, live, talk):
        """Everything that moves, dt seconds further. live: how restless the ball is, talk: how loud it is (0..1)."""
        ease, round_ = 1 - math.exp(-dt * 4), self.name in ("ball", "mind", "globe")
        self.beat += (talk - self.beat) * (1 - math.exp(-dt * 11))
        self.live += ((live if self.name == "ball" else .07) - self.live) * ease
        self.mind += ((self.name == "mind") - self.mind) * (1 - math.exp(-dt * 2.6))
        self.body += ({"ball": 1.0, "mind": .2}.get(self.name, 0.0) - self.body) * (1 - math.exp(-dt * 3.2))
        tilt, speed = POSE.get(self.name, (.1, 0))
        self.tilt += (tilt - self.tilt) * ease * .7
        if round_:
            self.turn += speed * dt
        else:
            self.sway = getattr(self, "sway", 0.0) + dt
            self.turn += (round(self.turn / TAU) * TAU + .42 * math.sin(self.sway * .55) - self.turn) * (1 - math.exp(-dt * 2.6))
        self.k = min(1.0, self.k + dt / MOVE)

    def picture(self, radius, t, colours, scale=1.0):
        """A picture of 2 * REACH * radius points of the screen, to be laid over the window (Plus); None when it cannot be made."""
        size = max(64, int(2 * REACH * radius * scale))
        if not self.ok or not self.ctx.makeCurrent(self.surface):
            return None
        try:
            if self.fbo is None or self.fbo.width() != size:
                self.fbo = QOpenGLFramebufferObject(QSize(size, size))
            gl = self.gl
            if not self.fbo.bind():
                return None
            gl.glViewport(0, 0, size, size)
            gl.glClearColor(0, 0, 0, 0)
            gl.glClear(0x4000)
            gl.glEnable(0x0BE2)                                   # blend: light is added to light
            gl.glBlendFunc(1, 1)
            gl.glEnable(0x8642)                                   # the size of a point comes from the program
            gl.glEnable(0x8861)
            c = [QVector3D(*(v / 255. for v in x)) for x in colours]
            if self.body > .01:
                self._soft(c, t)
            p = self.points
            p.bind()
            for name, b, n in (("a", self.buf[0], 3), ("b", self.buf[1], 3), ("s", self.buf[2], 4)):
                b.bind()
                p.enableAttributeArray(name)
                p.setAttributeBuffer(name, 0x1406, 0, n)
            for name, v in (("t", t % 3600), ("k", self.k), ("live", self.live), ("beat", self.beat), ("turn", self.turn % TAU),
                            ("tilt", self.tilt), ("fly", self.fly), ("mind", self.mind),
                            ("px", max(2.4, radius * .021) * scale), ("reach", REACH),
                            ("lum", {"ball": .62, "mind": .8}.get(self.name, .66))):
                p.setUniformValue1f(name, float(v))
            for i in range(3):
                p.setUniformValue("c%d" % i, c[i])
            gl.glDrawArrays(0, 0, N)
            p.release()
            self.fbo.release()
            img = self.fbo.toImage()
            img.setDevicePixelRatio(scale)
            return img
        finally:
            self.ctx.doneCurrent()

    def _soft(self, c, t):
        p, a = self.whole, self.body * (.9 + .35 * self.beat)
        r = 1 + .03 * math.sin(t * 1.4) + .05 * self.beat
        p.bind()
        self.buf[3].bind()
        p.enableAttributeArray("a")
        p.setAttributeBuffer("a", 0x1406, 0, 2)
        p.setUniformValue1f("reach", REACH)
        p.setUniformValue1f("t", float(t % 60))
        p.setUniformValue("at0", QVector3D(0, 0, r * 1.02))
        p.setUniformValue("b0", c[0] * (.36 * a))
        for i in range(3):
            w = t * .55 * (.7 + .35 * i) + i * 2.1
            p.setUniformValue("at%d" % (i + 1), QVector3D(math.cos(w) * r * .3, -math.sin(w * 1.3 + i) * r * .3,
                                                          r * (.6 + .06 * math.sin(t + i))))
            p.setUniformValue("b%d" % (i + 1), c[i] * ((.42, .7, .3)[i] * a))
        self.gl.glDrawArrays(5, 0, 4)
        p.release()


