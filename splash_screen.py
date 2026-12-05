"""HuT Labs -> KERAMBOT splash screen (PyQt6 port of the Flutter version)."""

import math
import sys

from PyQt6.QtCore import (QEasingCurve, QElapsedTimer, QPointF, QPropertyAnimation,
                          QRectF, Qt, QTimer, pyqtSignal)
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QLinearGradient,
                         QPainter, QPainterPath, QPen, QRadialGradient)
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

DURATION_MS = 6500
FADE_MS = 800
CANVAS_W, CANVAS_H = 460, 340

ORANGE, BLUE = "#EB6028", "#3587BD"
BROWN_LIGHT, BROWN_DARK, GREEN = "#8B5A2B", "#4A2A00", "#7AC143"


# ---------------------------------------------------------------- helpers
def progress(t, start, end):
    return min(max((t - start) / (end - start), 0.0), 1.0)


def cubic_bezier(x1, y1, x2, y2):
    """Same as Flutter's Cubic curve."""
    def axis(a, b, m):
        return 3 * a * (1 - m) ** 2 * m + 3 * b * (1 - m) * m ** 2 + m ** 3

    def curve(x):
        if x <= 0 or x >= 1:
            return min(max(x, 0.0), 1.0)
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if axis(x1, x2, mid) < x:
                lo = mid
            else:
                hi = mid
        return axis(y1, y2, (lo + hi) / 2)

    return curve


ease_out = cubic_bezier(0.0, 0.0, 0.58, 1.0)
ease_in_out_cubic = cubic_bezier(0.645, 0.045, 0.355, 1.0)
ease_out_cubic = cubic_bezier(0.215, 0.61, 0.355, 1.0)
ease_out_back = cubic_bezier(0.175, 0.885, 0.32, 1.275)
fast_out_slow_in = cubic_bezier(0.4, 0.0, 0.2, 1.0)


def elastic_out(x):
    if x <= 0 or x >= 1:
        return min(max(x, 0.0), 1.0)
    return 2 ** (-10 * x) * math.sin((x - 0.1) * 2 * math.pi / 0.4) + 1


def lerp(a, b, f):
    return a + (b - a) * f


def color(value, alpha=1.0):
    c = QColor(value)
    c.setAlphaF(min(max(alpha, 0.0), 1.0))
    return c


def mix(a, b, f):
    a, b = QColor(a), QColor(b)
    return QColor(*(round(lerp(x, y, f)) for x, y in
                    zip(a.getRgb()[:3], b.getRgb()[:3])))


def linear(p1, p2, *stops):
    g = QLinearGradient(QPointF(*p1), QPointF(*p2))
    for pos, c in stops:
        g.setColorAt(pos, QColor(c))
    return QBrush(g)


def oval(p, cx, cy, w, h, brush=None, pen=None):
    p.setBrush(brush if brush is not None else Qt.BrushStyle.NoBrush)
    p.setPen(pen if pen is not None else Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(cx, cy), w / 2, h / 2)


def fill(p, path, brush):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(brush)
    p.drawPath(path)


def stroke(p, path, pen):
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


def around(p, ox, oy, sx=1.0, sy=None, angle=0.0, dx=0.0, dy=0.0):
    """Translate, scale and rotate about the origin (ox, oy)."""
    p.translate(ox + dx, oy + dy)
    p.scale(sx, sx if sy is None else sy)
    p.rotate(angle)
    p.translate(-ox, -oy)


def path_from(start, *cubics, close=True):
    path = QPainterPath(QPointF(*start))
    for c in cubics:
        path.cubicTo(*c)
    if close:
        path.closeSubpath()
    return path


# ---------------------------------------------------------------- HuT graphic
def draw_hut(p, t):
    """Draws in a 100 x 100 coordinate space."""
    morph_raw = progress(t, 3500, 4300)
    morph = ease_in_out_cubic(morph_raw)

    # Ring
    entrance = progress(t, 0, 1200)
    e = fast_out_slow_in(entrance)
    sweep = lerp(0.0, 0.825, e)
    if morph_raw > 0:
        scale, angle = lerp(1.0, 0.6, morph), lerp(-25, -45, morph)
        opacity, dx, dy = 1 - morph, -30 * morph, 60 * morph
        # Flutter applies scale after translate, so the offset is not scaled
    else:
        scale, angle = lerp(1.5, 1.0, e), lerp(180, -25, e)
        opacity, dx, dy = (0.0 if entrance < 0.01 else 1.0), 0, 0
    if opacity > 0 and sweep > 0:
        p.save()
        around(p, 50, 50, scale, angle=angle, dx=dx, dy=dy)
        rect = QRectF(20, 20, 60, 60)
        arc = QPainterPath()
        arc.arcMoveTo(rect, 0)
        arc.arcTo(rect, 0, -360 * sweep)  # negative = clockwise
        pen = QPen(color(mix(ORANGE, BROWN_LIGHT, morph), opacity), lerp(19, 45, morph))
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        stroke(p, arc, pen)
        p.restore()

    # Core dot
    entrance = progress(t, 300, 1100)
    if morph_raw > 0:
        sx, sy = lerp(1.0, 1.8, morph), lerp(1.0, 3.0, morph)
        opacity, dx, dy = 1 - morph, 50 * morph, 30 * morph
    else:
        sx = sy = elastic_out(entrance)
        opacity, dx, dy = (0.0 if entrance < 0.01 else 1.0), 0, 0
    if opacity > 0:
        p.save()
        around(p, 50, 50, sx, sy, dx=dx, dy=dy)
        oval(p, 50, 50, 35, 35, color(mix(BLUE, BROWN_DARK, morph), opacity))
        p.restore()

    # Two bubbles
    # x, y, radius, start, end, entry offset, float period, float amplitude
    bubbles = (
        (72, 28, 8, 600, 1400, (-22, 22), 1500, 3000, (1, -2)),
        (82, 16, 5, 700, 1600, (-32, 34), 1600, 4000, (-1, 2)),
    )
    for x, y, r, start, end, (ex, ey), f0, period, (ax, ay) in bubbles:
        entrance = progress(t, start, end)
        e = ease_out_back(entrance)
        scale, opacity = e, (0.0 if entrance < 0.01 else 1.0)
        dx, dy = ex * (1 - e), ey * (1 - e)
        if entrance >= 1 and morph_raw <= 0:
            wave = math.sin((t - f0) / period * 2 * math.pi)
            dx, dy = ax * wave, ay * wave
        if morph_raw > 0:
            dx = dy = -30 * morph
            scale, opacity = lerp(1.0, 3.0, morph), 1 - morph
        if opacity > 0:
            p.save()
            around(p, x, y, scale, dx=dx, dy=dy)
            oval(p, x, y, 2 * r, 2 * r, color(mix(BLUE, GREEN, morph), opacity))
            p.restore()


# ---------------------------------------------------------------- palm tree
FRONDS = (  # back to front: control point, tip, leaflet length, color
    ((112, 44), (66, 30), 19, "#3E7D12"),
    ((190, 42), (236, 28), 19, "#3E7D12"),
    ((140, 55), (158, 8), 18, "#4C9418"),
    ((122, 48), (104, 12), 18, "#7AC143"),
    ((88, 52), (30, 82), 24, "#5AA823"),
    ((212, 50), (272, 80), 24, "#5AA823"),
    ((90, 92), (32, 142), 22, "#72BC36"),
    ((214, 88), (270, 134), 22, "#72BC36"),
)


def draw_frond(p, control, tip, length, col):
    crown = QPointF(150, 108)
    midrib = QPainterPath(crown)
    midrib.quadTo(control, tip)
    pen = QPen(col, 3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroke(p, midrib, pen)

    count = 15
    for i in range(count):
        t = 0.08 + 0.88 * i / (count - 1)
        u = 1 - t
        point = crown * (u * u) + control * (2 * u * t) + tip * (t * t)
        slope = (control - crown) * (2 * u) + (tip - control) * (2 * t)
        along = slope / math.hypot(slope.x(), slope.y())
        size = length * math.sin(math.pi * (0.12 + 0.82 * t))
        for side in (-1, 1):
            normal = QPointF(-along.y(), along.x()) * side
            raw = normal * 0.8 + along * 0.75 + QPointF(0, 0.35)
            end = point + raw / math.hypot(raw.x(), raw.y()) * size
            a, b = point - along * 3.2, point + along * 3.2
            leaf = QPainterPath(a)
            leaf.quadTo((a + end) / 2 - along * 1.5, end)
            leaf.quadTo((b + end) / 2 + along * 2, b)
            leaf.closeSubpath()
            fill(p, leaf, col)


def draw_palm(p, t):
    green = linear((60, 0), (240, 300), (0, GREEN), (1, "#3E8E00"))
    trunk = path_from((160, 90),
                      (100, 120, 35, 180, 50, 250),
                      (60, 290, 110, 305, 145, 285),
                      (95, 275, 75, 230, 85, 190),
                      (95, 150, 115, 130, 145, 120))
    fill(p, trunk, green)

    for i, (control, tip, length, col) in enumerate(FRONDS):
        sway = QPointF(0, 2.5 * math.sin(t / 280 + i * 0.9))
        draw_frond(p, QPointF(*control) + sway * 0.4, QPointF(*tip) + sway,
                   length, QColor(col))

    for x, y, r in ((139, 117, 10), (160, 118, 10), (150, 125, 10.5)):
        oval(p, x, y, 2 * r, 2 * r, QColor(BROWN_LIGHT), QPen(QColor(BROWN_DARK), 1.5))
        oval(p, x - 3, y - 3, 5, 5, QColor("#C58C5A"))


# ---------------------------------------------------------------- KERAMBOT mark
def draw_coconut(p):
    shell = linear((65, 195), (165, 275), (0, "#A86F3D"), (0.4, "#7A4B23"), (1, BROWN_DARK))
    meat = linear((85, 205), (145, 265), (0, "#FEFCF7"), (0.6, "#F2EAE0"), (1, "#DCD0C0"))
    hollow = linear((100, 220), (130, 250), (0, "#CBBBA8"), (1, "#9F8B78"))

    tail = QPainterPath(QPointF(80, 205))
    tail.quadTo(105, 130, 185, 125)
    tail.quadTo(145, 145, 125, 195)
    tail.closeSubpath()
    fill(p, tail, shell)

    p.save()
    around(p, 115, 235, angle=-35)
    oval(p, 115, 235, 120, 100, shell)
    oval(p, 110, 230, 110, 90, pen=QPen(color("#C58C5A", 0.3), 3))
    oval(p, 118, 232, 96, 76, meat)
    oval(p, 118, 232, 88, 68, meat)
    oval(p, 118, 232, 88, 68, color("#FFFFFF", 0.4))
    oval(p, 119, 230, 64, 50, hollow)
    oval(p, 119, 230, 52, 40, pen=QPen(color("#7A6556", 0.5), 2))
    oval(p, 121, 232, 36, 28, color("#5A4A3A", 0.25))
    shine = QRadialGradient(QPointF(98, 214), 40)
    shine.setColorAt(0, color("#FFFFFF", 0.5))
    shine.setColorAt(1, color("#FFFFFF", 0.0))
    oval(p, 98, 214, 36, 24, QBrush(shine))
    p.restore()

    for x, y, r, a in ((92, 220, 4, 0.2), (88, 228, 2.5, 0.15), (105, 210, 3, 0.25)):
        oval(p, x, y, 2 * r, 2 * r, color("#FFFFFF", a))

    for start, ctrl, end, a in (((70, 230), (90, 215), (110, 205), 0.15),
                                ((75, 245), (95, 235), (115, 225), 0.15),
                                ((85, 258), (105, 248), (125, 240), 0.12)):
        line = QPainterPath(QPointF(*start))
        line.quadTo(*ctrl, *end)
        stroke(p, line, QPen(color("#3D1F0A", a), 1.5))


def draw_kerambot(p, t):
    """Draws in a 300 x 300 coordinate space."""
    pop = ease_out_back(progress(t, 4100, 4900))
    pop_k = ease_out_back(progress(t, 4150, 4950))

    if pop > 0:
        p.save()
        around(p, 150, 100, lerp(0.5, 1.0, pop))
        draw_palm(p, t)
        p.restore()

    if pop_k > 0:
        p.save()
        around(p, 180, 180, lerp(0.5, 1.0, pop_k))
        k = QPainterPath(QPointF(125, 145))
        for point in ((165, 145), (165, 190), (235, 135), (290, 135), (205, 205),
                      (300, 295), (240, 295), (165, 225), (165, 295), (125, 295)):
            k.lineTo(*point)
        k.closeSubpath()
        fill(p, k, linear((0, 0), (300, 300), (0.2, BROWN_LIGHT), (1, BROWN_DARK)))
        p.restore()

    if pop > 0:
        p.save()
        around(p, 115, 235, lerp(0.5, 1.0, pop), angle=lerp(-30, 0, pop))
        draw_coconut(p)
        p.restore()


# ---------------------------------------------------------------- text
def make_font(px, weight=QFont.Weight.Normal, spacing=0.0):
    font = QFont()
    font.setFamilies(["Roboto", "Segoe UI", "Helvetica Neue", "Arial"])
    font.setPixelSize(px)
    font.setWeight(weight)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return font


def draw_runs(p, x, baseline, runs):
    """Draw (text, font, color) pieces side by side."""
    for text, font, col in runs:
        p.setFont(font)
        p.setPen(QColor(col))
        p.drawText(QPointF(x, baseline), text)
        x += QFontMetricsF(font).horizontalAdvance(text)


def runs_width(runs):
    return sum(QFontMetricsF(f).horizontalAdvance(s) for s, f, _ in runs)


def draw_hut_layer(p, t):
    reveal = ease_out(progress(t, 500, 1500))
    sub = ease_out(progress(t, 900, 1700))
    shift, text_dx, text_opacity = 0.0, 10 * (1 - reveal), 1.0
    if t >= 3500:
        morph = ease_in_out_cubic(progress(t, 3500, 4300))
        shift, text_dx = 110 * morph, 50 * morph
        text_opacity = 1 - progress(t, 3500, 4100)

    left = (CANVAS_W - (130 + 8 + 300)) / 2 + shift
    p.save()
    p.translate(left, CANVAS_H / 2 - 65)
    p.scale(1.3, 1.3)
    draw_hut(p, t)
    p.restore()

    if text_opacity <= 0:
        return
    x = left + 138 + text_dx
    title_top = CANVAS_H / 2 - 36
    title = (("HuT", make_font(58, QFont.Weight.Bold, -1.5), "#000000"),
             (" Labs", make_font(58, QFont.Weight.Bold), "#000000"))

    p.save()  # wipe reveal
    p.setOpacity(text_opacity)
    p.setClipRect(QRectF(x, title_top - 10, reveal * 300, 75))
    draw_runs(p, x, title_top + 45, title)
    p.restore()

    subtitle = (("Humanitarian Technology Labs", make_font(17), "#555555"),)
    p.save()
    p.setOpacity(text_opacity * sub)
    p.translate(x, title_top + 72 - 10 * (1 - sub))
    fit = min(1.0, 300 / runs_width(subtitle))
    p.scale(fit, fit)
    draw_runs(p, 0, 0, subtitle)
    p.restore()


def draw_kerambot_layer(p, t):
    top = (CANVAS_H - (260 + 10 + 38)) / 2
    p.save()
    p.translate((CANVAS_W - 260) / 2, top)
    p.scale(260 / 300, 260 / 300)
    draw_kerambot(p, t)
    p.restore()

    prog = ease_out_cubic(progress(t, 4400, 5200))
    if prog <= 0:
        return
    font = make_font(38, QFont.Weight.ExtraBold, 5)
    word = (("KER", font, BROWN_DARK), ("A", font, GREEN), ("MBOT", font, BROWN_DARK))
    width = runs_width(word)
    total = width + 2 * (40 + 15)
    fit = min(1.0, CANVAS_W / total)

    p.save()
    p.setOpacity(prog)
    p.translate(CANVAS_W / 2, top + 270 + 19 + 20 * (1 - prog))
    p.scale(fit, fit)
    x = -total / 2
    for line_x in (x, x + total - 40):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(GREEN))
        p.drawRoundedRect(QRectF(line_x, -1, 40, 2), 1, 1)
    draw_runs(p, x + 55, 14, word)
    p.restore()


# ---------------------------------------------------------------- widget
class SplashScreen(QWidget):
    finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.time_ms = 0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._clock.isValid():
            self._clock.start()
            self._timer.start(16)

    def _tick(self):
        self.time_ms = min(self._clock.elapsed(), DURATION_MS)
        self.update()
        if self.time_ms >= DURATION_MS:
            self._timer.stop()
            self.finished.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing
                         | QPainter.RenderHint.TextAntialiasing)
        p.fillRect(self.rect(), QColor("#FCFCFC"))

        # Centre the 460 x 340 canvas, scaling down only (like BoxFit.scaleDown)
        scale = max(0.01, min(1.0, (self.width() - 24) / CANVAS_W,
                              (self.height() - 24) / CANVAS_H))
        p.translate((self.width() - CANVAS_W * scale) / 2,
                    (self.height() - CANVAS_H * scale) / 2)
        p.scale(scale, scale)

        draw_hut_layer(p, self.time_ms)
        if self.time_ms > 4000:
            draw_kerambot_layer(p, self.time_ms)


def show_next_page(splash, next_page):
    """Cross-fade from the splash to next_page in the same window position."""
    next_page.setGeometry(splash.geometry())
    next_page.setWindowOpacity(0.0)
    next_page.show()
    anim = QPropertyAnimation(next_page, b"windowOpacity", next_page)
    anim.setDuration(FADE_MS)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.Linear)
    anim.finished.connect(splash.close)
    anim.start()


def main():
    app = QApplication(sys.argv)

    # Replace this with your real main window
    home = QLabel("Your next page goes here")
    home.setAlignment(Qt.AlignmentFlag.AlignCenter)
    home.setWindowTitle("KERAMBOT")

    splash = SplashScreen()
    splash.setWindowTitle("KERAMBOT")
    splash.resize(800, 600)
    splash.finished.connect(lambda: show_next_page(splash, home))
    splash.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
