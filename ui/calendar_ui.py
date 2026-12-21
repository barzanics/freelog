"""The calendar: day / 3-day / week time grids (00:00-24:00) and a compact month view, in the FreeLog style.

* Planned work and events are blocks you can **drag to move** and **pull the top / bottom edge to resize** (15-minute snap, Alt = 5); drag on an empty slot to create one.
* The thin **"actual" lane** on the right of every day, and the strip under each day's header, show how the day was really spent (tracked time per project) from 00:00 to 24:00.
* The side panel turns the visible range into numbers: tracked vs planned, per project, peak hour, unaccounted gaps, focus blocks.
All data rules live in services/calendar_ops.py, calendar_events.py, day_analysis.py and calendar_geometry.py (unit-tested); this file only draws and forwards mouse actions."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget

from ..core.models import Project
from ..core.persian import TEHRAN, UTC, format_jalali, is_gregorian, now_utc, to_fa_digits, to_tehran, tr
from ..services import calendar_events as ce, calendar_geometry as cg, calendar_ops as co, day_analysis as da
from .dialogs import PopDialog
from .fl_core import BLUE, CYAN, DEEP, MUT, RED, SKY, TXT, TXT2, W_BOLD, W_MED, W_SEMI, font, qc
from .forms import DateTimeField, Segmented, chip_button
from .glass import GlassButton, LiquidCheck

log = logging.getLogger("worktracker.calendar_ui")
PALETTE = ["#3C8DFF", "#9F6BFF", "#01CF9A", "#FFA24B", "#FF6B8B", "#2AC4E0", "#C4A04B", "#7A8CFF"]
KIND_COLOR = {"meeting": "#9F6BFF", "webinar": "#2AC4E0", "call": "#9F6BFF", "deadline": "#FF6B8B", "reminder": "#FFA24B", "event": "#3C8DFF", "task": "#01CF9A"}
VIEWS = (("day", 1), ("3day", 3), ("week", 7), ("month", 0))


def span_days(view: str, anchor: dt.date, week_start: int = 5) -> List[dt.date]:
    """The days a view shows. Week starts on Saturday (Iran) in Persian mode and Sunday in English mode."""
    if view == "day":
        return [anchor]
    if view == "3day":
        return [anchor + dt.timedelta(days=i) for i in range(3)]
    ws = week_start if not is_gregorian() else 6
    first = anchor - dt.timedelta(days=(anchor.weekday() - ws) % 7)
    return [first + dt.timedelta(days=i) for i in range(7)]


def shift_anchor(view: str, anchor: dt.date, direction: int) -> dt.date:
    if view == "month":
        m = anchor.month - 1 + direction
        y, mo = anchor.year + m // 12, m % 12 + 1
        return dt.date(y, mo, min(anchor.day, 28))
    return anchor + dt.timedelta(days={"day": 1, "3day": 3, "week": 7}[view] * direction)


# ----------------------------------------------------------------------------- the time grid
class TimeGrid(QWidget):
    created = pyqtSignal(object, object)          # start, end (UTC datetimes)
    edit = pyqtSignal(dict)
    moved = pyqtSignal(dict, object, object)      # item, new start, new end
    day_clicked = pyqtSignal(object)
    GUTTER, HEAD = 58, 76

    def __init__(self, theme, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.theme, self.hour_h, self.days, self.items, self.summaries, self.colors = theme, 56.0, [], [], {}, {}
        self._rects: List[tuple] = []
        self._drag: Optional[Dict[str, Any]] = None
        self.sel: Optional[str] = None
        self.setMouseTracking(True); self.setFocusPolicy(Qt.StrongFocus); self._warned = False
        self._sync_height()

    def _sync_height(self) -> None:
        self.setMinimumHeight(int(self.HEAD + 24 * self.hour_h + 8))

    def set_state(self, days, items, summaries, colors) -> None:
        self.days, self.items, self.summaries, self.colors = days, items, summaries, colors
        self._sync_height(); self.update()

    # ---- geometry
    @property
    def rtl(self) -> bool:
        return self.layoutDirection() == Qt.RightToLeft

    def col_w(self) -> float:
        return (self.width() - self.GUTTER) / max(1, len(self.days))

    def col_x(self, i: int) -> float:
        w = self.col_w()
        return self.width() - self.GUTTER - (i + 1) * w if self.rtl else self.GUTTER + i * w

    def day_at(self, x: float) -> int:
        w = self.col_w()
        i = int(((self.width() - self.GUTTER - x) if self.rtl else (x - self.GUTTER)) // w) if w > 0 else -1
        return i if 0 <= i < len(self.days) else -1

    def y_of(self, minutes: float) -> float:
        return cg.minutes_to_y(minutes, self.hour_h, self.HEAD)

    def day_start(self, i: int) -> dt.datetime:
        return da.day_bounds(self.days[i])[0]

    def _color(self, it: Dict[str, Any]) -> str:
        return it.get("color") or (self.colors.get(it.get("project_id") or "") if it.get("project_id") else "") or KIND_COLOR.get(it["kind"], "#3C8DFF")

    def _mins(self, t: dt.datetime, i: int) -> float:
        return max(0.0, min(1440.0, (t - self.day_start(i)).total_seconds() / 60))

    # ---- painting
    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setLayoutDirection(Qt.LeftToRight)
        try:
            p.setRenderHint(QPainter.Antialiasing, True); p.setRenderHint(QPainter.TextAntialiasing, True)
            self._paint(p)
        except Exception:  # noqa: BLE001 - a drawing bug must not take the app down
            if not self._warned:
                self._warned = True; log.exception("calendar paint failed")
        finally:
            p.end()

    def _text(self, p, r: QRectF, s: str, color: str, size: float, weight: int = W_MED, align=Qt.AlignLeft) -> None:
        p.setFont(font(size, weight)); p.setPen(qc(color)); p.drawText(r, int(align | Qt.AlignVCenter), s)

    def _paint(self, p: QPainter) -> None:
        w, n, cw = self.width(), len(self.days), self.col_w()
        if not n:
            return
        today = to_tehran(now_utc()).date()
        for i, d in enumerate(self.days):
            x = self.col_x(i)
            if d == today:
                p.fillRect(QRectF(x, self.HEAD, cw, 24 * self.hour_h), qc("#1E6BFF", 22))
            elif d.weekday() == 4:
                p.fillRect(QRectF(x, self.HEAD, cw, 24 * self.hour_h), qc("#FFFFFF", 8))
            ds = self.summaries.get(d, {})
            cx = QRectF(x, 4, cw, 24)
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] if is_gregorian() else ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
            self._text(p, cx, names[d.weekday()], MUT, 12, W_MED, Qt.AlignHCenter)
            num = QRectF(x + cw / 2 - 17, 26, 34, 28)
            if d == today:
                g = QLinearGradient(num.topLeft(), num.bottomRight()); g.setColorAt(0, qc(BLUE)); g.setColorAt(1, qc(DEEP)); p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(num, 14, 14)
            from ..core.persian import date_to_jalali
            dn = d.day if is_gregorian() else date_to_jalali(d)[2]
            self._text(p, num, str(dn), TXT, 15, W_BOLD, Qt.AlignHCenter)
            tot = ds.get("total_min", 0)
            self._text(p, QRectF(x, 54, cw, 14), f"{int(tot // 60)}h {int(tot % 60)}m" if tot else "—", "#01CF9A" if tot else MUT, 11, W_SEMI, Qt.AlignHCenter)
            sr = QRectF(x + 6, self.HEAD - 7, cw - 12, 4); p.setPen(Qt.NoPen); p.setBrush(qc("#FFFFFF", 22)); p.drawRoundedRect(sr, 2, 2)     # the 00:00-24:00 strip of this day
            for s in ds.get("segments", []):
                a, b = self._mins(s["start"], i), self._mins(s["end"], i)
                p.setBrush(qc(self.colors.get(s["project_id"] or "", "#3C8DFF"))); p.drawRect(QRectF(sr.x() + sr.width() * a / 1440, sr.y(), max(1.0, sr.width() * (b - a) / 1440), sr.height()))
        for h in range(25):
            y = self.y_of(h * 60)
            p.setPen(QPen(qc("#FFFFFF", 26 if h % 6 else 46), 1)); p.drawLine(QPointF(self.GUTTER if not self.rtl else 0, y), QPointF(w - (0 if not self.rtl else self.GUTTER), y))
            if h < 24:
                gx = 0 if not self.rtl else w - self.GUTTER
                self._text(p, QRectF(gx, y - 8, self.GUTTER - 8, 16), f"{h:02d}:00", MUT, 11, W_MED, Qt.AlignRight if not self.rtl else Qt.AlignLeft)
        p.setPen(QPen(qc("#FFFFFF", 26), 1))
        for i in range(n + 1):
            x = (self.col_x(i) if i < n else (self.col_x(n - 1) + (cw if self.rtl else cw))) if True else 0
            xx = self.GUTTER + i * cw if not self.rtl else self.width() - self.GUTTER - i * cw
            p.drawLine(QPointF(xx, self.HEAD), QPointF(xx, self.HEAD + 24 * self.hour_h))
        self._rects = []
        for i, d in enumerate(self.days):
            lo, hi = da.day_bounds(d)
            x, plan_w = self.col_x(i), cw * 0.80
            day_items = [dict(it, start_min=self._mins(it["start"], i), end_min=self._mins(it["end"], i), _src=it) for it in self.items if it["start"] < hi and it["end"] > lo and not it["all_day"]]
            for it in cg.layout_lanes([{"start": a["start_min"], "end": max(a["end_min"], a["start_min"] + 12), "_it": a} for a in day_items]):
                a = it["_it"]; lane_w = (plan_w - 6) / it["lanes"]
                lx = x + 3 + (it["lane"] * lane_w if not self.rtl else (it["lanes"] - 1 - it["lane"]) * lane_w)
                r = QRectF(lx, self.y_of(it["start"]) + 1, lane_w - 3, max(14.0, self.y_of(it["end"]) - self.y_of(it["start"]) - 2))
                self._block(p, r, a["_src"], i); self._rects.append((r, a["_src"], i))
            ds = self.summaries.get(d, {})
            for s in ds.get("segments", []):
                a, b = self._mins(s["start"], i), self._mins(s["end"], i)
                r = QRectF(x + cw * 0.83 + (0 if not self.rtl else -cw * 0.0), self.y_of(a), cw * 0.14, max(3.0, self.y_of(b) - self.y_of(a)))
                g = QLinearGradient(r.topLeft(), r.bottomLeft()); c = self.colors.get(s["project_id"] or "", "#3C8DFF"); g.setColorAt(0, qc(c)); g.setColorAt(1, qc(c, 170)); p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(r, 3, 3)
        for i, d in enumerate(self.days):                                                              # the "now" line
            if d == today:
                y = self.y_of((now_utc() - self.day_start(i)).total_seconds() / 60)
                p.setPen(QPen(qc(RED), 1.6)); p.drawLine(QPointF(self.col_x(i), y), QPointF(self.col_x(i) + cw, y)); p.setBrush(qc(RED)); p.drawEllipse(QPointF(self.col_x(i) + 3, y), 4, 4)
        if self._drag and self._drag.get("preview"):
            r = self._drag["preview"]; p.setPen(QPen(qc("#FFFFFF", 200), 1.4, Qt.DashLine)); p.setBrush(qc(SKY, 70)); p.drawRoundedRect(r, 6, 6)

    def _block(self, p: QPainter, r: QRectF, it: Dict[str, Any], i: int) -> None:
        c = self._color(it)
        sel = self.sel == it["occ_id"]
        path = QPainterPath(); path.addRoundedRect(r, 7, 7)
        g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc(c, 235 if not it["done"] else 110)); g.setColorAt(1, qc(c, 170 if not it["done"] else 70)); p.fillPath(path, QBrush(g))
        p.setPen(QPen(qc("#FFFFFF", 230 if sel else 70), 1.8 if sel else 1)); p.setBrush(Qt.NoBrush); p.drawPath(path)
        a, b = to_tehran(it["start"]), to_tehran(it["end"])
        if r.height() >= 18:
            self._text(p, r.adjusted(6, 1, -4, 0).__class__(r.x() + 6, r.y() + 2, r.width() - 10, 16), ("🔗 " if it["link"] else "") + ("🔁 " if it["recurring"] else "") + it["title"], TXT, 12, W_BOLD)
        if r.height() >= 36:
            self._text(p, QRectF(r.x() + 6, r.y() + 18, r.width() - 10, 14), f"{a:%H:%M}–{b:%H:%M}", TXT2, 10.5, W_MED)

    # ---- mouse
    def _hit(self, pos: QPointF):
        for r, it, i in reversed(self._rects):
            if r.contains(pos):
                return r, it, i
        return None

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        pos = e.pos()
        if self._drag:
            self._drag_move(pos); return
        h = self._hit(QPointF(pos))
        if h:
            r, it, _i = h
            zone = cg.hit_zone(pos.y(), r.top(), r.bottom())
            self.setCursor(Qt.SizeVerCursor if zone != "body" else Qt.OpenHandCursor)
            a, b = to_tehran(it["start"]), to_tehran(it["end"])
            self.setToolTip(f"{it['title']}\n{a:%H:%M}–{b:%H:%M}" + (f"\n{it['link']}" if it["link"] else ""))
        else:
            self.setCursor(Qt.CrossCursor if pos.y() > self.HEAD and self.day_at(pos.x()) >= 0 else Qt.ArrowCursor); self.setToolTip("")

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.LeftButton:
            return
        pos = e.pos(); self.setFocus()
        if pos.y() < self.HEAD:
            i = self.day_at(pos.x())
            if i >= 0:
                self.day_clicked.emit(self.days[i])
            return
        h = self._hit(QPointF(pos))
        if h:
            r, it, i = h
            self.sel = it["occ_id"]
            if it["source"] == "entry" and it.get("done"):
                self.update(); return
            self._drag = {"mode": cg.hit_zone(pos.y(), r.top(), r.bottom()), "item": it, "i": i, "y0": pos.y(), "x0": pos.x(), "start": self._mins(it["start"], i), "end": self._mins(it["end"], i), "moved": False}
            self.update(); return
        i = self.day_at(pos.x())
        if i >= 0:
            self.sel = None
            self._drag = {"mode": "create", "i": i, "y0": pos.y(), "moved": False}

    def _drag_move(self, pos) -> None:
        d = self._drag
        step = 5 if False else 15
        if abs(pos.y() - d["y0"]) > 3 or d.get("moved"):
            d["moved"] = True
        if d["mode"] == "create":
            a, b = cg.drag_range(d["y0"], pos.y(), self.hour_h, self.HEAD, step)
            d["range"] = (a, b); x = self.col_x(d["i"]); d["preview"] = QRectF(x + 3, self.y_of(a), self.col_w() * 0.8, self.y_of(b) - self.y_of(a))
        else:
            delta = int(cg.y_to_minutes(pos.y(), self.hour_h) - cg.y_to_minutes(d["y0"], self.hour_h))
            a, b = cg.move_resize(d["mode"], int(d["start"]), int(d["end"]), delta, step)
            di = d["i"]
            if d["mode"] == "body":
                j = self.day_at(pos.x())
                di = j if j >= 0 else d["i"]
            d["new"] = (di, a, b); x = self.col_x(di); d["preview"] = QRectF(x + 3, self.y_of(a), self.col_w() * 0.8, self.y_of(b) - self.y_of(a))
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        d, self._drag = self._drag, None
        if not d or e.button() != Qt.LeftButton:
            return
        if d["mode"] == "create":
            a, b = cg.drag_range(d["y0"], e.pos().y(), self.hour_h, self.HEAD, 15)
            base = self.day_start(d["i"]); self.created.emit(base + dt.timedelta(minutes=a), base + dt.timedelta(minutes=b))
        elif d.get("moved") and d.get("new"):
            di, a, b = d["new"]; base = self.day_start(di); self.moved.emit(d["item"], base + dt.timedelta(minutes=a), base + dt.timedelta(minutes=b))
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        h = self._hit(QPointF(e.pos()))
        if h:
            self.edit.emit(h[1])

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.sel:
            it = next((x for x in self.items if x["occ_id"] == self.sel), None)
            if it:
                self.edit.emit({**it, "_delete": True}); return
        super().keyPressEvent(e)

    def wheelEvent(self, e) -> None:  # noqa: N802
        if e.modifiers() & Qt.ControlModifier:
            self.hour_h = max(30.0, min(130.0, self.hour_h + (6 if e.angleDelta().y() > 0 else -6))); self._sync_height(); self.update(); e.accept()
        else:
            super().wheelEvent(e)


# ----------------------------------------------------------------------------- month view
class MonthGrid(QWidget):
    day_clicked = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.anchor, self.summaries, self.items, self.colors, self._cells, self._warned = dt.date.today(), {}, [], {}, [], False
        self.setMinimumHeight(520); self.setMouseTracking(True)

    def set_state(self, anchor, summaries, items, colors) -> None:
        self.anchor, self.summaries, self.items, self.colors = anchor, summaries, items, colors; self.update()

    def cells(self) -> List[dt.date]:
        first = self.anchor.replace(day=1)
        start = first - dt.timedelta(days=(first.weekday() + 1) % 7 if is_gregorian() else (first.weekday() + 2) % 7)
        return [start + dt.timedelta(days=i) for i in range(42)]

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setLayoutDirection(Qt.LeftToRight)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            w, h = self.width(), self.height(); cw, ch = w / 7.0, (h - 28) / 6.0
            today = to_tehran(now_utc()).date()
            names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"] if is_gregorian() else ["ش", "ی", "د", "س", "چ", "پ", "ج"]
            for c in range(7):
                x = (w - (c + 1) * cw) if self.rtl() else c * cw
                p.setFont(font(12, W_MED)); p.setPen(qc(MUT)); p.drawText(QRectF(x, 0, cw, 26), int(Qt.AlignCenter), names[c])
            self._cells = []
            from ..core.persian import date_to_jalali
            for idx, d in enumerate(self.cells()):
                r_, c_ = divmod(idx, 7); x = (w - (c_ + 1) * cw) if self.rtl() else c_ * cw
                r = QRectF(x + 3, 28 + r_ * ch + 3, cw - 6, ch - 6); self._cells.append((r, d))
                inm = d.month == self.anchor.month
                p.setPen(QPen(qc("#3C7DFF", 120 if d == today else 50), 1.4 if d == today else 1)); p.setBrush(qc("#1E6BFF", 60 if d == today else 14)); p.drawRoundedRect(r, 10, 10)
                p.setFont(font(13, W_BOLD if d == today else W_MED)); p.setPen(qc(TXT if inm else TXT, 255 if inm else 80))
                p.drawText(QRectF(r.x() + 8, r.y() + 4, 40, 20), int(Qt.AlignLeft | Qt.AlignVCenter), str(d.day if is_gregorian() else date_to_jalali(d)[2]))
                ds = self.summaries.get(d)
                if ds and ds["total_min"]:
                    bar = QRectF(r.x() + 8, r.bottom() - 10, r.width() - 16, 5); p.setPen(Qt.NoPen); p.setBrush(qc("#FFFFFF", 22)); p.drawRoundedRect(bar, 2.5, 2.5); xx = bar.x()
                    for pr in ds["by_project"]:
                        wpx = bar.width() * min(1.0, pr["minutes"] / 600.0); p.setBrush(qc(self.colors.get(pr["project_id"] or "", "#3C8DFF"))); p.drawRect(QRectF(xx, bar.y(), wpx, bar.height())); xx += wpx
                    p.setFont(font(10.5, W_SEMI)); p.setPen(qc("#01CF9A")); p.drawText(QRectF(r.x() + 8, r.bottom() - 28, r.width() - 16, 16), int(Qt.AlignLeft | Qt.AlignVCenter), f"{int(ds['total_min'] // 60)}h {int(ds['total_min'] % 60)}m")
                day_items = [it for it in self.items if to_tehran(it["start"]).date() == d][:2]
                for k, it in enumerate(day_items):
                    cr = QRectF(r.x() + 6, r.y() + 26 + k * 17, r.width() - 12, 15); p.setPen(Qt.NoPen); p.setBrush(qc(it.get("color") or KIND_COLOR.get(it["kind"], "#3C8DFF"), 200)); p.drawRoundedRect(cr, 5, 5)
                    p.setFont(font(10.5, W_MED)); p.setPen(qc(TXT)); p.drawText(cr.adjusted(5, 0, -3, 0), int(Qt.AlignLeft | Qt.AlignVCenter), it["title"])
        except Exception:  # noqa: BLE001
            if not self._warned:
                self._warned = True; log.exception("month paint failed")
        finally:
            p.end()

    def rtl(self) -> bool:
        return self.layoutDirection() == Qt.RightToLeft

    def mousePressEvent(self, e) -> None:  # noqa: N802
        for r, d in self._cells:
            if r.contains(QPointF(e.pos())):
                self.day_clicked.emit(d); return


# ----------------------------------------------------------------------------- event dialog
REMINDERS = [(10080, "1w"), (2880, "2d"), (1440, "1d"), (120, "2h"), (60, "1h"), (30, "30m"), (15, "15m"), (10, "10m"), (0, tr("شروع", "start"))]


def save_event_values(db, v: Dict[str, Any], event_id: Optional[str] = None) -> Dict[str, Any]:
    """Create or update from plain values (what the dialog collects). Raises ce.EventError / co.CalendarError with a user-facing message."""
    if v["kind"] == "task" and not event_id:
        return co.create_item(db, "task", v["title"], v["start"], v["end"], project_id=v.get("project_id"))
    kw = dict(project_id=v.get("project_id"), location=v.get("location", ""), link=v.get("link", ""), notes=v.get("notes", ""), reminders=v.get("reminders"), recurrence=v.get("recurrence"), auto_open=bool(v.get("auto_open")))
    if event_id:
        return ce.update_event(db, event_id, title=v["title"], kind=v["kind"], start_utc=v["start"], end_utc=v["end"], **{k: x for k, x in kw.items() if k != "project_id"}, project_id=kw["project_id"])
    return ce.add_event(db, v["title"], v["start"], v["end"], v["kind"], **kw)


class EventDialog(PopDialog):
    def __init__(self, win, event: Optional[Dict[str, Any]] = None, start: Optional[dt.datetime] = None, end: Optional[dt.datetime] = None) -> None:
        super().__init__(win, tr("رویداد", "Event"), "calendar", 620)
        self.event, self.saved, self.deleted = event, None, False
        ev = event or {}
        self.title = QLineEdit(); self.title.setPlaceholderText(tr("عنوان (مثلاً جلسه با مشتری)", "Title (e.g. Call with Acme)")); self.title.setText(ev.get("title", ""))
        self.kind = Segmented([(tr("رویداد", "Event"), "event"), (tr("جلسه", "Meeting"), "meeting"), (tr("وبینار", "Webinar"), "webinar"), (tr("بلوک کار", "Task block"), "task"), (tr("موعد", "Deadline"), "deadline")], wrap=True)
        self.kind.setValue(ev.get("kind", "event"), emit=False)
        self.start, self.end = DateTimeField(), DateTimeField()
        s0 = dt.datetime.fromisoformat(ev["start_utc"]) if ev.get("start_utc") else start or now_utc(); e0 = dt.datetime.fromisoformat(ev["end_utc"]) if ev.get("end_utc") else end or s0 + dt.timedelta(hours=1)
        self.start.setValue(s0); self.end.setValue(e0)
        self.link = QLineEdit(); self.link.setPlaceholderText("https://meet.google.com/…  /  zoom  /  teams"); self.link.setText(ev.get("link", ""))
        self.location = QLineEdit(); self.location.setText(ev.get("location", "")); self.location.setPlaceholderText(tr("مکان (اختیاری)", "Location (optional)"))
        chosen = set(ev.get("reminders", [1440, 120, 15, 0]))
        self.rem = [(m, chip_button(lab, True)) for m, lab in REMINDERS]
        for m, b in self.rem:
            b.setChecked(m in chosen)
        self.repeat = Segmented([(tr("بدون تکرار", "No repeat"), ""), (tr("روزانه", "Daily"), "daily"), (tr("هفتگی", "Weekly"), "weekly"), (tr("ماهانه", "Monthly"), "monthly")], wrap=True)
        self.repeat.setValue((ev.get("recurrence") or {}).get("type", ""), emit=False)
        self.auto = LiquidCheck(tr("پیوند را در لحظه‌ی شروع خودکار باز کن", "Open the link automatically when it starts"), self.theme, bool(ev.get("auto_open")))
        self.notes = QPlainTextEdit(); self.notes.setPlainText(ev.get("notes", "")); self.notes.setMaximumHeight(70)
        self.projects = [(tr("بدون پروژه", "No project"), None)] + [(p.name, p.id) for p in sorted(win.db.all(Project), key=lambda x: x.name.lower())]
        from PyQt5.QtWidgets import QComboBox
        self.project = QComboBox(); [self.project.addItem(t, d) for t, d in self.projects]; self.project.setCurrentIndex(max(0, self.project.findData(ev.get("project_id"))))
        for w in (self.title, self.kind, self.start, self.end, self.link, self.location, self.project):
            self.body.addWidget(w)
        rl = QHBoxLayout(); [rl.addWidget(b) for _m, b in self.rem]; self.body.addWidget(win.label(tr("یادآور: ", "Remind me: ") + tr("یک روز قبل «روز» را می‌گوید، دو ساعت قبل «ساعت» را", "a day before says the DAY, two hours before says the HOUR"), 9, muted=True)); self.body.addLayout(rl)
        for w in (self.repeat, self.auto, self.notes):
            self.body.addWidget(w)
        btns = []
        if event:
            d = GlassButton(tr("حذف", "Delete"), self.theme, icon="trash"); d.clicked.connect(self._delete); btns.append(d)
        c = GlassButton(tr("انصراف", "Cancel"), self.theme); c.clicked.connect(self.reject); ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save)
        self.buttons(*btns, c, ok)

    def values(self) -> Dict[str, Any]:
        wd = [to_tehran(self.start.value()).weekday()] if self.repeat.value() == "weekly" and self.start.value() else None
        rec = {"type": self.repeat.value(), "interval": 1, **({"weekdays": wd} if wd else {})} if self.repeat.value() else None
        return {"title": self.title.text(), "kind": self.kind.value(), "start": self.start.value(), "end": self.end.value(), "link": self.link.text(), "location": self.location.text(), "notes": self.notes.toPlainText(),
                "reminders": [m for m, b in self.rem if b.isChecked()], "recurrence": rec, "auto_open": self.auto.isChecked(), "project_id": self.project.currentData()}

    def _save(self) -> None:
        v = self.values()
        if not v["start"] or not v["end"]:
            self.show_error(tr("زمان شروع و پایان را وارد کنید", "Enter the start and end")); return
        try:
            self.saved = save_event_values(self.db, v, self.event["id"] if self.event else None)
        except (ce.EventError, co.CalendarError) as exc:
            self.show_error(str(exc)); return
        self.accept()

    def _delete(self) -> None:
        self.deleted = True; self.accept()


# ----------------------------------------------------------------------------- the page
def build_calendar(win) -> None:
    page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(10)
    win.cal_view = win.db.get_setting("cal_view", "week"); win.cal_anchor = to_tehran(now_utc()).date()
    bar = QHBoxLayout(); bar.setSpacing(8)
    for txt, fn in (("‹", lambda: _nav(win, -1)), ("›", lambda: _nav(win, 1))):
        b = GlassButton(txt, win.theme); b.setFixedWidth(46); b.clicked.connect(fn); bar.addWidget(b)
    t = GlassButton(tr("امروز", "Today"), win.theme); t.clicked.connect(lambda: _today(win)); bar.addWidget(t)
    win.cal_title = win.label("", 16, True); bar.addWidget(win.cal_title, 1)
    win.cal_seg = Segmented([(tr("روز", "Day"), "day"), (tr("۳ روز", "3 Days"), "3day"), (tr("هفته", "Week"), "week"), (tr("ماه", "Month"), "month")], wrap=False); win.cal_seg.setValue(win.cal_view, emit=False)
    win.cal_seg.changed.connect(lambda v: _set_view(win, v)); bar.addWidget(win.cal_seg)
    nb = GlassButton(tr("رویداد تازه", "New event"), win.theme, primary=True, icon="plus"); nb.clicked.connect(lambda: _new(win)); bar.addWidget(nb)
    lay.addLayout(bar)
    win.cal_quick = QLineEdit(); win.cal_quick.setPlaceholderText(tr("افزودن سریع: جلسه با مشتری هفته‌ی بعد سه‌شنبه 15:00 یک ساعت https://… یادآوری 1d,2h", "Quick add: Call with Acme next Tue 3pm 1h https://… remind 1d,2h"))
    win.cal_quick.returnPressed.connect(lambda: _quick(win)); lay.addWidget(win.cal_quick)
    body = QHBoxLayout(); body.setSpacing(10)
    win.cal_grid, win.cal_month = TimeGrid(win.theme), MonthGrid()
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QScrollArea.NoFrame); sa.setWidget(win.cal_grid); win.cal_scroll = sa
    win.cal_stack = QVBoxLayout(); win.cal_stack.addWidget(sa, 1); win.cal_stack.addWidget(win.cal_month, 1); body.addLayout(win.cal_stack, 1)
    side = win.card(); side.setFixedWidth(290); sl = QVBoxLayout(side); sl.setContentsMargins(14, 12, 14, 12)
    sl.addWidget(win.label(tr("آمار بازه", "Insights"), 12, True)); win.cal_info = QLabel(""); win.cal_info.setWordWrap(True); win.cal_info.setTextFormat(Qt.RichText); win.cal_info.setAlignment(Qt.AlignTop | Qt.AlignLeft); sl.addWidget(win.cal_info, 1)
    body.addWidget(side); lay.addLayout(body, 1)
    win.cal_grid.created.connect(lambda a, b: _new(win, a, b)); win.cal_grid.edit.connect(lambda it: _edit(win, it)); win.cal_grid.moved.connect(lambda it, a, b: _moved(win, it, a, b))
    win.cal_grid.day_clicked.connect(lambda d: _open_day(win, d)); win.cal_month.day_clicked.connect(lambda d: _open_day(win, d))
    win.pages.addWidget(page)


def _set_view(win, v: str) -> None:
    win.cal_view = v; win.db.set_setting("cal_view", v); refresh_calendar(win)


def _nav(win, d: int) -> None:
    win.cal_anchor = shift_anchor(win.cal_view, win.cal_anchor, d); refresh_calendar(win)


def _today(win) -> None:
    win.cal_anchor = to_tehran(now_utc()).date(); refresh_calendar(win)


def _open_day(win, d: dt.date) -> None:
    win.cal_anchor = d; win.cal_view = "day"; win.cal_seg.setValue("day", emit=False); win.db.set_setting("cal_view", "day"); refresh_calendar(win)


def _new(win, start=None, end=None) -> None:
    dlg = EventDialog(win, None, start, end)
    if dlg.exec_() and dlg.saved:
        win.toast(tr("ذخیره شد", "Saved")); win.refresh_all()


def _edit(win, it: Dict[str, Any]) -> None:
    if it.get("_delete"):
        _delete(win, it); return
    if it["source"] == "entry":
        from ..core.models import TimeEntry
        from .pages_new import open_task
        e = win.db.get(TimeEntry, it["id"])
        if e is not None and open_task(win, e) is not None:
            win.refresh_all()
        return
    dlg = EventDialog(win, ce.get_event(win.db, it["id"]))
    if dlg.exec_():
        if dlg.deleted:
            _delete(win, it)
        else:
            win.refresh_all()


def _scope(win, it: Dict[str, Any], verb: str) -> Optional[str]:
    if not it.get("recurring"):
        return "all"
    m = QMessageBox(win); m.setWindowTitle(tr("رویداد تکرارشونده", "Recurring event")); m.setText(tr(f"{verb} چه چیزی؟", f"{verb} which events?"))
    one = m.addButton(tr("فقط این یکی", "Only this one"), QMessageBox.AcceptRole); allb = m.addButton(tr("همه‌ی تکرارها", "All in the series"), QMessageBox.AcceptRole); m.addButton(tr("انصراف", "Cancel"), QMessageBox.RejectRole)
    m.exec_()
    return "this" if m.clickedButton() is one else ("all" if m.clickedButton() is allb else None)


def _delete(win, it: Dict[str, Any]) -> None:
    sc = _scope(win, it, tr("حذف", "Delete"))
    if sc is not None:
        co.delete_item(win.db, it, sc if it["source"] == "event" else "all"); win.refresh_all()


def _moved(win, it: Dict[str, Any], a: dt.datetime, b: dt.datetime) -> None:
    sc = _scope(win, it, tr("جابه‌جایی", "Move"))
    if sc is None:
        refresh_calendar(win); return
    try:
        co.move_item(win.db, it, a, b, sc)
    except (ce.EventError, co.CalendarError) as exc:
        win.toast(str(exc))
    win.refresh_all()


def _quick(win) -> None:
    text = win.cal_quick.text().strip()
    if not text:
        return
    try:
        r = ce.parse_quick(text)
        ce.add_event(win.db, r["title"], r["start"], r["end"], r["kind"], link=r["link"], reminders=r["reminders"], recurrence=r["recurrence"], auto_open=bool(r["link"] and r["kind"] in ("webinar", "meeting")))
    except ce.EventError as exc:
        win.toast(str(exc)); return
    win.cal_quick.clear(); win.cal_anchor = to_tehran(r["start"]).date(); win.toast(tr("رویداد ساخته شد", "Event created")); win.refresh_all()


def insights_html(rs: Dict[str, Any], colors: Dict[str, str]) -> str:
    def hm(m: float) -> str:
        return f"{int(m // 60)}h {int(m % 60)}m"
    rows = [f"<p><b style='font-size:20px'>{hm(rs['total_min'])}</b><br><span style='color:#8DA3DB'>{tr('ثبت‌شده', 'tracked')} · {tr('میانگین روز کاری', 'avg / worked day')} {hm(rs['avg_per_worked_day_min'])}</span></p>"]
    if rs["planned_min"]:
        rows.append(f"<p>{tr('برنامه‌ریزی‌شده', 'Planned')}: <b>{hm(rs['planned_min'])}</b></p>")
    for pr in rs["by_project"][:6]:
        rows.append(f"<p><span style='color:{colors.get(pr['project_id'] or '', '#3C8DFF')}'>●</span> {pr['project']} — <b>{hm(pr['minutes'])}</b> <span style='color:#8DA3DB'>({pr['pct']:.0f}%)</span></p>")
    if rs["peak_hour"] is not None:
        rows.append(f"<p>{tr('ساعت اوج', 'Peak hour')}: <b>{rs['peak_hour']:02d}:00</b> · {tr('بلندترین تمرکز', 'longest focus')}: <b>{hm(rs['longest_focus_min'])}</b></p>")
    if rs["unaccounted_min"]:
        rows.append(f"<p style='color:#FFC83D'>⚠ {tr('حساب‌نشده', 'Unaccounted')}: <b>{hm(rs['unaccounted_min'])}</b></p>")
    if rs["best_day"]:
        rows.append(f"<p>{tr('بهترین روز', 'Best day')}: <b>{rs['best_day'][0]:%a %m-%d}</b> ({hm(rs['best_day'][1])})</p>")
    return "".join(rows) if rs["total_min"] else f"<p style='color:#8DA3DB'>{tr('در این بازه زمانی ثبت نشده', 'Nothing tracked in this range')}</p>"


def refresh_calendar(win) -> None:
    db, view, anchor = win.db, win.cal_view, win.cal_anchor
    colors = co.project_colors(db, PALETTE)
    if view == "month":
        first = anchor.replace(day=1); last = (first + dt.timedelta(days=35)).replace(day=1) - dt.timedelta(days=1)
        grid_days = MonthGrid(); grid_days.anchor = anchor; cells = grid_days.cells(); lo, hi = cells[0], cells[-1]
        sums = {d: da.day_summary(db, d) for d in cells}
        items = co.items_for_range(db, da.day_bounds(lo)[0], da.day_bounds(hi)[1])
        win.cal_month.set_state(anchor, sums, items, colors); rs = da.range_summary(db, first, last)
        win.cal_title.setText(to_fa_digits(f"{anchor:%B %Y}" if is_gregorian() else format_jalali(anchor)))
    else:
        days = span_days(view, anchor)
        sums = {d: da.day_summary(db, d) for d in days}
        items = co.items_for_range(db, da.day_bounds(days[0])[0], da.day_bounds(days[-1])[1])
        win.cal_grid.set_state(days, items, sums, colors); rs = da.range_summary(db, days[0], days[-1])
        win.cal_title.setText(to_fa_digits((format_jalali(days[0]) if len(days) == 1 else f"{format_jalali(days[0])} – {format_jalali(days[-1])}") if not is_gregorian() else (f"{days[0]:%b %d, %Y}" if len(days) == 1 else f"{days[0]:%b %d} – {days[-1]:%b %d, %Y}")))
    win.cal_scroll.setVisible(view != "month"); win.cal_month.setVisible(view == "month")
    win.cal_info.setText(insights_html(rs, colors))
