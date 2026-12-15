"""Small painted widgets shared by the Task Triage and Project Radar pages: score ring, segmented progress bar, mini bars, coloured chips."""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QLabel, QWidget

RED, AMBER, BLUE, PURPLE, GRAY, GREEN, CYAN = "#FF5A6E", "#FFB020", "#3C8DFF", "#9F6BFF", "#8DA3DB", "#2FD38A", "#01DAFD"
STATUS_COLOR = {"red": RED, "amber": AMBER, "green": GREEN}
BUCKET_COLOR = {"overdue": RED, "today": AMBER, "soon": BLUE, "blocked": PURPLE, "scheduled": CYAN, "backlog": GRAY, "stale": "#6F7FA8", "done": GREEN}
PRIO_COLOR = {"urgent": RED, "high": "#FF8A3D", "medium": AMBER, "low": "#7FA2FF"}


def qcolor(c: str, a: int = 255) -> QColor:
    q = QColor(c); q.setAlpha(a); return q


class Ring(QWidget):
    """Circular score / progress indicator (always a true circle: the widget is square)."""

    def __init__(self, value: float = 0, color: str = GREEN, size: int = 64, text: Optional[str] = None, thickness: float = 7) -> None:
        super().__init__()
        self.value, self.color, self.text, self.th = value, color, text, thickness
        self.setFixedSize(size, size); self._warned = False

    def set(self, value: float, color: str, text: Optional[str] = None) -> None:
        self.value, self.color, self.text = value, color, text; self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            m = self.th / 2 + 1; r = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
            pen = QPen(qcolor("#FFFFFF", 36), self.th); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(r, 0, 360 * 16)
            pen = QPen(qcolor(self.color), self.th); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(r, 90 * 16, int(-360 * 16 * max(0.0, min(100.0, self.value)) / 100.0))
            f = QFont(self.font()); f.setBold(True); f.setPointSizeF(max(8.0, self.width() / 5.2)); p.setFont(f); p.setPen(qcolor("#FFFFFF"))
            p.drawText(r, int(Qt.AlignCenter), self.text if self.text is not None else f"{self.value:.0f}")
        except Exception:  # noqa: BLE001 - never let a drawing problem reach the user
            pass
        finally:
            p.end()


class StackBar(QWidget):
    """A thin rounded bar split into coloured parts (done / in progress / blocked ...)."""

    def __init__(self, parts: Sequence[Tuple[float, str]] = (), height: int = 12) -> None:
        super().__init__()
        self.parts = list(parts); self.setFixedHeight(height)
        self.setMinimumWidth(60)

    def set(self, parts: Sequence[Tuple[float, str]]) -> None:
        self.parts = list(parts); self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            r = QRectF(self.rect()); rad = r.height() / 2
            p.setPen(Qt.NoPen); p.setBrush(qcolor("#FFFFFF", 30)); p.drawRoundedRect(r, rad, rad)
            total = sum(v for v, _c in self.parts) or 1.0
            x = r.x()
            p.setClipRect(r)
            for v, c in self.parts:
                if v <= 0:
                    continue
                w = r.width() * v / total
                p.setBrush(qcolor(c)); p.drawRoundedRect(QRectF(x, r.y(), max(rad, w), r.height()), rad, rad); x += w
        except Exception:  # noqa: BLE001
            pass
        finally:
            p.end()


class Bars(QWidget):
    """Little column chart with a dashed capacity line (weekly load)."""

    def __init__(self) -> None:
        super().__init__()
        self.items: List[Tuple[str, float, bool]] = []; self.cap = 0.0
        self.setMinimumHeight(110)

    def set(self, items: List[Tuple[str, float, bool]], cap: float) -> None:
        self.items, self.cap = items, cap; self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            n = max(1, len(self.items)); w, h = self.width(), self.height() - 22
            top = max([v for _l, v, _o in self.items] + [self.cap, 1.0]) * 1.15
            bw = w / n
            for i, (lab, v, over) in enumerate(self.items):
                bh = h * v / top
                p.setPen(Qt.NoPen); p.setBrush(qcolor(RED if over else BLUE, 230)); p.drawRoundedRect(QRectF(i * bw + bw * 0.18, h - bh, bw * 0.64, max(3.0, bh)), 6, 6)
                p.setPen(qcolor("#FFFFFF", 200)); f = QFont(self.font()); f.setPointSizeF(9); p.setFont(f); p.drawText(QRectF(i * bw, h + 2, bw, 18), int(Qt.AlignCenter), lab)
                p.drawText(QRectF(i * bw, h - bh - 18, bw, 16), int(Qt.AlignCenter), f"{v:.0f}")
            if self.cap:
                y = h - h * self.cap / top; pen = QPen(qcolor(AMBER, 200), 1.4, Qt.DashLine); p.setPen(pen); p.drawLine(0, int(y), w, int(y))
        except Exception:  # noqa: BLE001
            pass
        finally:
            p.end()


def chip(text: str, color: str, filled: bool = False) -> QLabel:
    """A rounded pill label (priority, bucket, project...)."""
    l = QLabel(text)
    bg = f"background:{color};color:#08112B;" if filled else f"background:rgba(255,255,255,0.07);color:{color};border:1px solid {color};"
    l.setStyleSheet(f"QLabel{{{bg}border-radius:11px;padding:2px 10px;font-weight:700;font-size:11px;}}")
    l.setAlignment(Qt.AlignCenter)
    return l
