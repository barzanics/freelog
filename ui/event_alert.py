"""Event reminders on screen: a small always-on-top window with a live countdown and a Join button (the meeting / webinar link), a 5-minute snooze, and - when the event has
'auto-open' on - the link opens by itself the moment it starts. Rules and timing: services/calendar_events.py."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict

from PyQt5.QtCore import QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QLabel

from ..core.persian import now_utc, to_fa_digits, to_tehran, tr
from ..services import calendar_events as ce
from .dialogs import PopDialog
from .glass import GlassButton

log = logging.getLogger("worktracker.event_alert")


def _default_opener(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


_opener = _default_opener                    # replaceable (tests, or a custom "open in my browser" command)


def open_link(win, url: str) -> bool:
    """Open a meeting link in the browser - only after it passes the same http(s) check as when it was saved."""
    try:
        _opener(ce.safe_link(url))
        return True
    except ce.EventError as exc:
        win.toast(str(exc)); return False
    except Exception:  # noqa: BLE001 - no browser / platform problem: tell the person, never crash
        log.warning("could not open %s", url, exc_info=True)
        win.toast(tr("پیوند باز نشد؛ آن را کپی کن", "Could not open the link; copy it instead"))
        return False


def countdown_text(start: dt.datetime, now: dt.datetime) -> str:
    s = int((start - now).total_seconds())
    if s > 0:
        return tr("شروع تا ", "Starts in ") + f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"
    m = -s // 60
    return tr("همین الان شروع شد", "Starting now") if m < 1 else tr(f"{m} دقیقه پیش شروع شد", f"Started {m} min ago")


class EventAlertDialog(PopDialog):
    def __init__(self, win, item: Dict[str, Any]) -> None:
        occ = item["occ"]
        super().__init__(win, tr("یادآور رویداد", "Event reminder"), "bell", 540, top=True)
        self.item, self.start = item, occ["start"]
        t = QLabel(item["text"]); t.setWordWrap(True); t.setProperty("accent", True); self.body.addWidget(t)
        self.body.addWidget(win.label(to_fa_digits(f"{to_tehran(occ['start']):%a %Y-%m-%d  %H:%M} – {to_tehran(occ['end']):%H:%M}"), 11, True))
        if occ.get("location"):
            self.body.addWidget(win.label("📍 " + occ["location"], 10, muted=True))
        self.count = win.label("", 20, True); self.body.addWidget(self.count)
        if item["link"]:
            lk = win.label("🔗 " + item["link"], 9, muted=True); lk.setWordWrap(True); self.body.addWidget(lk)
        close = GlassButton(tr("بستن", "Dismiss"), self.theme); close.clicked.connect(self.accept)
        snooze = GlassButton(tr("۵ دقیقه بعد", "Snooze 5 min"), self.theme, icon="clock"); snooze.clicked.connect(self._snooze)
        btns = [close, snooze]
        if item["link"]:
            join = GlassButton(tr("پیوستن", "Join"), self.theme, primary=True, icon="play"); join.clicked.connect(lambda: open_link(win, item["link"])); btns.append(join)
        self.buttons(*btns)
        self._opened = False
        self._timer = QTimer(self); self._timer.setInterval(1000); self._timer.timeout.connect(self._tick); self._timer.start(); self._tick()

    def _tick(self) -> None:
        now = now_utc()
        self.count.setText(to_fa_digits(countdown_text(self.start, now)))
        if self.item["auto_open"] and self.item["link"] and not self._opened and now >= self.start:
            self._opened = True
            if open_link(self.win, self.item["link"]):
                self.win.toast(tr("پیوند جلسه باز شد", "Opening your meeting link"))

    def _snooze(self) -> None:
        sn = self.win.db.get_setting("event_snoozes", [])
        sn.append({"key": self.item["key"], "until": (now_utc() + dt.timedelta(minutes=5)).isoformat(), "text": self.item["text"], "link": self.item["link"], "start": self.start.isoformat(),
                   "end": self.item["occ"]["end"].isoformat(), "title": self.item["occ"]["title"], "auto_open": self.item["auto_open"]})
        self.win.db.set_setting("event_snoozes", sn[-30:]); self.accept()
