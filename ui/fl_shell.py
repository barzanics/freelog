"""The FreeLog window shell from the design: sidebar (logo, 9 sections, privacy card), header (avatar, greeting, search, bell, theme, settings, window controls), the dashboard page that
places the seven cards, the status strip, the section sub-navigation, the About page and the frameless-window edge resizer.

Every page the app has is still reachable: each of the nine sidebar sections owns a *group* of pages (shown as chips under the header) and Ctrl+K opens the command palette."""
from __future__ import annotations

import datetime as dt
import getpass
import logging
from pathlib import Path
from typing import Dict, List, Optional

from PyQt5.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QLinearGradient, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ..core.persian import format_jalali, is_gregorian, now_utc, to_tehran, tr
from ..services import calendar_events as ce, dash_data as dd
from . import branding
from .fl_cards import ActivityCard, CalendarCard, KanbanCard, PomodoroCard, ProjectCard, StatCard, TasksCard, pill
from .fl_core import BLUE, CYAN, DEEP, GOLD, GREEN, MUT, RED, SKY, TXT, TXT2, W_BOLD, W_MED, W_SEMI, Card, avatar, draw_icon, font, glass_panel, qc
from .strings import S

log = logging.getLogger("worktracker.fl_shell")
PRIMARY = [("dashboard", "home", "داشبورد", "Dashboard", "dashboard"), ("tasks", "tasks", "تسک‌ها", "Tasks", "tasks"), ("projects", "folder", "پروژه‌ها", "Projects", "projects"),
           ("calendar", "calendar", "تقویم", "Calendar", "calendar"), ("time_reports", "pie", "گزارش‌های زمان", "Time Reports", "reports"), ("clients", "users", "کلاینت‌ها", "Clients", "billing"),
           ("insights", "chart", "بینش‌ها", "Insights", "analytics"), ("settings", "gear", "تنظیمات", "Settings", "settings"), ("about", "info", "درباره", "About", "about")]
GROUPS = {"dashboard": ["dashboard"], "tasks": ["tasks", "today", "lists", "board", "catchup", "matrix", "planner"], "projects": ["projects", "pm"], "calendar": ["calendar"],
          "time_reports": ["reports", "entries", "screenshots", "client_reports"], "clients": ["billing", "team"], "insights": ["analytics", "habits", "goals", "routines"], "settings": ["settings", "vault", "tools"], "about": ["about"]}


def group_of(page_key: str) -> str:
    return next((g for g, keys in GROUPS.items() if page_key in keys), "dashboard")


def landing(group: str) -> str:
    return next(p[4] for p in PRIMARY if p[0] == group)


def user_name(db) -> str:
    n = db.get_setting("user_name", "")
    if n:
        return str(n)
    try:
        return getpass.getuser().replace(".", " ").title().split()[0]
    except Exception:  # noqa: BLE001
        return "Alex"


def greeting(db, now: Optional[dt.datetime] = None) -> str:
    h = to_tehran(now or now_utc()).hour
    word = (tr("صبح بخیر", "Good morning") if h < 12 else tr("ظهر بخیر", "Good afternoon") if h < 18 else tr("عصر بخیر", "Good evening"))
    return f"{word}, {user_name(db)}!" if is_gregorian() else f"{word}، {user_name(db)}!"


def last_backup_text(win) -> str:
    try:
        files = sorted((win.data_dir / "backups").glob("*"), key=lambda f: f.stat().st_mtime, reverse=True)
        if not files:
            return tr("هنوز پشتیبانی گرفته نشده", "No backup yet")
        mins = int((now_utc().timestamp() - files[0].stat().st_mtime) // 60)
        ago = f"{mins} min ago" if mins < 90 else (f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} d ago")
        return tr(f"آخرین پشتیبان: {mins} دقیقه پیش" if mins < 90 else f"آخرین پشتیبان: {ago}", f"Last backup: {ago}")
    except OSError:
        return ""


# ----------------------------------------------------------------------------- sidebar
class Sidebar(Card):
    DW, DH, RADIUS = 245.0, 870.0, 26.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedWidth(245); self.active, self.badge = "dashboard", 0
        self._logo: Optional[QPixmap] = None

    def set_active(self, page_key: str) -> None:
        self.active = group_of(page_key); self.update()

    def logo(self) -> Optional[QPixmap]:
        if self._logo is None:
            p = branding.find_asset("barzanics_logo.png", [self.win.data_dir / "assets"])
            self._logo = QPixmap(str(p)) if p else QPixmap()
        return self._logo

    def on_click(self, key: str) -> None:
        if key.startswith("nav:"):
            g = key[4:]
            self.win.goto(landing(g))

    def draw(self, p) -> None:
        lg = self.logo()
        if lg is not None and not lg.isNull():
            r = self.R(40, 14, 165, 175); p.drawPixmap(r.toRect(), lg)
        else:
            self.T(p, 20, 70, 205, 40, "BARZANICS", TXT, 20, W_BOLD, "c")
        self.T(p, 10, 202, 225, 40, "FreeLog", TXT, 29, W_BOLD, "c"); self.T(p, 10, 240, 225, 22, "Track. Plan. Achieve.", MUT, 14, W_MED, "c")
        for i, (g, ic, fa, en, _land) in enumerate(PRIMARY):
            y = 296 + 46 * i
            if g == self.active:
                r = self.R(13, y, 220, 46); gr = QLinearGradient(r.topLeft(), r.topRight()); gr.setColorAt(0, qc("#0A8FFF")); gr.setColorAt(1, qc("#1B5BEF"))
                glow = QPainterPath(); glow.addRoundedRect(r.adjusted(-3, -3, 3, 3), 20, 20); p.fillPath(glow, qc("#1E8CFF", 60))
                p.setPen(QPen(qc("#7DBBFF", 140), 1.2)); p.setBrush(QBrush(gr)); p.drawRoundedRect(r, 18, 18)
            self.icon(p, ic, 32, y + 10, 26, "#FFFFFF" if g == self.active else "#8DB4FF", width=1.9)
            self.T(p, 76, y, 140, 46, tr(fa, en), TXT if g == self.active else TXT2, 16.5, W_BOLD if g == self.active else W_MED)
            if g == "tasks" and self.badge:
                p.setPen(Qt.NoPen); p.setBrush(qc("#1E6BFF")); p.drawEllipse(self.R(190, y + 9, 28, 28)); self.T(p, 190, y + 9, 28, 28, str(self.badge), TXT, 13.5, W_BOLD, "c")
            self.hit(13, y, 220, 46, f"nav:{g}")
        pr = self.R(12, 754, 221, 104); glass_panel(p, pr, 20 * self.k, "green")
        p.setPen(Qt.NoPen); p.setBrush(qc("#0A8F5B", 230)); sh = self.R(22, 770, 40, 44); p.drawRoundedRect(sh, 12, 12); self.icon(p, "shield", 28, 778, 28, "#FFFFFF", width=2.0)
        self.T(p, 72, 766, 150, 24, tr("داده‌های شما", "Your data"), TXT, 15.5, W_BOLD); self.T(p, 72, 788, 156, 22, tr("فقط روی این دستگاه است", "stays on this device"), TXT2, 13, W_MED)
        pill(p, self.R(24, 822, 197, 26), "#13BD86", "#0A8F5B"); self.T(p, 24, 822, 197, 26, tr("100% خصوصی", "100% Private"), "#FFFFFF", 14, W_BOLD, "c")


# ----------------------------------------------------------------------------- header
class Header(Card):
    DW, DH = 1402.0, 100.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedHeight(100); self.page, self.bell = "dashboard", 0
        self._avatar = None

    def panel(self, p) -> None:
        pass

    def set_page(self, key: str) -> None:
        self.page = key; self.update()

    def reload_avatar(self) -> None:
        self._avatar = None; self.update()

    def _avatar_pixmap(self):
        if self._avatar is None:
            from ..services import profile
            path = profile.get(self.win.db, self.win.data_dir)["avatar"]
            self._avatar = QPixmap(path) if path else QPixmap()
        return self._avatar

    def on_click(self, key: str) -> None:
        w = self.win
        {"avatar": lambda: __import__("worktracker.ui.profile_ui", fromlist=["x"]).ProfileDialog(w).exec_(), "search": w.open_palette, "bell": lambda: w.goto("catchup"), "settings": lambda: w.goto("settings"), "min": w.showMinimized,
         "max": lambda: w.showNormal() if w.isMaximized() else w.showMaximized(), "close": w.close, "moon": self.toggle_theme}[key]()

    def toggle_theme(self) -> None:
        cur = self.win.db.get_setting("theme", "freelog")
        self.win.apply_theme("paper" if cur == "freelog" else "freelog")

    def resizeEvent(self, e) -> None:  # noqa: N802
        self.win.hd_timer.setGeometry(self.R(540, 30, 170, 46).toRect()); super().resizeEvent(e)           # the running-timer chip sits left of the search box

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and not any(r.contains(e.pos()) for r, _k in self._hit):
            h = self.win.windowHandle()
            if h is not None and hasattr(h, "startSystemMove"):
                h.startSystemMove(); return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if not any(r.contains(e.pos()) for r, _k in self._hit):
            self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()
        super().mouseDoubleClickEvent(e)

    def draw(self, p) -> None:
        db = self.win.db
        r = self.R(14, 12, 78, 78); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc("#3F9BFF")); g.setColorAt(1, qc("#0A3FD0"))
        glow = QPainterPath(); glow.addEllipse(r.adjusted(-5, -5, 5, 5)); p.fillPath(glow, qc("#1E8CFF", 70)); p.setPen(QPen(qc("#9CCBFF", 200), 2)); p.setBrush(QBrush(g)); p.drawEllipse(r)
        pm = self._avatar_pixmap()
        if pm is not None and not pm.isNull():                                  # the user's own photo, clipped to the glowing circle
            clip = QPainterPath(); clip.addEllipse(r.adjusted(2, 2, -2, -2)); p.save(); p.setClipPath(clip); p.drawPixmap(r.adjusted(2, 2, -2, -2).toRect(), pm); p.restore()
        else:
            avatar(p, r.center(), 30 * self.k, user_name(db), "#1E6BFF")
        self.hit(14, 12, 78, 78, "avatar")
        if self.page == "dashboard":
            self.T(p, 112, 12, 640, 48, greeting(db) + " ☀", TXT, 29, W_BOLD); self.T(p, 112, 58, 640, 28, tr("امروز را عالی بسازید", "Make today count. You've got this!"), MUT, 16.5, W_MED)
        else:
            self.T(p, 112, 14, 640, 48, S[self.page], TXT, 29, W_BOLD); self.T(p, 112, 58, 640, 28, "FreeLog", MUT, 16.5, W_MED)
        sr = self.R(728, 26, 372, 50); p.setPen(QPen(qc("#2457D8", 170), 1.3)); p.setBrush(qc("#071B66", 170)); p.drawRoundedRect(sr, 25, 25); self.hit(728, 26, 372, 50, "search")
        self.icon(p, "search", 748, 38, 26, TXT2, width=2.0); self.T(p, 786, 26, 220, 50, tr("جستجو در همه‌چیز...", "Search anything..."), TXT2, 16, W_MED)
        p.setPen(Qt.NoPen); p.setBrush(qc("#FFFFFF", 22)); p.drawRoundedRect(self.R(1008, 36, 80, 30), 11, 11); self.T(p, 1008, 36, 80, 30, "Ctrl+K", TXT2, 14, W_SEMI, "c")
        for x, ic, key in ((1138, "bell", "bell"), (1190, "moon", "moon"), (1242, "gear", "settings")):
            c = self.R(x, 30, 46, 46); p.setPen(QPen(qc("#2F6BFF", 120), 1.2)); p.setBrush(qc("#0B2A8E", 140)); p.drawEllipse(c); self.icon(p, ic, x + 11, 41, 24, TXT, width=1.9); self.hit(x, 30, 46, 46, key)
        if self.bell:
            p.setPen(Qt.NoPen); p.setBrush(qc("#FF3D5E")); p.drawEllipse(self.R(1170, 24, 20, 20)); self.T(p, 1170, 24, 20, 20, str(min(self.bell, 99)), TXT, 12, W_BOLD, "c")
        if not self.win.db.get_setting("native_titlebar", False):
            for x, ic, key in ((1306, "min", "min"), (1340, "max", "max"), (1374, "close", "close")):
                self.icon(p, ic, x, 8, 18, TXT2, width=1.8); self.hit(x - 6, 2, 30, 30, key)


# ----------------------------------------------------------------------------- sub-navigation (the pages inside a section)
class SubNav(Card):
    DW, DH = 1402.0, 42.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedHeight(42); self.group, self.page = "dashboard", "dashboard"; self.setVisible(False)

    def panel(self, p) -> None:
        pass

    def set_group(self, page_key: str) -> None:
        self.page, self.group = page_key, group_of(page_key)
        self.setVisible(len(GROUPS[self.group]) > 1 and page_key != "dashboard"); self.update()

    def on_click(self, key: str) -> None:
        self.win.goto(key[5:])

    def draw(self, p) -> None:
        x = 4.0
        for k in GROUPS[self.group]:
            label = S[k]; w = self.tw(label, 15, W_SEMI) + 34
            r = self.R(x, 4, w, 34)
            if k == self.page:
                pill(p, r, BLUE, DEEP)
            else:
                p.setPen(QPen(qc("#2F6BFF", 90), 1)); p.setBrush(qc("#0B2A8E", 90)); p.drawRoundedRect(r, 17, 17)
            self.T(p, x, 4, w, 34, label, TXT if k == self.page else TXT2, 15, W_SEMI if k == self.page else W_MED, "c"); self.hit(x, 4, w, 34, f"page:{k}"); x += w + 8


# ----------------------------------------------------------------------------- status strip
class StatusStrip(Card):
    DW, DH, RADIUS = 1672.0, 58.0, 0.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedHeight(58)

    def panel(self, p) -> None:
        r = QRectF(self.rect()); g = QLinearGradient(r.topLeft(), r.bottomLeft()); g.setColorAt(0, qc("#0A3FA8", 150)); g.setColorAt(1, qc("#021458", 230)); p.fillRect(r, QBrush(g))
        p.setPen(QPen(qc("#2F6BFF", 110), 1)); p.drawLine(r.topLeft(), r.topRight())

    def on_click(self, key: str) -> None:
        {"support": lambda: self.win.goto("about"), "auto": lambda: self.win.goto("settings"), "shots": lambda: self.win.goto("screenshots"), "gtasks": lambda: self.win.goto("lists")}.get(key, lambda: None)()

    def draw(self, p) -> None:
        w = self.win
        p.setPen(Qt.NoPen); p.setBrush(qc("#13E06A")); p.drawEllipse(self.R(24, 22, 15, 15))
        self.T(p, 50, 10, 420, 38, tr("محلی", "Local") + " • " + last_backup_text(w), TXT2, 14.5, W_MED)
        auto_on = bool(getattr(getattr(w, "auto", None), "cfg", None) and w.auto.cfg.enabled)
        shots_on = bool(w.db.get_setting("shots_enabled", True))
        g_on = bool(getattr(w, "_gtasks_service", None))
        items = [("wave", tr("ردیابی خودکار", "Auto-tracking"), tr("فعال", "Active") if auto_on else tr("خاموش", "Off"), auto_on, "auto"),
                 ("camera", tr("اسکرین‌شات", "Screenshots"), tr("روشن", "On") if shots_on else tr("خاموش", "Off"), shots_on, "shots"),
                 ("G", "Google Tasks", tr("متصل", "Connected") if g_on else tr("وصل نیست", "Not connected"), g_on, "gtasks")]
        x = 520.0
        for ic, label, state, on, key in items:
            if ic == "G":
                self.T(p, x, 10, 24, 38, "G", "#4C8DF6", 20, W_BOLD, "c")
            else:
                self.icon(p, ic, x, 17, 24, SKY, width=1.9)
            tw = self.tw(f"{label}: ", 14.5, W_MED)
            self.T(p, x + 32, 10, 220, 38, f"{label}: ", TXT2, 14.5, W_MED); self.T(p, x + 32 + tw, 10, 150, 38, state, GREEN if on else MUT, 14.5, W_BOLD)
            self.hit(x, 8, 250, 42, key); x += 270
            p.setPen(QPen(qc("#FFFFFF", 40), 1)); p.drawLine(self.R(x - 22, 16, 0, 0).topLeft(), self.R(x - 22, 42, 0, 0).topLeft())
        r = self.R(1488, 7, 166, 44); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc("#2A74F0")); g.setColorAt(1, qc("#0A3BD6")); p.setPen(QPen(qc("#6FA8FF", 190), 1.4)); p.setBrush(QBrush(g)); p.drawRoundedRect(r, 22, 22)
        self.icon(p, "crown", 1502, 17, 26, GOLD, fill=True, width=1.0); self.T(p, 1534, 7, 116, 44, tr("حمایت از FreeLog", "Support FreeLog"), TXT, 14.5, W_BOLD); self.hit(1488, 7, 166, 44, "support")


# ----------------------------------------------------------------------------- the dashboard page
RECTS = {"s1": (0, 0, 302, 123), "s2": (318, 0, 300, 123), "s3": (634, 0, 379, 123), "s4": (1028, 0, 354, 123), "act": (0, 143, 775, 294), "pomo": (792, 143, 275, 294), "cal": (1082, 143, 300, 449),
         "tasks": (0, 452, 407, 285), "kan": (420, 452, 448, 285), "proj": (882, 452, 500, 285)}


class DashboardPage(QWidget):
    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.setMinimumSize(1120, 720)
        go = win.goto
        self.s1, self.s2 = StatCard(win, "tracked", 302, "blue", lambda: go("reports")), StatCard(win, "billable", 300, "dark", lambda: go("billing"))
        self.s3, self.s4 = StatCard(win, "tasks", 379, "purple", lambda: go("tasks")), StatCard(win, "focus", 354, "green", lambda: go("analytics"))
        self.act, self.pomo = ActivityCard(win, self._span), PomodoroCard(win)
        self.cal, self.tasks, self.kan, self.proj = CalendarCard(win), TasksCard(win), KanbanCard(win), ProjectCard(win)
        self.custom = None
        for name, w in (("s1", self.s1), ("s2", self.s2), ("s3", self.s3), ("s4", self.s4), ("act", self.act), ("pomo", self.pomo), ("proj", self.proj), ("tasks", self.tasks), ("kan", self.kan), ("cal", self.cal)):
            w.setParent(self); self.__dict__["_w_" + name] = w
        self.cal.raise_()

    def resizeEvent(self, e) -> None:  # noqa: N802
        sx, sy = self.width() / 1382.0, self.height() / 737.0
        for name, (x, y, w, h) in RECTS.items():
            getattr(self, {"s1": "s1", "s2": "s2", "s3": "s3", "s4": "s4", "act": "act", "pomo": "pomo", "cal": "cal", "tasks": "tasks", "kan": "kan", "proj": "proj"}[name]).setGeometry(int(x * sx), int(y * sy), int(w * sx), int(h * sy))
        super().resizeEvent(e)

    def _span(self, span: str) -> None:
        if span == "custom":
            t, ok = QInputDialog.getText(self.win, tr("بازه‌ی سفارشی", "Custom range"), "YYYY-MM-DD..YYYY-MM-DD")
            try:
                a, b = (dt.date.fromisoformat(x.strip()) for x in t.split(".."))
                self.custom = (a, b) if ok and a <= b else None
            except ValueError:
                self.custom = None
            if self.custom is None:
                self.act.span = "today"
        self.refresh()

    def refresh(self) -> None:
        db, now = self.win.db, now_utc()
        try:
            st = dd.stats(db, now)
            for c in (self.s1, self.s2, self.s3, self.s4):
                c.set_data(st)
            c = self.custom if self.act.span == "custom" else (None, None)
            self.act.set_data(dd.activity(db, self.act.span, now, c[0], c[1]))
            today = to_tehran(now).date()
            if is_gregorian():
                y, m = today.year, today.month + self.cal.shift
            else:
                from ..core.persian import date_to_jalali
                jy, jm, _jd = date_to_jalali(today); y, m = jy, jm + self.cal.shift
            y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
            lo = now - dt.timedelta(days=40); hi = now + dt.timedelta(days=75)
            days = {to_tehran(o["start"]).date() for o in ce.occurrences(db, lo, hi)}
            grid = dd.month_grid(y, m, today, days)
            title = (today.strftime("%B %d, %Y").replace(" 0", " ") if is_gregorian() else format_jalali(today)) if self.cal.shift == 0 else grid["title"]
            ev = [{"title": u["title"], "when": dd.when_label(u["start"], now), "kind": u["kind"], "link": u["link"]} for u in dd.upcoming(db, now, 3)]
            self.cal.set_data(grid, ev, title)
            counts = dd.task_counts(db, now)
            self.tasks.set_data(dd.task_rows(db, self.tasks.flt, now, 4), counts)
            self.kan.set_data(dd.kanban(db, now)); self.proj.set_data(dd.project_card(db, now))
            self.win.sidebar.badge = counts["all"]; self.win.sidebar.update()
            self.win.header.bell = len(dd.task_rows(db, "overdue", now, 99)); self.win.header.update(); self.win.status.update()
        except Exception:  # noqa: BLE001 - never let the dashboard break the window
            log.exception("dashboard refresh failed")


# ----------------------------------------------------------------------------- About page
def build_about(win) -> None:
    page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(40, 30, 40, 30); lay.setSpacing(12); lay.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
    card = win.card(); v = QVBoxLayout(card); v.setContentsMargins(40, 30, 40, 30); v.setSpacing(10)
    lg = QLabel(); lg.setAlignment(Qt.AlignCenter)
    p = branding.find_asset("barzanics_logo.png", [win.data_dir / "assets"])
    if p:
        lg.setPixmap(QPixmap(str(p)).scaledToHeight(170, Qt.SmoothTransformation))
    v.addWidget(lg)
    for text, size, bold, muted in (("FreeLog", 28, True, False), (branding.TAGLINE if is_gregorian() else branding.TAGLINE_FA, 12, False, True), (f"v{__import__('worktracker').__version__}", 11, False, True),
                                    (tr(f"ساخته‌ی {branding.AUTHOR_FA}  ·  {branding.ORGANIZATION}", f"Created by {branding.AUTHOR}  ·  {branding.ORGANIZATION}"), 14, True, False),
                                    (tr("داده‌های شما فقط روی همین رایانه می‌ماند. هیچ حساب، ابر یا ردیابی‌ای در کار نیست.", "Your data stays on this computer. No account, no cloud, no tracking."), 12, False, True),
                                    (tr("اگر FreeLog کمکت کرد: به مخزن ستاره بده، به یک فریلنسر دیگر معرفی کن، باگ‌ها را گزارش بده و از کار حمایت کن. استفاده کن و لذت ببر!",
                                        "If FreeLog helps you: star the repository, tell another freelancer, report bugs and support the work. Use it and enjoy!"), 12, False, False),
                                    ("MIT License © 2026 Amirhossein Barzegar (barzanics)", 10, False, True)):
        lb = win.label(text, size, bold, muted=muted); lb.setAlignment(Qt.AlignCenter); lb.setWordWrap(True); v.addWidget(lb)
    card.setMaximumWidth(720); lay.addWidget(card)
    win.pages.addWidget(page)


# ----------------------------------------------------------------------------- window plumbing
class EdgeResizer(QObject):
    """Resize a frameless window from its edges (and corners) using the platform's own resize - snapping and cursors behave natively."""
    M = 6

    def __init__(self, win) -> None:
        super().__init__(win)
        self.win = win
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def eventFilter(self, _obj, e) -> bool:  # noqa: N802
        try:
            w = self.win
            if e.type() not in (QEvent.MouseMove, QEvent.MouseButtonPress) or w.isMaximized() or w.isFullScreen() or not hasattr(e, "globalPos"):
                return False
            g, fr = e.globalPos(), w.frameGeometry()
            if not fr.contains(g):
                return False
            edges = Qt.Edges()
            if g.x() - fr.left() < self.M: edges |= Qt.LeftEdge
            if fr.right() - g.x() < self.M: edges |= Qt.RightEdge
            if g.y() - fr.top() < self.M: edges |= Qt.TopEdge
            if fr.bottom() - g.y() < self.M: edges |= Qt.BottomEdge
            if not edges:
                return False
            if e.type() == QEvent.MouseButtonPress and e.button() == Qt.LeftButton and w.windowHandle() is not None:
                w.windowHandle().startSystemResize(edges); return True
            horiz, vert = bool(edges & (Qt.LeftEdge | Qt.RightEdge)), bool(edges & (Qt.TopEdge | Qt.BottomEdge))
            diag_main = (edges & Qt.LeftEdge and edges & Qt.TopEdge) or (edges & Qt.RightEdge and edges & Qt.BottomEdge)
            w.setCursor(Qt.SizeFDiagCursor if (horiz and vert and diag_main) else Qt.SizeBDiagCursor if (horiz and vert) else Qt.SizeHorCursor if horiz else Qt.SizeVerCursor)
        except Exception:  # noqa: BLE001
            return False
        return False


def install_shell(win) -> None:
    """Build the FreeLog shell into ``win.root`` (replaces the old sidebar + header; the page stack and every page keep working)."""
    outer = QVBoxLayout(win.root); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
    body = QHBoxLayout(); body.setContentsMargins(10, 10, 14, 8); body.setSpacing(14)
    win.sidebar = win.side = Sidebar(win)
    win.nav_buttons = []
    main = QVBoxLayout(); main.setSpacing(8)
    win.header = Header(win); main.addWidget(win.header)
    win.subnav = SubNav(win); main.addWidget(win.subnav)
    win.pages = QStackedWidget(); main.addWidget(win.pages, 1)
    body.addWidget(win.sidebar); body.addLayout(main, 1)                       # sidebar first => right side in Persian (RTL), left in English
    outer.addLayout(body, 1)
    win.status = StatusStrip(win); outer.addWidget(win.status)
    # widgets other parts of the app still talk to (kept alive, hidden unless useful)
    from .glass import GlassButton
    win.hd_title = QLabel(win.header); win.hd_title.hide()
    win.tip_btn = QPushButton(win.header); win.tip_btn.hide()
    win.hd_timer = QPushButton(win.header); win.hd_timer.setCursor(Qt.PointingHandCursor); win.hd_timer.clicked.connect(win.toggle_timer); win.hd_timer.hide()
    win.hd_timer.setStyleSheet("QPushButton{background:rgba(30,100,255,90);border:1px solid #3C7DFF;border-radius:23px;color:#FFFFFF;font-weight:600;padding:0 16px;}QPushButton:hover{background:rgba(30,100,255,140);}")
    win.snd_btn = GlassButton("", win.theme, icon="sound"); win.snd_btn.setParent(win.header); win.snd_btn.clicked.connect(win.toggle_sound); win.snd_btn.hide()
    win.new_btn = GlassButton(S["new_task"], win.theme, primary=True, icon="plus"); win.new_btn.setParent(win.header); win.new_btn.clicked.connect(win.new_task); win.new_btn.hide()
    if not win.db.get_setting("native_titlebar", False):
        win.setWindowFlags(win.windowFlags() | Qt.FramelessWindowHint)
        win._edges = EdgeResizer(win)


def replace_dashboard(win) -> None:
    """Swap page 0 for the FreeLog dashboard. The classic dashboard widgets stay alive (hidden) because other code still updates them."""
    old = win.pages.widget(0)
    win.pages.removeWidget(old); old.setParent(None); win._classic_dash = old
    win.dash_page = DashboardPage(win)
    win.pages.insertWidget(0, win.dash_page)
