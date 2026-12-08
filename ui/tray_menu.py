"""The system-tray icon's right-click menu - FreeLog keeps running in the background (tracking, reminders, check-ins) when the window is closed.

``items(win)`` builds a plain description of the menu (label, checked state, what it does) so it can be tested; ``install`` turns it into a real QMenu that is rebuilt every time it opens,
so the timer / pomodoro / toggles always show the current state."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..core.persian import now_utc, tr
from ..services import autostart, dash_data as dd, nudges
from . import branding

log = logging.getLogger("worktracker.tray")
ROOT = Path(__file__).resolve().parents[2]


def toggle_window(win) -> None:
    if win.isVisible() and not win.isMinimized():
        win.hide()
    else:
        show_window(win)


def show_window(win) -> None:
    win.showNormal(); win.raise_(); win.activateWindow()


def quit_app(win) -> None:
    """Really quit (the close button only hides the window when 'close to tray' is on)."""
    win._quitting = True
    win.close()
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance()
    if app is not None:
        app.quit()


def _flag(win, key: str, default: bool) -> bool:
    return bool(win.db.get_setting(key, default))


def _set_flag(win, key: str, on: bool) -> None:
    win.db.set_setting(key, bool(on))


def _auto_cfg(win) -> Dict[str, Any]:
    """The saved auto-tracking settings on top of the defaults (read from the database, so the menu always shows what is really stored)."""
    from ..services.autotrack import AutoConfig
    defaults = AutoConfig().to_dict() if hasattr(AutoConfig, "to_dict") else {"enabled": True}
    return {**defaults, **win.db.get_setting("auto_config", {})}


def _toggle_auto(win) -> None:
    cfg = _auto_cfg(win); cfg["enabled"] = not cfg.get("enabled", True)
    win.db.set_setting("auto_config", cfg)
    try:
        win.auto.cfg.enabled = cfg["enabled"]
    except AttributeError:
        pass


def _toggle_portal(win) -> None:
    from . import mail_ui
    mail_ui.toggle_portal(win)


def _toggle_autostart(win) -> None:
    want = not autostart.is_on()
    try:
        autostart.set_enabled(want, ROOT)
    except OSError as exc:
        win.toast(str(exc))


def _toggle_bubble(win) -> None:
    b = getattr(win, "bubble", None)
    if b is not None:
        b.setVisible(not b.isVisible()); win.db.set_setting("bubble_visible", b.isVisible())


def _backup_now(win) -> None:
    win.runtime.auto_backup()
    win.toast(tr("پشتیبان‌گیری انجام شد", "Backup done"))


def _open_data(win) -> None:
    from PyQt5.QtCore import QUrl
    from PyQt5.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(win.data_dir)))


def _quick(win) -> None:
    b = getattr(win, "bubble", None)
    if b is not None:
        b.open_panel()


def status_lines(win) -> List[str]:
    """Read-only lines at the top of the menu: what is happening right now."""
    out = []
    try:
        s = dd.stats(win.db, now_utc())
        out.append(tr(f"امروز: {int(s['tracked_min'] // 60)}h {int(s['tracked_min'] % 60)}m ثبت شده", f"Today: {int(s['tracked_min'] // 60)}h {int(s['tracked_min'] % 60)}m tracked"))
        out.append(tr(f"تسک‌های امروز: {s['tasks_done']} از {s['tasks_total']}", f"Tasks today: {s['tasks_done']} of {s['tasks_total']}"))
        up = dd.upcoming(win.db, now_utc(), 1)
        if up:
            out.append(tr("بعدی: ", "Next: ") + f"{up[0]['title']} · {dd.when_label(up[0]['start'])}")
    except Exception:  # noqa: BLE001 - a status line must never break the menu
        log.debug("tray status failed", exc_info=True)
    return out


def items(win) -> List[Dict[str, Any]]:
    """The menu as data: {'label', 'do' (callable) / 'checked' (bool) / 'sub' (list) / 'sep' / 'info'}."""
    running = bool(getattr(win, "running", None)) if hasattr(win, "running") else False
    po = getattr(win, "pomo", None)
    po_running = bool(po and po.phase != "idle")
    muted = nudges.is_muted(win.db)
    go = lambda key: (lambda: (show_window(win), win.goto(key)))
    m: List[Dict[str, Any]] = [{"label": branding.APP_NAME + (" · " + tr("در حال اجرا", "running")), "info": True}]
    m += [{"label": x, "info": True} for x in status_lines(win)]
    m += [{"sep": True},
          {"label": tr("نمایش / پنهان کردن پنجره", "Show / hide window"), "do": lambda: toggle_window(win), "default": True},
          {"label": tr("تسک جدید…", "New task…"), "do": lambda: (show_window(win), win.new_task())},
          {"label": tr("افزودن سریع", "Quick add"), "do": lambda: _quick(win)},
          {"label": tr("رویداد تازه", "New event"), "do": lambda: (show_window(win), win.goto("calendar"))},
          {"label": tr("چک‌این ساعتی الان", "Check in now"), "do": lambda: win.runtime.show_checkin(force=True)},
          {"sep": True},
          {"label": tr("شروع / توقف تایمر", "Start / stop timer"), "do": win.toggle_timer},
          {"label": tr("پومودورو: شروع / مکث", "Pomodoro: start / pause"), "do": win.pomo_toggle},
          {"label": tr("پومودورو: بازنشانی", "Pomodoro: reset"), "do": win.pomo_do_reset} if po_running else {"label": tr("پومودورو: بازنشانی", "Pomodoro: reset"), "do": win.pomo_do_reset},
          {"sep": True},
          {"label": tr("برو به…", "Go to…"), "sub": [{"label": n, "do": go(k)} for n, k in ((tr("داشبورد", "Dashboard"), "dashboard"), (tr("تسک‌ها", "Tasks"), "tasks"), (tr("عقب‌افتاده‌ها", "Catch-up"), "catchup"),
                                                                                              (tr("تقویم", "Calendar"), "calendar"), (tr("گزارش کلاینت", "Client reports"), "client_reports"), (tr("رمزها", "Passwords"), "vault"),
                                                                                              (tr("تنظیمات", "Settings"), "settings"), (tr("درباره", "About"), "about"))]},
          {"label": tr("پروفایل من…", "My profile…"), "do": lambda: (show_window(win), __import__("worktracker.ui.profile_ui", fromlist=["x"]).ProfileDialog(win).exec_())},
          {"sep": True},
          {"label": tr("ردیابی خودکار", "Auto-tracking"), "checked": bool(_auto_cfg(win).get("enabled", True)), "do": lambda: _toggle_auto(win)},
          {"label": tr("اسکرین‌شات", "Screenshots"), "checked": _flag(win, "shots_enabled", True), "do": lambda: _set_flag(win, "shots_enabled", not _flag(win, "shots_enabled", True))},
          {"label": tr("حباب شناور", "Floating bubble"), "checked": bool(getattr(win, "bubble", None) and win.bubble.isVisible()), "do": lambda: _toggle_bubble(win)},
          {"label": tr("پورتال کلاینت (محلی)", "Client portal (local)"), "checked": bool(getattr(win, "portal", None)), "do": lambda: _toggle_portal(win)},
          {"label": tr("اجرا همراه روشن شدن رایانه", "Launch at login"), "checked": autostart.is_on(), "do": lambda: _toggle_autostart(win)},
          {"label": tr("بستن پنجره = ماندن در سینی", "Close button keeps running in tray"), "checked": _flag(win, "close_to_tray", True), "do": lambda: _set_flag(win, "close_to_tray", not _flag(win, "close_to_tray", True))},
          {"label": tr("بی‌صدا کردن اعلان‌ها", "Mute notifications"), "sub": [
              {"label": tr("۱ ساعت", "1 hour"), "do": lambda: nudges.mute(win.db, 60)}, {"label": tr("۴ ساعت", "4 hours"), "do": lambda: nudges.mute(win.db, 240)},
              {"label": tr("تا فردا", "Until tomorrow"), "do": lambda: nudges.mute(win.db, 14 * 60)}, {"label": tr("فعال کردن دوباره", "Unmute"), "do": lambda: nudges.mute(win.db, 0), "checked": muted}]},
          {"sep": True},
          {"label": tr("پشتیبان‌گیری الان", "Back up now"), "do": lambda: _backup_now(win)},
          {"label": tr("باز کردن پوشه‌ی داده", "Open data folder"), "do": lambda: _open_data(win)},
          {"label": tr("قفل کردن رمزها", "Lock passwords"), "do": lambda: win.vault.lock()},
          {"sep": True},
          {"label": tr("خروج کامل", "Quit FreeLog"), "do": lambda: quit_app(win)}]
    return m


def install(win) -> None:
    """Give the tray icon its menu (rebuilt each time it opens). No tray on this system -> nothing to do (the window then closes normally)."""
    tray = getattr(win.tray, "tray", None)
    if tray is None:
        return
    from PyQt5.QtWidgets import QAction, QMenu
    menu = QMenu()

    def fill(m, entries) -> None:
        for it in entries:
            if it.get("sep"):
                m.addSeparator(); continue
            if it.get("sub") is not None:
                fill(m.addMenu(it["label"]), it["sub"]); continue
            a = QAction(it["label"], m)
            if it.get("info"):
                a.setEnabled(False)
            elif "checked" in it and "sub" not in it:
                a.setCheckable(True); a.setChecked(bool(it["checked"]))
            if it.get("do"):
                a.triggered.connect(lambda _c=False, f=it["do"]: f())
            m.addAction(a)

    def rebuild() -> None:
        menu.clear(); fill(menu, items(win))
    menu.aboutToShow.connect(rebuild)
    rebuild()
    win._tray_menu = menu
    tray.setContextMenu(menu)
