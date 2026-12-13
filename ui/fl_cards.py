"""The seven dashboard cards of the FreeLog design. Each paints itself in design coordinates (see fl_core.Card); data arrives through ``set_data`` and clicks through ``on_click``."""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, List, Optional

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QBrush, QLinearGradient, QPainterPath, QPen
from PyQt5.QtWidgets import QLineEdit

from ..core.persian import now_utc, tr
from ..services import dash_data as dd
from .fl_core import (ltr, BLUE, CAT, CYAN, DEEP, GREEN, GREEN2, MUT, ORANGE, PURPLE, RED, SKY, TAGS, TXT, TXT2, W_BOLD, W_MED, W_NORMAL, W_SEMI, Card, avatar, font, glass_panel, mountains, qc,
                      ring, spark, tomato)


def hm(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60}h {m % 60}m"


def pill(p, r: QRectF, c1: str, c2: str, alpha: int = 255) -> None:
    g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc(c1, alpha)); g.setColorAt(1, qc(c2, alpha))
    p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)


def disc(p, card: Card, x: float, y: float, d: float, c1: str, c2: str) -> None:
    r = card.R(x, y, d, d); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc(c1)); g.setColorAt(1, qc(c2))
    p.setPen(QPen(qc("#FFFFFF", 60), 1.2)); p.setBrush(QBrush(g)); p.drawEllipse(r)


class StatCard(Card):
    DH = 123.0

    def __init__(self, win, kind: str, dw: float, tint: str, on_click: Callable[[], None]) -> None:
        self.DW, self.kind, self.TINT, self._go, self.d = dw, kind, tint, on_click, {}
        super().__init__(win)

    def set_data(self, d: Dict[str, Any]) -> None:
        self.d = d; self.update()

    def on_click(self, key: str) -> None:
        self._go()

    def draw(self, p) -> None:
        d, k = self.d, self.kind
        self.hit(0, 0, self.DW, self.DH, "go")
        if not d:
            return
        spec = {"tracked": ("clock", BLUE, DEEP, tr("زمان ثبت‌شده امروز", "Tracked Today"), SKY), "billable": ("dollar", GREEN2, "#0A8F5B", tr("سود قابل‌صورتحساب", "Billable"), GREEN),
                "tasks": ("check", "#9B5BFF", "#5B2BD6", tr("تسک‌های تکمیل‌شده", "Tasks Completed"), "#9B7BFF"), "focus": ("star", GREEN2, "#0A8F5B", tr("امتیاز تمرکز", "Focus Score"), GREEN)}[k]
        icon, c1, c2, title, line = spec
        ring_w = 90 if k == "tasks" else 0                                    # the ring owns the trailing side of the tasks card
        disc(p, self, 14, 14, 54, c1, c2)
        if icon == "dollar":
            self.T(p, 14, 14, 54, 54, "$", "#FFFFFF", 28, W_BOLD, "c")
        elif icon == "star":
            self.icon(p, "star", 27, 27, 28, "#FFE066", fill=True, width=1.2)
        else:
            self.icon(p, icon, 27, 27, 28, "#FFFFFF", width=2.2)
        self.T(p, 80, 12, self.DW - 94 - ring_w, 24, title, TXT2, 15, W_MED)
        if k == "tracked":
            self.T(p, 80, 36, 140, 44, ltr(hm(d["tracked_min"])), TXT, 31, W_BOLD)
            if d["delta_pct"] is not None:
                up = d["delta_pct"] >= 0
                self.T(p, self.DW - 104, 44, 92, 26, ltr(f"{'↑' if up else '↓'} {d['delta_pct']:+d}%"), GREEN if up else RED, 14.5, W_SEMI, "r")
            spark(p, self.R(8, 82, self.DW - 16, 38), d["spark"], line, True)
        elif k == "billable":
            self.T(p, 80, 36, 150, 44, ltr(hm(d["billable_min"])), TXT, 31, W_BOLD)
            self.T(p, self.DW - 150, 84, 134, 28, ltr(f"{'$' if d['currency'] == 'USD' else d['currency'] + ' '}{d['amount']:,.2f}"), GREEN, 16.5, W_BOLD, "r")
            spark(p, self.R(8, 84, self.DW - 170, 36), d["bill_spark"], line, True, 2.0)
        elif k == "tasks":
            self.T(p, 80, 36, self.DW - 94 - ring_w, 44, tr(f"{d['tasks_done']} از {d['tasks_total']}", f"{d['tasks_done']} of {d['tasks_total']}"), TXT, 31, W_BOLD)
            c = self.R(self.DW - 60, 61, 0, 0).topLeft()
            ring(p, c, 34 * self.k, 7 * self.k, d["tasks_pct"] / 100.0, CYAN, "#4A6BFF")
            r = self.R(self.DW - 96, 42, 72, 38); p.setFont(font(19 * self.k, W_BOLD)); p.setPen(qc(TXT)); p.drawText(r, int(Qt.AlignCenter), ltr(f"{d['tasks_pct']}%"))
        else:
            self.T(p, 80, 36, 190, 44, ltr(f"{d['focus']} / 100"), TXT, 31, W_BOLD)
            spark(p, self.R(self.DW * 0.3, 44, self.DW * 0.68, 74), d["focus_spark"], line, True, 2.4)


class ActivityCard(Card):
    DW, DH = 775.0, 294.0
    TABS = [("today", 422, 76), ("7d", 502, 70), ("30d", 580, 80), ("custom", 666, 92)]

    def __init__(self, win, on_span: Callable[[str], None]) -> None:
        super().__init__(win)
        self.span, self._on_span, self.d, self.tip = "today", on_span, {}, -1

    def set_data(self, d: Dict[str, Any]) -> None:
        self.d = d; self.update()

    def on_click(self, key: str) -> None:
        if key.startswith("tab:"):
            self.span = key[4:]; self._on_span(self.span)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        bars = self.d.get("bars", [])
        if bars:
            cr = self.R(18, 72, 739, 142)
            i = int((e.pos().x() - cr.left()) / max(1.0, cr.width()) * len(bars)) if not self.rtl else int((cr.right() - e.pos().x()) / max(1.0, cr.width()) * len(bars))
            if 0 <= i < len(bars) and cr.top() - 6 <= e.pos().y() <= cr.bottom() + 20:
                b = bars[i]; self.setToolTip(f"{b['label']}:00 · {hm(b['value'])}" if self.span == "today" else f"{b['label']} · {hm(b['value'])}")
            else:
                self.setToolTip("")
        super().mouseMoveEvent(e)

    def draw(self, p) -> None:
        self.icon(p, "chart", 16, 14, 28, SKY, width=2.2); self.T(p, 56, 12, 300, 34, tr("فعالیت زمان", "Time Activity"), TXT, 22, W_BOLD)
        names = {"today": tr("امروز", "Today"), "7d": tr("7 روز گذشته", "7 Days"), "30d": tr("30 روز گذشته", "30 Days"), "custom": tr("سفارشی", "Custom")}
        for key, x, w in self.TABS:
            self.hit(x, 12, w, 40, f"tab:{key}")
            if key == self.span:
                pill(p, self.R(x, 12, w, 40), BLUE, DEEP)
            self.T(p, x, 12, w - (24 if key == "custom" else 0), 40, names[key], TXT if key == self.span else TXT2, 15.5, W_SEMI if key == self.span else W_MED, "c")
            if key == "custom":
                self.icon(p, "calendar", x + w - 30, 20, 22, TXT2, width=1.8)
        d = self.d
        cr = self.R(18, 72, 739, 142)
        p.setPen(QPen(qc("#FFFFFF", 14), 1))
        for i in range(1, 4):
            y = cr.top() + cr.height() * i / 4; p.drawLine(QPointF(cr.left(), y), QPointF(cr.right(), y))
        bars, mx = d.get("bars", []), d.get("max", 0)
        n = max(1, len(bars)); pitch = cr.width() / n; bw = pitch * 0.62
        for i, b in enumerate(bars):
            h = max(4.0, (b["value"] / mx if mx else 0.0) * cr.height() * 0.97)
            x = (cr.right() - (i + 1) * pitch + (pitch - bw) / 2) if self.rtl else cr.left() + i * pitch + (pitch - bw) / 2
            r = QRectF(x, cr.bottom() - h, bw, h)
            c1, c2 = CAT.get(b["cat"], CAT["idle"])
            if b["cat"] == "peak":
                glow = QPainterPath(); glow.addRoundedRect(r.adjusted(-3, -3, 3, 3), 6, 6); p.fillPath(glow, qc(c2, 60))
            g = QLinearGradient(r.topLeft(), r.bottomLeft()); g.setColorAt(0, qc(c1)); g.setColorAt(1, qc(c2, 235))
            path = QPainterPath(); path.addRoundedRect(r, min(5.0, bw / 2), min(5.0, bw / 2)); p.fillPath(path, QBrush(g))
        labels = d.get("labels", [])
        for i, s_ in enumerate(labels):
            wl = self.tw(s_, 13, W_MED) + 10
            cx = 18 + 739 * (i / max(1, len(labels) - 1))
            self.T(p, min(max(cx - wl / 2, 18), 18 + 739 - wl), 222, wl, 22, s_, MUT, 13, W_MED, "c")           # the first / last label stay inside the chart
        lg = d.get("legend", {})
        slot = 739 / 4.0
        for i, (key, name) in enumerate((("focus", tr("کار متمرکز", "Focused Work")), ("meet", tr("جلسات", "Meetings")), ("admin", tr("مدیریت", "Admin")), ("idle", tr("بیکار", "Idle")))):
            x = 18 + i * slot
            disc(p, self, x, 257, 14, CAT[key][0], CAT[key][1]); self.T(p, x + 22, 248, slot - 30, 22, name, TXT, 14.5, W_SEMI); self.T(p, x + 22, 268, slot - 30, 20, ltr(f"({hm(lg.get(key, 0))})"), MUT, 13, W_MED)


class PomodoroCard(Card):
    """Focus timer: phase chips, a glowing progress ring with a moving knob, cycle dots, and Start / Reset / Skip."""
    DW, DH = 275.0, 294.0
    COLORS = {"work": (CYAN, "#035EF3"), "short": ("#34D399", "#0E9F6E"), "long": ("#C4A1FF", "#7C3AED")}

    def __init__(self, win) -> None:
        super().__init__(win)
        self._t = QTimer(self); self._t.setInterval(1000); self._t.timeout.connect(self.update); self._t.start()

    def on_click(self, key: str) -> None:
        w = self.win
        if key == "start":
            w.pomo_toggle()
        elif key == "reset":
            w.pomo_do_reset()
        elif key == "skip":
            fn = getattr(w.pomo, "skip", None)
            if callable(fn):
                fn(); w.refresh_all()
        elif key == "gear":
            w.goto("settings")
        self.update()

    def state(self) -> Dict[str, Any]:
        from ..services import pomodoro as pm
        po = self.win.pomo
        ph = po.phase
        running = ph != pm.IDLE
        secs = po.remaining() if running else int(getattr(po.cfg, "work_min", 25) * 60)
        total = po.duration() if running else max(1, secs)
        key = {pm.WORK: "work", pm.SHORT: "short", pm.LONG: "long"}.get(ph, "work")
        done = 0
        try:
            st = po.state()
            for k in ("cycles_done", "completed", "cycle", "cycles", "sessions"):
                if isinstance(st.get(k), int):
                    done = st[k]; break
        except Exception:  # noqa: BLE001
            pass
        per = int(getattr(po.cfg, "cycles_before_long", 4) or 4)
        return {"key": key, "running": running, "paused": bool(getattr(po, "paused", False)), "secs": max(0, int(secs)), "total": max(1, int(total)), "done": done % per if per else 0, "per": per,
                "label": {"work": tr("زمان تمرکز", "Focus Time"), "short": tr("استراحت کوتاه", "Short Break"), "long": tr("استراحت بلند", "Long Break")}[key]}

    def draw(self, p) -> None:
        st = self.state(); c1, c2 = self.COLORS[st["key"]]
        tomato(p, self.R(30, 28, 0, 0).topLeft(), 13 * self.k); self.T(p, 52, 12, 170, 34, "Pomodoro Timer", TXT, 17.5, W_BOLD)
        self.icon(p, "gear", 240, 17, 24, TXT2); self.hit(236, 12, 34, 34, "gear")
        cw = 78
        for i, (k, label) in enumerate((("work", tr("تمرکز", "Focus")), ("short", tr("کوتاه", "Short")), ("long", tr("بلند", "Long")))):
            x = 14 + i * (cw + 6); r = self.R(x, 50, cw, 26)
            if k == st["key"]:
                pill(p, r, self.COLORS[k][0], self.COLORS[k][1], 215)
            else:
                p.setPen(QPen(qc("#3C7DFF", 90), 1)); p.setBrush(qc("#0B2A8E", 80)); p.drawRoundedRect(r, 13 * self.k, 13 * self.k)
            self.T(p, x, 50, cw, 26, label, TXT if k == st["key"] else TXT2, 13, W_SEMI, "c")
        c = self.R(137.5, 164, 0, 0).topLeft(); R = 72 * self.k
        halo = QRadialGradient_ring(c, 100 * self.k); p.setPen(Qt.NoPen); p.setBrush(QBrush(halo)); p.drawEllipse(c, 100 * self.k, 100 * self.k)
        frac = (1 - st["secs"] / st["total"]) if st["running"] else 0.0
        import math
        for i in range(60):                                                              # fine minute ticks around the ring
            a = math.radians(90 - i * 6); big = i % 5 == 0
            p.setPen(QPen(qc(c1 if (i / 60.0) <= frac and st["running"] else "#7FA2FF", 150 if big else 70), 1.6 if big else 1.0))
            p.drawLine(QPointF(c.x() + (R + 12 * self.k) * math.cos(a), c.y() - (R + 12 * self.k) * math.sin(a)), QPointF(c.x() + (R + (17 if big else 15) * self.k) * math.cos(a), c.y() - (R + (17 if big else 15) * self.k) * math.sin(a)))
        ring(p, c, R, 9 * self.k, frac if st["running"] else 0.0, c1, c2, "#16307E")
        if st["running"] and frac > 0:
            a = math.radians(90 - 360 * frac); kp = QPointF(c.x() + R * math.cos(a), c.y() - R * math.sin(a))
            p.setPen(Qt.NoPen); p.setBrush(qc(c1, 70)); p.drawEllipse(kp, 11 * self.k, 11 * self.k); p.setBrush(qc("#FFFFFF")); p.drawEllipse(kp, 6 * self.k, 6 * self.k)
        r = self.R(52, 128, 171, 58); p.setFont(font(44 * self.k, W_BOLD)); p.setPen(qc(TXT)); p.drawText(r, int(Qt.AlignCenter), f"{st['secs'] // 60:02d}:{st['secs'] % 60:02d}")
        self.T(p, 52, 182, 171, 22, st["label"] if not st["paused"] else tr("مکث", "Paused"), TXT2, 14, W_MED, "c")
        w_dots = st["per"] * 16
        for i in range(st["per"]):
            d = self.R(137.5 - w_dots / 2 + i * 16 + 4, 210, 9, 9); p.setPen(Qt.NoPen); p.setBrush(qc(c1) if i < st["done"] else qc("#7FA2FF", 70)); p.drawEllipse(d)
        run = st["running"] and not st["paused"]
        b = self.R(18, 242, 132, 44); pill(p, b, "#0199FE", "#0032E3"); self.hit(18, 242, 132, 44, "start")
        self.icon(p, "play", 40, 254, 20, "#FFFFFF", fill=True, width=1.0)
        self.T(p, 66, 242, 80, 44, tr("مکث", "Pause") if run else (tr("ادامه", "Resume") if st["paused"] else tr("شروع", "Start")), TXT, 16.5, W_BOLD)
        for x, ic, key in ((160, "reset", "reset"), (214, "arrow", "skip")):
            rb = self.R(x, 242, 44, 44); p.setPen(QPen(qc("#3C7DFF", 150), 1.4)); p.setBrush(qc("#0A2A8A", 170)); p.drawEllipse(rb); self.icon(p, ic, x + 11, 253, 22, TXT, width=1.9); self.hit(x, 242, 44, 44, key)


def QRadialGradient_ring(c: QPointF, r: float):
    from PyQt5.QtGui import QRadialGradient
    g = QRadialGradient(c, r); g.setColorAt(0.62, qc("#0B5BFF", 0)); g.setColorAt(0.86, qc("#0B5BFF", 70)); g.setColorAt(1, qc("#0B5BFF", 0)); return g


class CalendarCard(Card):
    DW, DH = 300.0, 449.0
    WD = {"en": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], "fa": ["ش", "ی", "د", "س", "چ", "پ", "ج"]}

    def __init__(self, win) -> None:
        super().__init__(win)
        self.grid: Dict[str, Any] = {}; self.events: List[Dict[str, Any]] = []; self.title = ""; self.shift = 0

    def set_data(self, grid, events, title) -> None:
        self.grid, self.events, self.title = grid, events, title; self.update()

    def on_click(self, key: str) -> None:
        if key == "prev": self.shift -= 1; self.win.refresh_dashboard_page()
        elif key == "next": self.shift += 1; self.win.refresh_dashboard_page()
        elif key.startswith("day:") or key == "all": self.win.goto("calendar")
        elif key.startswith("ev:"):
            link = self.events[int(key[3:])].get("link")
            if link:
                from PyQt5.QtCore import QUrl
                from PyQt5.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl(link))
            else:
                self.win.goto("calendar")

    def draw(self, p) -> None:
        from ..core.persian import is_gregorian
        self.icon(p, "calendar", 16, 14, 28, SKY, width=2.0); self.T(p, 56, 12, 170, 34, self.title, TXT, 17.5, W_BOLD)
        self.icon(p, "chev_l", 232, 18, 22, TXT2); self.hit(228, 12, 32, 34, "prev"); self.icon(p, "chev_r", 266, 18, 22, TXT); self.hit(262, 12, 32, 34, "next")
        names = self.WD["en" if is_gregorian() else "fa"]
        for i, n in enumerate(names):
            self.T(p, 29 + 40 * i - 20, 58, 40, 24, n, MUT, 13.5, W_MED, "c")
        rows = self.grid.get("rows", []); pitch = 33.0 if len(rows) <= 5 else 28.0
        for ri, row in enumerate(rows):
            for ci, c in enumerate(row):
                cx, cy = 29 + 40 * ci, 104 + pitch * ri
                if c["today"]:
                    pill(p, self.R(cx - 19, cy - 15, 38, 30), "#2F7BFF", "#1550E6")
                self.T(p, cx - 20, cy - 14, 40, 28, str(c["day"]), TXT if c["in_month"] else TXT, 15, W_BOLD if c["today"] else W_MED, "c", 255 if c["in_month"] else 85)
                if c["event"] and not c["today"]:
                    p.setPen(Qt.NoPen); p.setBrush(qc(CYAN)); p.drawEllipse(self.R(cx - 2, cy + 10, 4, 4))
                self.hit(cx - 20, cy - 15, 40, 30, f"day:{c['date']}")
        self.T(p, 16, 262, 160, 26, tr("رویدادهای پیش رو", "Upcoming Events"), TXT, 15.5, W_BOLD)
        self.T(p, 178, 262, 84, 26, tr("مشاهده همه", "View all"), CYAN, 12.5, W_SEMI, "r"); self.icon(p, "arrow", 266, 267, 16, CYAN, width=2.0); self.hit(172, 258, 118, 32, "all")
        cols = [SKY, "#9F6BFF", GREEN]
        for i, e in enumerate(self.events[:3]):
            y = 292 + 51 * i
            disc(p, self, 22, y + 14, 14, cols[i % 3], cols[i % 3])
            self.T(p, 48, y + 4, 190, 24, e["title"], TXT, 15.5, W_BOLD); self.T(p, 48, y + 26, 190, 20, e["when"], MUT, 13.5, W_MED)
            box = self.R(246, y + 8, 40, 34); p.setPen(QPen(qc("#3C7DFF", 120), 1)); p.setBrush(qc("#1B4FD8", 110)); p.drawRoundedRect(box, 9, 9)
            self.icon(p, {"video": "video", "deadline": "flag", "task": "rocket"}.get(e["kind"], "calendar"), 255, y + 14, 22, "#8EC3FF", width=1.7); self.hit(246, y + 4, 40, 40, f"ev:{i}")


class TasksCard(Card):
    DW, DH = 407.0, 285.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.flt, self.rows, self.counts = "all", [], {"all": 0, "today": 0, "overdue": 0, "completed": 0}
        self.edit = QLineEdit(self); self.edit.setPlaceholderText(tr("افزودن تسک جدید...", "Add new task...")); self.edit.returnPressed.connect(self._add)
        self.edit.setStyleSheet("QLineEdit{background:transparent;border:none;color:#C7D5FA;font-size:14px;}QLineEdit:focus{color:#FFFFFF;border-bottom:1px solid #3C7DFF;}")

    def set_data(self, rows, counts) -> None:
        self.rows, self.counts = rows, counts; self.update()

    def resizeEvent(self, e) -> None:  # noqa: N802
        self.edit.setGeometry(self.R(44, 246, 340, 28).toRect()); super().resizeEvent(e)

    def _add(self) -> None:
        t = self.edit.text().strip()
        if not t:
            return
        try:
            dd.quick_add_task(self.win.db, t)
        except ValueError as exc:
            self.win.toast(str(exc)); return
        self.edit.clear(); self.win.refresh_all()

    def on_click(self, key: str) -> None:
        if key.startswith("f:"):
            self.flt = key[2:]; self.win.refresh_dashboard_page()
        elif key == "all":
            self.win.goto("tasks")
        elif key.startswith("chk:"):
            from ..services import catchup
            catchup.complete(self.win.db, key[4:]) if not self._is_done(key[4:]) else self._reopen(key[4:]); self.win.refresh_all()
        elif key.startswith("star:"):
            from ..core.models import TimeEntry
            e = self.win.db.get(TimeEntry, key[5:])
            if e is not None:
                e.important = not e.important; self.win.db.save(e); self.win.refresh_all()
        elif key.startswith("open:"):
            from ..core.models import TimeEntry
            from .pages_new import open_task
            e = self.win.db.get(TimeEntry, key[5:])
            if e is not None and open_task(self.win, e) is not None:
                self.win.refresh_all()

    def _is_done(self, eid: str) -> bool:
        return any(r["id"] == eid and r["done"] for r in self.rows)

    def _reopen(self, eid: str) -> None:
        from ..core.models import Status, TimeEntry
        e = self.win.db.get(TimeEntry, eid)
        if e is not None:
            e.column, e.status, e.completed_at = "backlog", Status.PLANNED, None; self.win.db.save(e)

    def draw(self, p) -> None:
        disc(p, self, 16, 12, 30, BLUE, "#0A55E0"); self.icon(p, "check", 22, 18, 18, "#FFFFFF", width=2.4); self.T(p, 56, 12, 200, 32, tr("تسک‌های من", "My Tasks"), TXT, 20, W_BOLD)
        self.T(p, 268, 12, 100, 32, tr("مشاهده همه", "View all"), CYAN, 14, W_SEMI, "r"); self.icon(p, "arrow", 374, 20, 16, CYAN, width=2.0); self.hit(262, 8, 130, 40, "all")
        c = self.counts
        items = [("all", tr("همه", "All")), ("today", tr("امروز", "Today")), ("overdue", tr("سررسید گذشته", "Overdue")), ("completed", tr("انجام‌شده", "Completed"))]
        texts = [f"{lab} ({c[k]})" for k, lab in items]
        size = 14.0
        widths = [self.tw(t_, size, W_SEMI) + 22 for t_ in texts]
        while sum(widths) > self.DW - 28 - 6 * 3 and size > 10.5:
            size -= 0.5; widths = [self.tw(t_, size, W_SEMI) + 22 for t_ in texts]
        x = 14.0
        for (key, _lab), t_, w in zip(items, texts, widths):
            r = self.R(x, 56, w, 30)
            if key == self.flt:
                pill(p, r, BLUE, "#0A55E0")
            elif key == "overdue" and c["overdue"]:
                p.setPen(QPen(qc(RED, 150), 1.2)); p.setBrush(qc("#7A0E2B", 120)); p.drawRoundedRect(r, 15, 15)
            self.T(p, x, 56, w, 30, ltr(t_) if False else t_, (RED if key == "overdue" and c["overdue"] else TXT), size, W_SEMI if key == self.flt else W_MED, "c")
            self.hit(x, 56, w, 30, f"f:{key}"); x += w + 6
        for i, t in enumerate(self.rows[:4]):
            y = 94 + 37.5 * i
            box = self.R(16, y + 8, 20, 20); p.setPen(QPen(qc(TXT2, 200), 1.6)); p.setBrush(qc(GREEN, 220) if t["done"] else Qt.NoBrush); p.drawRoundedRect(box, 5, 5)
            if t["done"]:
                self.icon(p, "check", 18, y + 10, 16, "#FFFFFF", width=2.6)
            self.hit(10, y + 2, 34, 32, f"chk:{t['id']}")
            tcol = TXT2 if t["done"] else TXT
            self.T(p, 50, y + 2, 150, 34, t["title"], tcol, 15, W_MED); self.hit(50, y + 2, 150, 34, f"open:{t['id']}")
            if t["important"]:
                self.icon(p, "star", 182, y + 10, 16, "#FFC83D", fill=True, width=1.0)
            self.hit(180, y + 4, 22, 28, f"star:{t['id']}")
            if t["project"]:
                bg, fg = TAGS[sum(map(ord, t["project"])) % len(TAGS)]; w = min(86, self.tw(t["project"], 12.5, W_SEMI) + 22)
                p.setPen(QPen(qc(fg, 90), 1)); p.setBrush(qc(bg, 190)); p.drawRoundedRect(self.R(206, y + 7, w, 24), 12, 12); self.T(p, 206, y + 7, w, 24, t["project"], fg, 12.5, W_SEMI, "c")
            lab = {"overdue": tr("سررسید گذشته", "Overdue"), "today": tr("امروز", "Today"), "tomorrow": tr("فردا", "Tomorrow")}.get(t["due"], t["due"])
            if t["overdue"]:
                self.T(p, 302, y + 4, 96, 30, lab, RED, 13.5, W_SEMI, "r")
            else:
                self.T(p, 302, y + 4, 96, 30, lab, TXT2, 14, W_MED, "r")
        self.icon(p, "plus", 16, 248, 20, TXT2, width=2.0)


class KanbanCard(Card):
    DW, DH = 448.0, 285.0
    COLS = [("todo", 10, 138, "#0B58D6", "#0A3FA0", "#0B4FC8"), ("doing", 159, 136, "#5B3BE0", "#3A1FA8", "#4B2BD1"), ("done", 306, 132, "#0A8A68", "#067A5C", "#067A5C")]

    def __init__(self, win) -> None:
        super().__init__(win)
        self.data: Dict[str, Any] = {}

    def set_data(self, d) -> None:
        self.data = d; self.update()

    def on_click(self, key: str) -> None:
        if key == "all":
            self.win.goto("board")
        elif key.startswith("add:"):
            self.win.new_task({"column": {"todo": "backlog", "doing": "in_progress", "done": "done"}[key[4:]]})
        elif key.startswith("open:"):
            from ..core.models import TimeEntry
            from .pages_new import open_task
            e = self.win.db.get(TimeEntry, key[5:])
            if e is not None and open_task(self.win, e) is not None:
                self.win.refresh_all()

    def draw(self, p) -> None:
        r = self.R(14, 12, 30, 30); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc("#3FA0FF")); g.setColorAt(1, qc("#0A55E0")); p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(r, 8, 8)
        self.icon(p, "board", 20, 18, 18, "#FFFFFF", width=2.0); self.T(p, 54, 12, 220, 32, tr("برد کانبان", "Kanban Board"), TXT, 20, W_BOLD)
        self.T(p, 290, 12, 110, 32, tr("مشاهده همه", "View all"), CYAN, 14, W_SEMI, "r"); self.icon(p, "arrow", 406, 20, 16, CYAN, width=2.0); self.hit(284, 8, 150, 40, "all")
        names = {"todo": tr("انجام شود", "To Do"), "doing": tr("در حال انجام", "In Progress"), "done": tr("انجام شده", "Done")}
        for key, x, w, c1, c2, btn in self.COLS:
            col = self.data.get(key, {"count": 0, "cards": []})
            body = self.R(x, 58, w, 218); p.setPen(QPen(qc("#FFFFFF", 16), 1)); p.setBrush(qc("#0A2A7A", 70)); p.drawRoundedRect(body, 10, 10)
            hr = self.R(x, 58, w, 30); g = QLinearGradient(hr.topLeft(), hr.topRight()); g.setColorAt(0, qc(c1)); g.setColorAt(1, qc(c2)); p.setPen(Qt.NoPen); p.setBrush(QBrush(g)); p.drawRoundedRect(hr, 8, 8)
            self.T(p, x + 10, 58, w - 36, 30, f"{names[key]} ({col['count']})", TXT, 14.5, W_BOLD); self.icon(p, "grip", x + w - 24, 63, 18, TXT2, fill=True, width=0.6, alpha=170)
            for i, cd in enumerate(col["cards"][:2]):
                y = 96 + (60 if key != "done" else 44) * i; h = 52 if key != "done" else 36
                cr = self.R(x + 6, y, w - 12, h); p.setPen(QPen(qc("#3C7DFF", 70), 1)); p.setBrush(qc("#123A9C", 120)); p.drawRoundedRect(cr, 8, 8)
                if key == "done":
                    disc(p, self, x + 12, y + 9, 18, GREEN, "#0A8F5B"); self.icon(p, "check", x + 15, y + 12, 12, "#FFFFFF", width=2.6); self.T(p, x + 36, y, w - 48, h, cd["title"], TXT, 14, W_MED)
                else:
                    self.T(p, x + 14, y + 4, w - 26, 24, cd["title"], TXT, 14, W_MED)
                    self.icon(p, "clock", x + 14, y + 31, 13, MUT, width=1.8); self.T(p, x + 32, y + 28, 44, 20, f"{max(1, round(cd['est_min'] / 60))}h" if cd["est_min"] else "—", MUT, 13, W_MED)
                    for j, ch in enumerate(cd["assignees"][:2] or ["•"]):
                        c = self.R(x + w - 30 - 15 * j, y + 38, 0, 0).topLeft(); avatar(p, c, 9 * self.k, ch, ["#3C7DFF", "#9F6BFF"][j % 2])
                self.hit(x + 6, y, w - 12, h, f"open:{cd['id']}")
            br = self.R(x + 6, 244, w - 12, 30); p.setPen(Qt.NoPen); p.setBrush(qc(btn, 235)); p.drawRoundedRect(br, 8, 8)
            self.icon(p, "plus", x + w / 2 - 44, 251, 16, "#FFFFFF", width=2.2); self.T(p, x + w / 2 - 24, 244, 80, 30, tr("افزودن کارت", "Add task"), TXT, 14, W_SEMI); self.hit(x + 6, 244, w - 12, 30, f"add:{key}")


class ProjectCard(Card):
    """Project Health. Its shape is an L: a small card (image) on top-left and a wide card (progress, budget, milestone) below - the calendar fits into the notch."""
    DW, DH = 500.0, 285.0
    MIRROR, FLIP_TEXT = False, False

    def __init__(self, win) -> None:
        super().__init__(win)
        self.d: Optional[Dict[str, Any]] = None

    def set_data(self, d) -> None:
        self.d = d; self.update()

    def shape(self) -> QPainterPath:
        a = QPainterPath(); a.addRoundedRect(self.R(0, 0, 188, 156), 18 * self.k, 18 * self.k)
        b = QPainterPath(); b.addRoundedRect(self.R(0, 146, 500, 139), 18 * self.k, 18 * self.k)
        return a.united(b)

    def panel(self, p) -> None:
        glass_panel(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), 18 * self.k, "blue", self.shape())

    def on_click(self, key: str) -> None:
        self.win.goto("pm")

    def draw(self, p) -> None:
        self.hit(0, 0, 500, 285, "go")
        self.icon(p, "chart", 14, 14, 28, SKY, width=2.2); self.T(p, 50, 12, 134, 34, tr("سلامت پروژه", "Project Health"), TXT, 19, W_BOLD)
        d = self.d
        mountains(p, self.R(12, 50, 164, 98), 8 * self.k)
        if not d:
            self.T(p, 14, 160, 400, 40, tr("هنوز پروژه‌ای نیست", "No project yet"), MUT, 16, W_MED); return
        self.T(p, 14, 154, 176, 30, d["name"], TXT, 17, W_BOLD)
        col = {"on_track": ("#0B8F5B", "#6BFFB8", tr("در مسیر", "On Track")), "at_risk": ("#9A6A00", "#FFD36B", tr("در خطر", "At Risk")), "off_track": ("#8F1030", "#FF8AA5", tr("عقب", "Behind"))}[d["status"]]
        p.setPen(Qt.NoPen); p.setBrush(qc(col[0], 210)); p.drawRoundedRect(self.R(196, 156, 84, 26), 13, 13); self.T(p, 196, 156, 84, 26, col[2], col[1], 13.5, W_BOLD, "c")
        self.T(p, 380, 150, 106, 36, f"{d['progress']:.0f}%", TXT, 24, W_BOLD, "r")
        tr_ = self.R(14, 196, 472, 8); p.setBrush(qc("#0C2F8F", 220)); p.drawRoundedRect(tr_, 4, 4)
        fr = QRectF(tr_.x(), tr_.y(), tr_.width() * min(1.0, d["progress"] / 100.0), tr_.height())
        if self.rtl:
            fr = QRectF(tr_.right() - fr.width(), tr_.y(), fr.width(), tr_.height())
        g = QLinearGradient(fr.topLeft(), fr.topRight()); g.setColorAt(0, qc(SKY)); g.setColorAt(1, qc(CYAN)); p.setBrush(QBrush(g)); p.drawRoundedRect(fr, 4, 4)
        self.icon(p, "doc", 14, 222, 34, "#7FB2FF", width=1.5); self.icon(p, "dollar", 22, 230, 16, "#7FB2FF", width=1.6)
        cur = "$" if d["currency"] == "USD" else d["currency"] + " "
        self.T(p, 58, 216, 170, 26, f"{cur}{d['amount_used']:,.0f} / {cur}{(d['amount_budget'] or 0):,.0f}", TXT, 16, W_BOLD); self.T(p, 58, 240, 170, 22, tr("بودجه مصرف‌شده", "Budget used"), MUT, 13.5, W_MED)
        p.setPen(QPen(qc("#FFFFFF", 30), 1)); p.drawLine(self.R(236, 220, 0, 0).topLeft(), self.R(236, 262, 0, 0).topLeft())
        self.T(p, 248, 214, 40, 44, str(d["milestones_open"]), TXT, 32, W_BOLD)
        self.T(p, 280, 216, 130, 26, d["milestone"].strftime("%b %d, %Y") if d["milestone"] else "—", TXT, 15, W_BOLD); self.T(p, 280, 240, 130, 22, tr("موعد بعدی", "Next milestone"), MUT, 13.5, W_MED)
        spark(p, self.R(330, 222, 164, 52), d["spark"], SKY, True, 2.2, True)
