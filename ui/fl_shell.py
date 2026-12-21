"""The FreeLog window shell from the design: sidebar (logo, 9 sections, privacy card), header (avatar, greeting, search, bell, theme, settings, window controls), the dashboard page that
places the seven cards, the status strip, the section sub-navigation, the About page and the frameless-window edge resizer.

Every page the app has is still reachable: each of the nine sidebar sections owns a *group* of pages (shown as chips under the header) and Ctrl+K opens the command palette."""
from __future__ import annotations

import datetime as dt
import getpass
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QLinearGradient, QPainterPath, QPen, QPixmap
from PyQt5.QtCore import QEvent, QObject
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ..core.persian import format_jalali, is_gregorian, now_utc, to_tehran, tr
from ..services import calendar_events as ce, dash_data as dd
from . import branding
from .fl_cards import ActivityCard, CalendarCard, KanbanCard, PomodoroCard, ProjectCard, StatCard, TasksCard, pill
from .fl_core import BLUE, CYAN, DEEP, GOLD, GREEN, MUT, RED, SKY, TXT, TXT2, W_BOLD, W_MED, W_SEMI, Card, avatar, draw_icon, font, glass_panel, qc
from .strings import S

log = logging.getLogger("worktracker.fl_shell")
PRIMARY = [("dashboard", "home", "داشبورد", "Dashboard", "dashboard"), ("tasks", "tasks", "تسک‌ها", "Tasks", "triage"), ("projects", "folder", "پروژه‌ها", "Projects", "radar"),
           ("calendar", "calendar", "تقویم", "Calendar", "calendar"), ("time_reports", "pie", "گزارش‌های زمان", "Time Reports", "reports"), ("clients", "users", "کلاینت‌ها", "Clients", "billing"),
           ("insights", "chart", "بینش‌ها", "Insights", "insights"), ("settings", "gear", "تنظیمات", "Settings", "settings"), ("about", "info", "درباره", "About", "about")]
GROUPS = {"dashboard": ["dashboard", "notifications"], "tasks": ["triage", "tasks", "today", "lists", "board", "catchup", "matrix", "planner"], "projects": ["radar", "projects", "pm", "sprints"], "calendar": ["calendar"],
          "time_reports": ["reports", "entries", "screenshots", "client_reports"], "clients": ["billing", "team"], "insights": ["insights", "analytics", "news", "habits", "goals", "routines"], "settings": ["settings", "vault", "tools"], "about": ["about"]}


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
class PopupPolisher(QObject):
    """Drop-down lists of combo boxes are separate top-level windows: make them translucent and frameless so the rounded glass style shows instead of a black square."""

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        try:
            if ev.type() == QEvent.Polish and obj.inherits("QComboBoxPrivateContainer"):
                obj.setWindowFlags(obj.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint); obj.setAttribute(Qt.WA_TranslucentBackground, True)
        except Exception:  # noqa: BLE001 - cosmetic only
            pass
        return False


class _Pixel(Card):
    """Shell parts are laid out in real pixels (never stretched), so circles stay circles at every window size."""
    @property
    def kx(self) -> float:
        return 1.0

    @property
    def ky(self) -> float:
        return 1.0


class Sidebar(_Pixel):
    DW, DH, RADIUS = 245.0, 870.0, 26.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedWidth(245); self.setMinimumHeight(430); self.active, self.badge = "dashboard", 0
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
            self.win.goto(landing(key[4:]))

    def metrics(self) -> Dict[str, Any]:
        """Everything adapts to the height: logo size, where the menu starts, row pitch, and whether the tagline / privacy card fit."""
        H = self.height()
        logo_h = 175 if H >= 820 else 120 if H >= 690 else 0
        name_y = 14 + logo_h + (6 if logo_h else 0)
        tag = H >= 820
        start = name_y + (60 if tag else 46 if logo_h else 40) + (6 if tag else 0)
        pitch = 46 if H >= 820 else 42 if H >= 690 else 38
        return {"logo_h": logo_h, "name_y": name_y, "tag": tag, "start": start, "pitch": pitch, "privacy": H >= start + 9 * pitch + 124}

    def draw(self, p) -> None:
        m, H = self.metrics(), self.height()
        lg = self.logo()
        if m["logo_h"] and lg is not None and not lg.isNull():
            w = m["logo_h"] * 0.947; r = self.R((245 - w) / 2, 14, w, m["logo_h"]); p.drawPixmap(r.toRect(), lg)
        self.T(p, 10, m["name_y"], 225, 38, "FreeLog", TXT, 27 if m["logo_h"] else 22, W_BOLD, "c")
        if m["tag"]:
            self.T(p, 10, m["name_y"] + 36, 225, 22, "Track. Plan. Achieve.", MUT, 14, W_MED, "c")
        for i, (g, ic, fa, en, _land) in enumerate(PRIMARY):
            y, ph = m["start"] + m["pitch"] * i, m["pitch"]
            if g == self.active:
                r = self.R(13, y, 220, ph - 2); gr = QLinearGradient(r.topLeft(), r.topRight()); gr.setColorAt(0, qc("#0A8FFF")); gr.setColorAt(1, qc("#1B5BEF"))
                glow = QPainterPath(); glow.addRoundedRect(r.adjusted(-3, -3, 3, 3), 20, 20); p.fillPath(glow, qc("#1E8CFF", 60))
                p.setPen(QPen(qc("#7DBBFF", 140), 1.2)); p.setBrush(QBrush(gr)); p.drawRoundedRect(r, 16, 16)
            self.icon(p, ic, 30, y + (ph - 26) / 2 - 1, 26, "#FFFFFF" if g == self.active else "#8DB4FF", width=1.9)
            self.T(p, 70, y, 120, ph - 2, tr(fa, en), TXT if g == self.active else TXT2, 16, W_BOLD if g == self.active else W_MED)
            if g == "tasks" and self.badge:
                p.setPen(Qt.NoPen); p.setBrush(qc("#1E6BFF")); p.drawEllipse(self.R(188, y + (ph - 28) / 2, 28, 28)); self.T(p, 188, y + (ph - 28) / 2, 28, 28, str(min(self.badge, 99)), TXT, 13, W_BOLD, "c")
            self.hit(13, y, 220, ph - 2, f"nav:{g}")
        if m["privacy"]:
            top = H - 116; pr = self.R(12, top, 221, 104); glass_panel(p, pr, 20, "green")
            p.setPen(Qt.NoPen); p.setBrush(qc("#0A8F5B", 230)); p.drawRoundedRect(self.R(22, top + 16, 42, 42), 13, 13); self.icon(p, "shield", 29, top + 23, 28, "#FFFFFF", width=2.0)
            self.T(p, 74, top + 12, 150, 24, tr("داده‌های شما", "Your data"), TXT, 15, W_BOLD); self.T(p, 74, top + 34, 152, 22, tr("فقط روی این دستگاه", "stays on this device"), TXT2, 12.5, W_MED)
            pill(p, self.R(24, top + 68, 197, 26), "#13BD86", "#0A8F5B"); self.T(p, 24, top + 68, 197, 26, tr("100% خصوصی", "100% Private"), "#FFFFFF", 13.5, W_BOLD, "c")


# ----------------------------------------------------------------------------- header
class Header(_Pixel):
    DW, DH = 1402.0, 100.0

    def __init__(self, win) -> None:
        super().__init__(win)
        self.setFixedHeight(100); self.page, self.bell = "dashboard", 0
        self._avatar = None
        self.setMinimumWidth(420)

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
        if key == "tip":
            w.tip_offset = getattr(w, "tip_offset", 0) + 1; self._tip_text(True); self.update(); return
        {"avatar": lambda: __import__("worktracker.ui.profile_ui", fromlist=["x"]).ProfileDialog(w).exec_(), "search": w.open_palette, "bell": lambda: w.goto("notifications"), "settings": lambda: w.goto("settings"),
         "min": w.showMinimized, "max": lambda: w.showNormal() if w.isMaximized() else w.showMaximized(), "close": w.close, "moon": self.toggle_theme}[key]()

    def toggle_theme(self) -> None:
        cur = self.win.db.get_setting("theme", "freelog")
        self.win.apply_theme("paper" if cur == "freelog" else "freelog")

    def _tip_text(self, refresh: bool = False) -> str:
        """The day's tip / motivation, shown as one elegant line under the greeting (click it for the next one)."""
        if not self.win.db.get_setting("tips_enabled", True):
            return tr("امروز را عالی بسازید", "Make today count. You've got this!")
        try:
            from .pages_ops import refresh_tip
            if refresh or not getattr(self, "_tip", ""):
                refresh_tip(self.win)
                t = self.win.tip_btn.text()
                self._tip = t if isinstance(t, str) and t.strip() else ""
        except Exception:  # noqa: BLE001
            self._tip = ""
        return self._tip or tr("امروز را عالی بسازید", "Make today count. You've got this!")

    def resizeEvent(self, e) -> None:  # noqa: N802
        self.win.hd_timer.setGeometry(self.R(max(140, self.width() - 620), 30, 150, 46).toRect()); super().resizeEvent(e)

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
        db, W = self.win.db, self.width()
        frameless = not db.get_setting("native_titlebar", False)
        right = 124 if frameless else 14
        gear_x = W - right - 46; moon_x = gear_x - 54; bell_x = moon_x - 54
        r = self.R(14, 12, 76, 76); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc("#3F9BFF")); g.setColorAt(1, qc("#0A3FD0"))
        glow = QPainterPath(); glow.addEllipse(r.adjusted(-5, -5, 5, 5)); p.fillPath(glow, qc("#1E8CFF", 70)); p.setPen(QPen(qc("#9CCBFF", 200), 2)); p.setBrush(QBrush(g)); p.drawEllipse(r)
        pm = self._avatar_pixmap()
        if pm is not None and not pm.isNull():                                  # the user's own photo, centre-cropped to a true circle
            inner = r.adjusted(3, 3, -3, -3); clip = QPainterPath(); clip.addEllipse(inner); p.save(); p.setClipPath(clip)
            side = min(pm.width(), pm.height()); p.drawPixmap(inner.toRect(), pm, QRectF((pm.width() - side) / 2, (pm.height() - side) / 2, side, side).toRect()); p.restore()
        else:
            avatar(p, r.center(), 30, user_name(db), "#1E6BFF")
        self.hit(14, 12, 76, 76, "avatar")
        search_w = min(372, bell_x - 18 - 108 - 300)
        show_search = search_w >= 170
        sx = bell_x - 18 - (search_w if show_search else 46)
        text_w = max(60, sx - 18 - 108)
        if self.page == "dashboard":
            gs = 27 if text_w > 430 else 23 if text_w > 300 else 19
            self.T(p, 108, 10, text_w, 46, greeting(db) + " ☀", TXT, gs, W_BOLD)
            tip = self._tip_text()
            if is_rtl_text(tip) and not self.rtl:                              # a Persian tip in an English interface: star at the right, text right-aligned beside it
                self.icon(p, "star", 108 + text_w - 16, 62, 16, GOLD, fill=True, width=0.8); self.T(p, 108, 56, max(40, text_w - 24), 28, tip, MUT, 15, W_MED, "r")
            else:
                self.icon(p, "star", 108, 62, 16, GOLD, fill=True, width=0.8); self.T(p, 130, 56, max(40, text_w - 22), 28, tip, MUT, 15, W_MED)
            self.hit(108, 56, text_w, 28, "tip")
        else:
            self.T(p, 108, 14, text_w, 46, S[self.page], TXT, 27, W_BOLD); self.T(p, 108, 58, text_w, 28, "FreeLog", MUT, 15, W_MED)
        if show_search:
            sr = self.R(sx, 26, search_w, 50); p.setPen(QPen(qc("#2457D8", 170), 1.3)); p.setBrush(qc("#071B66", 170)); p.drawRoundedRect(sr, 25, 25)
            self.icon(p, "search", sx + 18, 38, 26, TXT2, width=2.0); self.T(p, sx + 56, 26, max(30, search_w - 56 - 92), 50, tr("جستجو در همه‌چیز...", "Search anything..."), TXT2, 15, W_MED)
            p.setPen(Qt.NoPen); p.setBrush(qc("#FFFFFF", 22)); p.drawRoundedRect(self.R(sx + search_w - 88, 36, 76, 30), 11, 11); self.T(p, sx + search_w - 88, 36, 76, 30, "Ctrl+K", TXT2, 13, W_SEMI, "c")
        else:
            c = self.R(sx, 30, 46, 46); p.setPen(QPen(qc("#2F6BFF", 120), 1.2)); p.setBrush(qc("#0B2A8E", 140)); p.drawEllipse(c); self.icon(p, "search", sx + 11, 41, 24, TXT, width=1.9)
        self.hit(sx, 26, search_w if show_search else 46, 50, "search")
        for x, ic, key in ((bell_x, "bell", "bell"), (moon_x, "moon", "moon"), (gear_x, "gear", "settings")):
            c = self.R(x, 30, 46, 46); p.setPen(QPen(qc("#2F6BFF", 120), 1.2)); p.setBrush(qc("#0B2A8E", 140)); p.drawEllipse(c); self.icon(p, ic, x + 11, 41, 24, TXT, width=1.9); self.hit(x, 30, 46, 46, key)
        if self.bell:
            p.setPen(Qt.NoPen); p.setBrush(qc("#FF3D5E")); p.drawEllipse(self.R(bell_x + 28, 24, 20, 20)); self.T(p, bell_x + 28, 24, 20, 20, str(min(self.bell, 99)), TXT, 12, W_BOLD, "c")
        if frameless:
            for k, (ic, key) in enumerate((("min", "min"), ("max", "max"), ("close", "close"))):
                x = W - 110 + k * 34
                self.icon(p, ic, x + 6, 10, 18, TXT2, width=1.8); self.hit(x, 4, 32, 30, key)


# ----------------------------------------------------------------------------- sub-navigation (the pages inside a section)
class SubNav(_Pixel):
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
class StatusStrip(_Pixel):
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
        w, W = self.win, self.width()
        p.setPen(Qt.NoPen); p.setBrush(qc("#13E06A")); p.drawEllipse(self.R(20, 22, 14, 14))
        pill_w = 166 if W >= 1000 else (44 if W >= 700 else 0)
        auto_on = bool(w.db.get_setting("auto_config", {}).get("enabled", True)); shots_on = bool(w.db.get_setting("shots_enabled", True)); g_on = bool(getattr(w, "_gtasks_service", None))
        items = [("wave", tr("ردیابی خودکار", "Auto-tracking"), tr("ردیابی", "Auto"), tr("فعال", "Active") if auto_on else tr("خاموش", "Off"), auto_on, "auto"),
                 ("camera", tr("اسکرین‌شات", "Screenshots"), tr("تصویر", "Shots"), tr("روشن", "On") if shots_on else tr("خاموش", "Off"), shots_on, "shots"),
                 ("G", "Google Tasks", "Tasks", tr("متصل", "Connected") if g_on else tr("وصل نیست", "Not connected"), g_on, "gtasks")]
        left_text = tr("محلی", "Local") + " • " + last_backup_text(w)
        left_w = min(self.tw(left_text, 14, W_MED) + 10, 330) if W >= 900 else 0
        if left_w:
            self.T(p, 44, 10, left_w, 38, left_text, TXT2, 14, W_MED)
        avail = W - 44 - left_w - ((pill_w + 28) if pill_w else 12) - 12

        def need(mode: str):
            return [40.0 if mode == "icons" else 38 + self.tw(f"{(it[1] if mode == 'full' else it[2])}: ", 14, W_MED) + self.tw(it[3], 14, W_BOLD) for it in items]
        mode = next((m for m in ("full", "short") if sum(need(m)) + 24 * 2 <= avail), "icons")
        widths = need(mode); gap = max(10.0, (avail - sum(widths)) / (len(widths) + 1)); x = 44 + left_w + 6 + gap
        for (ic, long_l, short_l, state, on, key), wd in zip(items, widths):
            if ic == "G":
                self.T(p, x, 10, 22, 38, "G", "#4C8DF6", 19, W_BOLD, "c")
            else:
                self.icon(p, ic, x, 17, 24, SKY, width=1.9)
            if mode != "icons":
                label = (long_l if mode == "full" else short_l) + ": "; tw = self.tw(label, 14, W_MED)
                self.T(p, x + 32, 10, tw + 4, 38, label, TXT2, 14, W_MED); self.T(p, x + 32 + tw, 10, wd - 32 - tw, 38, state, GREEN if on else MUT, 14, W_BOLD)
            else:
                p.setPen(Qt.NoPen); p.setBrush(qc(GREEN if on else MUT)); p.drawEllipse(self.R(x + 28, 25, 8, 8))
            self.hit(x, 8, wd, 42, key); x += wd + gap
        if pill_w:
            px = W - pill_w - 20; r = self.R(px, 7, pill_w, 44); g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, qc("#2A74F0")); g.setColorAt(1, qc("#0A3BD6")); p.setPen(QPen(qc("#6FA8FF", 190), 1.4)); p.setBrush(QBrush(g)); p.drawRoundedRect(r, 22, 22)
            self.icon(p, "crown", px + (pill_w - 26) / 2 if pill_w < 100 else px + 14, 16, 26, GOLD, fill=True, width=1.0)
            if pill_w > 100:
                self.T(p, px + 46, 7, pill_w - 54, 44, tr("حمایت از FreeLog", "Support FreeLog"), TXT, 14, W_BOLD)
            self.hit(px, 7, pill_w, 44, "support")


# ----------------------------------------------------------------------------- the dashboard page
RECTS = {"s1": (0, 0, 302, 123), "s2": (318, 0, 300, 123), "s3": (634, 0, 379, 123), "s4": (1028, 0, 354, 123), "act": (0, 143, 775, 294), "pomo": (792, 143, 275, 294), "cal": (1082, 143, 300, 449),
         "tasks": (0, 452, 407, 285), "kan": (420, 452, 448, 285), "proj": (882, 452, 500, 285)}


def compute_layout(W: float) -> Dict[str, Any]:
    """Where every dashboard card goes for a page ``W`` pixels wide -> {'rects': {name: (x, y, w, h)}, 'height': total}. Every card keeps its own proportions (one scale per row), so nothing is ever stretched
    or clipped: wide windows use the designed arrangement, narrower ones flow into rows (2 columns, then 1), taller than the window - the page scrolls vertically, never sideways."""
    if W >= 1180:
        s = max(0.85, min(W / 1382.0, 1.6)); ox = max(0.0, (W - 1382.0 * s) / 2)
        return {"rects": {n: (ox + x * s, y * s, w * s, h * s) for n, (x, y, w, h) in RECTS.items()}, "height": 737.0 * s}
    dims = {n: (r[2], r[3]) for n, r in RECTS.items()}
    if W < 760:
        rows = [[n] for n in ("s1", "s2", "s3", "s4", "act", "pomo", "cal", "tasks", "kan", "proj")]
    elif W < 940:
        rows = [["s1", "s2"], ["s3", "s4"], ["act"], ["pomo", "cal"], ["tasks"], ["kan"], ["proj"]]
    else:
        rows = [["s1", "s2"], ["s3", "s4"], ["act"], ["pomo", "cal"], ["tasks", "kan"], ["proj"]]
    gap, margin = 16.0, 6.0
    avail = max(300.0, W - 2 * margin)
    rects, y = {}, margin
    for row in rows:
        sc = min((avail - gap * (len(row) - 1)) / sum(dims[n][0] for n in row), 1.3)
        total_w = sum(dims[n][0] * sc for n in row) + gap * (len(row) - 1)
        x = margin + (avail - total_w) / 2
        for n in row:
            w, h = dims[n][0] * sc, dims[n][1] * sc
            rects[n] = (x, y, w, h); x += w + gap
        y += max(dims[n][1] * sc for n in row) + gap
    return {"rects": rects, "height": y}


class DashboardPage(QWidget):
    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.setMinimumSize(520, 580)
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
        lay = compute_layout(float(self.width()))
        for name, (x, y, w, h) in lay["rects"].items():
            getattr(self, name).setGeometry(int(x), int(y), int(w), int(h))
        want = int(lay["height"]) + 8
        if self.minimumHeight() != want:
            self.setMinimumHeight(want)                                       # the scroll area scrolls vertically when the cards need more room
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
    d = Qt.LeftToRight if is_gregorian() else Qt.RightToLeft                  # one direction for the whole window, decided by the language
    win.setLayoutDirection(d)
    app = QApplication.instance()
    if app is not None:
        app.setLayoutDirection(d)
        win._polisher = PopupPolisher(win); app.installEventFilter(win._polisher)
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
    win._legacy = QWidget(win.root); win._legacy.hide()                          # the old header widgets (tip button ...) stay alive for the old code but can never show on screen
    win.hd_title = QLabel(win._legacy); win.hd_title.hide()
    win.tip_btn = QPushButton(win._legacy); win.tip_btn.hide()
    win.hd_timer = QPushButton(win.header); win.hd_timer.setCursor(Qt.PointingHandCursor); win.hd_timer.clicked.connect(win.toggle_timer); win.hd_timer.hide()
    win.hd_timer.setStyleSheet("QPushButton{background:rgba(30,100,255,90);border:1px solid #3C7DFF;border-radius:23px;color:#FFFFFF;font-weight:600;padding:0 16px;}QPushButton:hover{background:rgba(30,100,255,140);}")
    win.snd_btn = GlassButton("", win.theme, icon="sound"); win.snd_btn.setParent(win._legacy); win.snd_btn.clicked.connect(win.toggle_sound); win.snd_btn.hide()
    win.new_btn = GlassButton(S["new_task"], win.theme, primary=True, icon="plus"); win.new_btn.setParent(win._legacy); win.new_btn.clicked.connect(win.new_task); win.new_btn.hide()
    if not win.db.get_setting("native_titlebar", False):
        win.setWindowFlags(win.windowFlags() | Qt.FramelessWindowHint)
        win._edges = EdgeResizer(win)


def replace_dashboard(win) -> None:
    """Swap page 0 for the FreeLog dashboard. The classic dashboard widgets stay alive (hidden) because other code still updates them."""
    old = win.pages.widget(0)
    win.pages.removeWidget(old); old.setParent(None); win._classic_dash = old
    win.dash_page = DashboardPage(win)
    win.pages.insertWidget(0, win.dash_page)
