"""FreeLog design system: the palette sampled from the design mockups, a mini vector icon set, and ``Card`` - a widget that paints in *design coordinates* (the pixel sizes of the
1672x941 mockup) scaled to whatever size it gets, mirrored automatically for right-to-left. Every paint is guarded: a drawing bug can never take the application down."""
from __future__ import annotations

import logging
import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QConicalGradient, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt5.QtWidgets import QWidget

log = logging.getLogger("worktracker.fl")
SKY, BLUE, DEEP, CYAN = "#0088FE", "#1E6BFF", "#0035FF", "#01DAFD"
GREEN, GREEN2, ORANGE, PURPLE, RED, GOLD = "#01CF9A", "#13BD86", "#FD714B", "#853FFC", "#FF4D6D", "#FFC83D"
TXT, TXT2, MUT = "#FFFFFF", "#C7D5FA", "#8DA3DB"
CAT = {"focus": (SKY, "#0045E6"), "meet": (GREEN, "#0A9F7A"), "admin": ("#9F6BFF", "#5B2BD6"), "idle": ("#9AA8CF", "#5C6BA0"), "peak": ("#FFA24B", ORANGE)}
TAGS = [("#2A1FB8", "#BDB2FF"), ("#06B78A", "#FFFFFF"), ("#0A2FC4", "#A9C2FF"), ("#B8327A", "#FFC2E3"), ("#B87A12", "#FFE2A8")]
W_NORMAL, W_MED, W_SEMI, W_BOLD = 50, 57, 63, 75


def is_rtl_text(s: str) -> bool:
    """True when the first strong character is Persian / Arabic / Hebrew - such text must hug the right edge even in a left-to-right interface."""
    import unicodedata
    for ch in str(s):
        b = unicodedata.bidirectional(ch)
        if b in ("R", "AL"):
            return True
        if b == "L":
            return False
    return False


def draw_flags(align) -> int:
    """Flags for QPainter.drawText as one plain int: the alignment, centred vertically, and ``AlignAbsolute`` so that Left / Right always mean the physical left / right edge (Qt otherwise swaps them in
    right-to-left windows). Only documented, long-standing flags are used - nothing that may be missing from a PyQt5 build."""
    absolute = getattr(Qt, "AlignAbsolute", None)
    return int(align) | int(Qt.AlignVCenter) | (int(absolute) if absolute is not None else 0)


def ltr(s: str) -> str:
    """Keep numbers like ``100 / 1`` or ``-99%`` in their natural order inside right-to-left text."""
    return "\u202a" + str(s) + "\u202c"


def qc(h: str, a: int = 255) -> QColor:
    c = QColor(h)
    c.setAlpha(a)
    return c


def font(px: float, w: int = W_MED) -> QFont:
    f = QFont()
    f.setPixelSize(max(6, int(round(px))))
    f.setWeight(w)
    return f


# ----------------------------------------------------------------------------- icons (24x24 unit space)
ICONS = {
    "home": "M3 11 L12 4 L21 11 M5 10 L5 20 L10 20 L10 14 L14 14 L14 20 L19 20 L19 10", "tasks": "R4 4 16 16 3;M8 12 L11 15 L16 9", "folder": "M3 7 L10 7 L12 9 L21 9 L21 19 L3 19 Z",
    "calendar": "R4 5 16 15 2;M4 10 L20 10;M8 3 L8 7;M16 3 L16 7", "clock": "O12 12 9;M12 7 L12 12 L15 14", "pie": "O12 12 9;M12 3 L12 12 L19 17",
    "users": "O9 8 3.5;M2 20 C2 15 5 14 9 14 C13 14 16 15 16 20;O17 7 2.5;M17 13 C20 13 22 15 22 19", "chart": "M4 20 L4 12 L8 12 L8 20 M10 20 L10 6 L14 6 L14 20 M16 20 L16 10 L20 10 L20 20",
    "gear": "O12 12 3;O12 12 8;M12 2 L12 4;M12 20 L12 22;M2 12 L4 12;M20 12 L22 12;M5 5 L6.5 6.5;M17.5 17.5 L19 19;M19 5 L17.5 6.5;M6.5 17.5 L5 19", "info": "O12 12 9;M12 11 L12 17;O12 7.6 0.5",
    "search": "O11 11 7;M16 16 L21 21", "bell": "M6 17 L6 11 C6 7 9 5 12 5 C15 5 18 7 18 11 L18 17 L20 19 L4 19 Z;M10 21 L14 21",
    "moon": "M20 14 C17 15 12 14 11 9 C10 7 11 5 12 4 C7 4 4 8 4 12 C4 17 8 21 13 21 C16 21 19 18 20 14 Z", "check": "M5 12 L10 17 L19 7",
    "star": "M12 3 L14.6 9 L21 9.5 L16 14 L17.8 20.5 L12 17 L6.2 20.5 L8 14 L3 9.5 L9.4 9 Z", "play": "M8 5 L19 12 L8 19 Z",
    "reset": "M20 12 C20 16 16 20 12 20 C8 20 4 16 4 12 C4 8 8 4 12 4 C14 4 16 5 17 7;M17 3 L17 7 L13 7", "camera": "R3 7 18 13 3;O12 13.5 3.5;M8 7 L9.5 4 L14.5 4 L16 7",
    "wave": "M2 12 L6 12 L8 5 L11 19 L14 8 L16 12 L22 12", "shield": "M12 3 L20 6 L20 12 C20 17 16 20 12 21 C8 20 4 17 4 12 L4 6 Z;M8.5 12 L11 14.5 L16 9.5",
    "video": "R3 6 12 12 3;M15 10 L21 7 L21 17 L15 14 Z", "rocket": "M12 3 C16 5 18 9 17 14 L12 19 L7 14 C6 9 8 5 12 3 Z;O12 10 1.6;M7 16 L4 20;M17 16 L20 20",
    "plus": "M12 5 L12 19 M5 12 L19 12", "arrow": "M5 12 L19 12 M13 6 L19 12 L13 18", "chev_l": "M15 5 L8 12 L15 19", "chev_r": "M9 5 L16 12 L9 19",
    "dollar": "M12 3 L12 21 M16 7 C16 4 8 4 8 8.5 C8 12.5 16 11 16 15.5 C16 20 8 20 8 16.5", "crown": "M3 8 L8 13 L12 5 L16 13 L21 8 L19 19 L5 19 Z",
    "close": "M6 6 L18 18 M18 6 L6 18", "min": "M5 12 L19 12", "max": "R6 6 12 12 1", "board": "R3 4 18 16 3;M9 4 L9 20;M15 4 L15 20",
    "grip": "O9 6 1;O15 6 1;O9 12 1;O15 12 1;O9 18 1;O15 18 1", "doc": "R5 3 14 18 2;M8 9 L16 9;M8 13 L16 13;M8 17 L13 17", "flag": "M5 21 L5 4 L19 4 L16 9 L19 14 L5 14", "lines": "M4 7 L20 7 M4 12 L20 12 M4 17 L14 17",
}
_PATHS: Dict[str, QPainterPath] = {}


_TOK = re.compile(r"[A-Za-z]|-?\d+(?:\.\d+)?")


ARGS = {"O": 3, "R": 5, "M": 2, "L": 2, "C": 6, "Z": 0}


def icon_commands(name: str):
    """The icon as (command, [numbers]) pairs; raises ValueError for an unknown command or a wrong number of arguments (a pure function: this is what the tests check)."""
    out = []
    for seg in ICONS.get(name, "").split(";"):
        t = _TOK.findall(seg)
        i = 0
        while i < len(t):
            c = t[i]
            if c not in ARGS:
                raise ValueError(f"{name}: unknown command {c!r}")
            nums = t[i + 1:i + 1 + ARGS[c]]
            if len(nums) != ARGS[c] or any(not re.match(r"-?\d", x) for x in nums):
                raise ValueError(f"{name}: {c} needs {ARGS[c]} numbers")
            out.append((c, [float(x) for x in nums])); i += 1 + ARGS[c]
    return out


def icon_path(name: str) -> QPainterPath:
    """Build the path of an icon from its command stream. Letters may be glued to numbers (``O12 12 9``)."""
    if name in _PATHS:
        return _PATHS[name]
    path = QPainterPath()
    try:
        for c, n in icon_commands(name):
            if c == "O": path.addEllipse(QPointF(n[0], n[1]), n[2], n[2])
            elif c == "R": path.addRoundedRect(QRectF(n[0], n[1], n[2], n[3]), n[4], n[4])
            elif c == "M": path.moveTo(n[0], n[1])
            elif c == "L": path.lineTo(n[0], n[1])
            elif c == "C": path.cubicTo(n[0], n[1], n[2], n[3], n[4], n[5])
            elif c == "Z": path.closeSubpath()
    except ValueError:
        log.warning("bad icon definition: %s", name, exc_info=True)
    _PATHS[name] = path
    return path


def draw_icon(p: QPainter, name: str, x: float, y: float, s: float, color: str = TXT, width: float = 1.7, fill: bool = False, alpha: int = 255) -> None:
    p.save()
    p.translate(x, y)
    p.scale(s / 24.0, s / 24.0)
    pen = QPen(qc(color, alpha), width)
    pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(QBrush(qc(color, alpha)) if fill else Qt.NoBrush)
    p.drawPath(icon_path(name))
    p.restore()


# ----------------------------------------------------------------------------- shared painting
TINT_MAP = {"blue": ((14, 52, 150, 150), (0, 14, 62, 220), "#2F6BFF"), "green": ((0, 130, 110, 170), (8, 38, 100, 205), "#2FE0B0"), "purple": ((46, 36, 150, 160), (4, 14, 66, 215), "#7C6BFF"),
         "dark": ((8, 28, 100, 120), (0, 10, 44, 225), "#2457D8")}


def glass_panel(p: QPainter, r: QRectF, radius: float, tint: str = "blue", path: Optional[QPainterPath] = None) -> None:
    c1, c2, edge = TINT_MAP.get(tint, TINT_MAP["blue"])
    if path is None:
        path = QPainterPath(); path.addRoundedRect(r, radius, radius)
    g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, QColor(*c1)); g.setColorAt(1, QColor(*c2))
    p.fillPath(path, QBrush(g))
    glow = QRadialGradient(QPointF(r.right() - r.width() * 0.1, r.bottom()), max(r.width(), r.height()) * 0.75)
    glow.setColorAt(0, qc(edge, 46)); glow.setColorAt(1, qc(edge, 0))
    p.fillPath(path, QBrush(glow))
    eg = QLinearGradient(r.topLeft(), r.bottomRight()); eg.setColorAt(0, qc(edge, 190)); eg.setColorAt(0.5, qc("#0B40AA", 190)); eg.setColorAt(1, qc(edge, 120))
    p.setPen(QPen(QBrush(eg), 1.3)); p.setBrush(Qt.NoBrush); p.drawPath(path)
    hl = QLinearGradient(r.topLeft(), r.topRight()); hl.setColorAt(0, qc("#FFFFFF", 0)); hl.setColorAt(0.5, qc("#FFFFFF", 38)); hl.setColorAt(1, qc("#FFFFFF", 0))
    p.setPen(QPen(QBrush(hl), 1.0)); p.drawLine(QPointF(r.left() + radius, r.top() + 1.2), QPointF(r.right() - radius, r.top() + 1.2))


def spark(p: QPainter, r: QRectF, values: Sequence[float], color: str, fill: bool = True, width: float = 2.2, dot: bool = False) -> None:
    v = list(values) or [0.0, 0.0]
    if len(v) < 2:
        v = v * 2
    lo, hi = min(v), max(v)
    span = (hi - lo) or 1.0
    pts = [QPointF(r.left() + r.width() * i / (len(v) - 1), r.bottom() - r.height() * (0.06 + 0.88 * (x - lo) / span)) for i, x in enumerate(v)]
    path = QPainterPath(pts[0])
    for a, b in zip(pts, pts[1:]):
        mx = (a.x() + b.x()) / 2
        path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
    if fill:
        area = QPainterPath(path); area.lineTo(r.right(), r.bottom()); area.lineTo(r.left(), r.bottom()); area.closeSubpath()
        g = QLinearGradient(r.topLeft(), r.bottomLeft()); g.setColorAt(0, qc(color, 95)); g.setColorAt(1, qc(color, 0)); p.fillPath(area, QBrush(g))
    pen = QPen(qc(color), width); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.setBrush(Qt.NoBrush); p.drawPath(path)
    if dot:
        p.setBrush(qc("#FFFFFF")); p.setPen(QPen(qc(color), 2)); p.drawEllipse(pts[-1], 4, 4)


def ring(p: QPainter, c: QPointF, r: float, w: float, frac: float, c1: str = CYAN, c2: str = "#035EF3", track: str = "#16307E") -> None:
    box = QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r)
    p.setBrush(Qt.NoBrush)
    pen = QPen(qc(track, 200), w); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(box, 0, 360 * 16)
    if frac > 0:
        g = QConicalGradient(c, 90); g.setColorAt(0, qc(c2)); g.setColorAt(1, qc(c1))
        pen = QPen(QBrush(g), w); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(box, 90 * 16, int(-360 * 16 * min(1.0, frac)))


def avatar(p: QPainter, c: QPointF, r: float, letter: str, color: str) -> None:
    g = QLinearGradient(c.x(), c.y() - r, c.x(), c.y() + r); g.setColorAt(0, qc(color)); g.setColorAt(1, qc(color, 160))
    p.setPen(QPen(qc("#0A2A7A"), 1.5)); p.setBrush(QBrush(g)); p.drawEllipse(c, r, r)
    p.setPen(qc(TXT)); p.setFont(font(r * 1.05, W_BOLD)); p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), int(Qt.AlignCenter), (letter or "•")[:1].upper())


def tomato(p: QPainter, c: QPointF, r: float) -> None:
    g = QRadialGradient(QPointF(c.x() - r * 0.3, c.y() - r * 0.35), r * 1.4); g.setColorAt(0, qc("#FF7A6B")); g.setColorAt(1, qc("#D81E2E"))
    p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(c.x(), c.y() + r * 0.1), r, r * 0.92)
    leaf = QPainterPath(QPointF(c.x(), c.y() - r * 0.7)); leaf.cubicTo(QPointF(c.x() - r * 0.7, c.y() - r * 1.05), QPointF(c.x() - r * 0.9, c.y() - r * 0.55), QPointF(c.x() - r * 0.3, c.y() - r * 0.55))
    leaf.cubicTo(QPointF(c.x() - r * 0.1, c.y() - r * 0.95), QPointF(c.x() + r * 0.1, c.y() - r * 0.95), QPointF(c.x() + r * 0.3, c.y() - r * 0.55))
    leaf.cubicTo(QPointF(c.x() + r * 0.9, c.y() - r * 0.55), QPointF(c.x() + r * 0.7, c.y() - r * 1.05), QPointF(c.x(), c.y() - r * 0.7))
    p.setBrush(qc("#36C95A")); p.drawPath(leaf)


def mountains(p: QPainter, r: QRectF, radius: float = 8) -> None:
    """A crisp vector landscape (sky, peaks, lake) for the project card - resolution independent."""
    clip = QPainterPath(); clip.addRoundedRect(r, radius, radius)
    p.save(); p.setClipPath(clip)
    g = QLinearGradient(r.topLeft(), r.bottomLeft()); g.setColorAt(0, qc("#0A3C9C")); g.setColorAt(0.55, qc("#4F8FE8")); g.setColorAt(1, qc("#BFD8FF")); p.fillRect(r, QBrush(g))
    w, h, x0, y0 = r.width(), r.height(), r.left(), r.top()
    for pts, col in (([(0, .62), (.18, .38), (.32, .55), (.5, .3), (.7, .58), (.86, .42), (1, .6), (1, 1), (0, 1)], "#2D63B8"), ([(0, .78), (.22, .5), (.4, .22), (.55, .5), (.72, .38), (1, .72), (1, 1), (0, 1)], "#16397E")):
        poly = QPainterPath(QPointF(x0 + pts[0][0] * w, y0 + pts[0][1] * h))
        for a, b in pts[1:]:
            poly.lineTo(x0 + a * w, y0 + b * h)
        poly.closeSubpath(); p.fillPath(poly, qc(col))
    cap = QPainterPath(QPointF(x0 + .4 * w, y0 + .22 * h)); cap.lineTo(x0 + .34 * w, y0 + .36 * h); cap.lineTo(x0 + .38 * w, y0 + .33 * h); cap.lineTo(x0 + .42 * w, y0 + .4 * h); cap.lineTo(x0 + .47 * w, y0 + .34 * h); cap.lineTo(x0 + .5 * w, y0 + .42 * h); cap.closeSubpath()
    p.fillPath(cap, qc("#F2F7FF"))
    lake = QRectF(x0, y0 + h * 0.72, w, h * 0.28); lg = QLinearGradient(lake.topLeft(), lake.bottomLeft()); lg.setColorAt(0, qc("#1D8FB8")); lg.setColorAt(1, qc("#0A2F6E")); p.fillRect(lake, QBrush(lg))
    p.restore()


class Card(QWidget):
    """A custom-painted card. Subclasses set ``DW``/``DH`` (their size in the 1672x941 design) and implement ``draw``; all coordinates they use are design pixels."""
    DW, DH, TINT, RADIUS = 300.0, 120.0, "blue", 18.0
    MIRROR = True            # mirror positions in right-to-left (a card whose SHAPE is asymmetric, like the L-shaped project card, turns this off)
    FLIP_TEXT = True

    def __init__(self, win, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.win = win
        self._hit: List[Tuple[QRectF, str]] = []
        self._warned = False
        self.setMouseTracking(True)
        self.setMinimumSize(int(self.DW * 0.5), int(self.DH * 0.5))

    @property
    def kx(self) -> float:
        return max(0.2, self.width() / self.DW)

    @property
    def ky(self) -> float:
        return max(0.2, self.height() / self.DH)

    @property
    def k(self) -> float:
        return min(self.kx, self.ky)

    @property
    def rtl(self) -> bool:
        """Persian = right-to-left. Decided by the interface language (not by whatever direction Qt inherited), so text, icons and layout can never disagree."""
        from ..core.persian import is_gregorian
        return not is_gregorian()

    def R(self, x: float, y: float, w: float, h: float) -> QRectF:
        xx = x * self.kx
        return QRectF((self.width() - xx - w * self.kx) if (self.rtl and self.MIRROR) else xx, y * self.ky, w * self.kx, h * self.ky)

    def T(self, p: QPainter, x: float, y: float, w: float, h: float, s: str, color: str = TXT, size: float = 14, weight: int = W_MED, align: str = "l", alpha: int = 255) -> None:
        r = self.R(x, y, w, h)
        p.setFont(font(size * self.k, weight)); p.setPen(qc(color, alpha))
        a = {"l": Qt.AlignLeft, "r": Qt.AlignRight, "c": Qt.AlignHCenter}[align]
        if self.rtl and self.FLIP_TEXT and align != "c":
            a = Qt.AlignRight if align == "l" else Qt.AlignLeft
        elif align == "l" and is_rtl_text(s):                              # Persian text in a left-to-right interface: right edge of its box
            a = Qt.AlignRight
        s = QFontMetricsF(p.font()).elidedText(str(s), Qt.ElideRight, max(4.0, r.width()))
        try:
            p.setLayoutDirection(Qt.RightToLeft if is_rtl_text(s) else Qt.LeftToRight)                        # each text keeps its own reading direction ...
        except Exception:  # noqa: BLE001
            pass
        try:
            p.drawText(r, draw_flags(a), s)                                                                    # ... while Left / Right stay physical
        except Exception:  # noqa: BLE001 - whatever happens, the text itself must still appear
            p.drawText(r, int(a) | int(Qt.AlignVCenter), s)

    def tw(self, s: str, size: float, weight: int = W_MED) -> float:
        """Text width in design pixels."""
        return QFontMetricsF(font(size * self.k, weight)).horizontalAdvance(str(s)) / self.kx

    def hit(self, x: float, y: float, w: float, h: float, key: str) -> QRectF:
        r = self.R(x, y, w, h); self._hit.append((r, key)); return r

    def icon(self, p: QPainter, name: str, x: float, y: float, s: float, color: str = TXT, **kw) -> None:
        r = self.R(x, y, s, s); draw_icon(p, name, r.x(), r.y(), min(r.width(), r.height()), color, **kw)

    def panel(self, p: QPainter) -> None:
        glass_panel(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), self.RADIUS * self.k, self.TINT)

    def draw(self, p: QPainter) -> None:  # pragma: no cover - overridden
        pass

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setLayoutDirection(Qt.LeftToRight)                              # Qt mirrors Left / Right alignment for right-to-left widgets: our alignment is always physical
        try:
            self._hit = []
            p.setRenderHint(QPainter.Antialiasing, True); p.setRenderHint(QPainter.TextAntialiasing, True)
            self.panel(p); self.draw(p)
        except Exception:  # noqa: BLE001 - a painting bug must never crash the app
            if not self._warned:
                self._warned = True; log.exception("paint failed in %s", type(self).__name__)
        finally:
            p.end()

    def on_click(self, key: str) -> None:
        pass

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        over = any(r.contains(e.pos()) for r, _k in self._hit)
        self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            for r, k in reversed(self._hit):
                if r.contains(e.pos()):
                    self.on_click(k); return
        super().mousePressEvent(e)
