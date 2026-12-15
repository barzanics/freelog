"""Notification centre page: everything that needs you, from your real state - severity colours, snooze, mark read, dismiss, quiet hours. The bell in the header shows the unread count."""
from __future__ import annotations

import logging
from typing import Any, Dict

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from ..core.persian import now_utc, to_fa_digits, to_tehran, tr
from ..services import notify_center as nc
from .focus_widgets import AMBER, BLUE, RED
from .glass import GlassButton, LiquidCheck

log = logging.getLogger("worktracker.notify_ui")
COLOR = {"critical": RED, "high": "#FF8A3D", "medium": AMBER, "info": BLUE, "low": "#8DA3DB"}


def when(created: str) -> str:
    import datetime as dt
    try:
        s = int((now_utc() - dt.datetime.fromisoformat(created)).total_seconds())
    except (TypeError, ValueError):
        return ""
    return to_fa_digits(tr(f"{max(1, s // 60)} دقیقه پیش", f"{max(1, s // 60)} min ago") if s < 3600 else tr(f"{s // 3600} ساعت پیش", f"{s // 3600} h ago") if s < 86400 else tr(f"{s // 86400} روز پیش", f"{s // 86400} d ago"))


def open_related(win, n: Dict[str, Any]) -> None:
    from . import triage_ui
    if n.get("entry_id"):
        triage_ui.open_entry(win, n["entry_id"])
    elif n.get("project_id"):
        win.rad_sel = n["project_id"]; win.goto("radar")
    else:
        win.goto("triage")


def update_bell(win) -> int:
    n = nc.unread_count(win.db)
    hdr = getattr(win, "header", None)
    if hdr is not None:
        hdr.bell = n; hdr.update()
    return n


class Card(QFrame):
    def __init__(self, win, n: Dict[str, Any], on_change) -> None:
        super().__init__()
        col = COLOR.get(n["severity"], BLUE); unread = n["read_at"] is None
        self.setObjectName("ncard")
        self.setStyleSheet(f"#ncard{{background:rgba(255,255,255,{0.09 if unread else 0.04});border:1px solid rgba(255,255,255,0.10);border-radius:16px;}}")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 12, 0); lay.setSpacing(12)
        stripe = QFrame(); stripe.setFixedWidth(6); stripe.setStyleSheet(f"background:{col};border-top-left-radius:16px;border-bottom-left-radius:16px;"); lay.addWidget(stripe)
        mid = QVBoxLayout(); mid.setContentsMargins(0, 10, 0, 10); mid.setSpacing(3)
        t = QLabel(n["title"]); t.setStyleSheet(f"font-size:15px;font-weight:{800 if unread else 600};background:transparent;"); t.setWordWrap(True); t.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); mid.addWidget(t)
        x = QLabel(n["text"]); x.setWordWrap(True); x.setStyleSheet("color:#B8C6EC;font-size:12.5px;background:transparent;"); x.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); mid.addWidget(x)
        w = QLabel(when(n["created_at"]) + (tr("  ·  به تعویق افتاده", "  ·  snoozed") if n["snoozed_until"] else "")); w.setStyleSheet("color:#8DA3DB;font-size:11px;background:transparent;"); mid.addWidget(w)
        lay.addLayout(mid, 1)
        for text, fn, primary in ((tr("باز کردن", "Open"), lambda: (nc.mark_read(win.db, n["id"]), open_related(win, n), on_change()), True), (tr("۱ ساعت بعد", "Snooze 1h"), lambda: (nc.snooze(win.db, n["id"], 60), on_change()), False),
                                  (tr("خوانده شد", "Read"), lambda: (nc.mark_read(win.db, n["id"]), on_change()), False), ("✕", lambda: (nc.dismiss(win.db, n["id"]), on_change()), False)):
            if text == tr("خوانده شد", "Read") and not unread:
                continue
            b = GlassButton(text, win.theme, primary=primary); b.clicked.connect(lambda _c=False, f=fn: f()); lay.addWidget(b)
        self.setMinimumHeight(70)


def build_notifications(win) -> None:
    page = QWidget(); v = QVBoxLayout(page); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(10)
    win.nt_head = win.label("", 12, True); v.addWidget(win.nt_head)
    q = nc.quiet_settings(win.db); row = QHBoxLayout()
    win.nt_quiet = LiquidCheck(tr("ساعت سکوت (اعلان‌های غیرضروری در صندوق می‌مانند)", "Quiet hours (non-critical alerts wait in the inbox)"), win.theme, q["enabled"]); win.nt_quiet.toggled.connect(lambda _on: _save_quiet(win)); row.addWidget(win.nt_quiet, 1)
    win.nt_from, win.nt_to = QLineEdit(q["start"]), QLineEdit(q["end"])
    for w_ in (win.nt_from, win.nt_to):
        w_.setMaximumWidth(80); w_.editingFinished.connect(lambda: _save_quiet(win)); row.addWidget(w_)
    for text, fn in ((tr("همه خوانده شد", "Mark all read"), lambda: (nc.mark_all_read(win.db), refresh_notifications(win))), (tr("بررسی الان", "Check now"), lambda: (nc.deliver(win.db, now_utc()), refresh_notifications(win)))):
        b = GlassButton(text, win.theme); b.clicked.connect(lambda _c=False, f=fn: f()); row.addWidget(b)
    v.addLayout(row)
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); win.nt_body = QWidget(); win.nt_list = QVBoxLayout(win.nt_body); win.nt_list.setSpacing(8); win.nt_list.setContentsMargins(0, 0, 6, 0)
    sa.setWidget(win.nt_body); v.addWidget(sa, 1); win.pages.addWidget(page)


def _save_quiet(win) -> None:
    try:
        nc.set_quiet(win.db, win.nt_quiet.isChecked(), win.nt_from.text().strip(), win.nt_to.text().strip())
    except (ValueError, KeyError) as exc:
        win.toast(str(exc))


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()


def refresh_notifications(win) -> None:
    nc.deliver(win.db, now_utc())                                      # make sure the inbox reflects the current state
    rows = nc.inbox(win.db)
    n = update_bell(win)
    win.nt_head.setText(to_fa_digits(tr(f"🔔 {n} اعلان خوانده‌نشده از {len(rows)}", f"🔔 {n} unread of {len(rows)}")))
    _clear(win.nt_list)
    if not rows:
        win.nt_list.addWidget(win.label(tr("🎉 همه‌چیز آرام است؛ چیزی منتظر شما نیست.", "🎉 All quiet — nothing is waiting for you."), 12, muted=True))
    for r in rows:
        win.nt_list.addWidget(Card(win, r, lambda: refresh_notifications(win)))
    win.nt_list.addStretch(1)
