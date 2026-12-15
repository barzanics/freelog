"""Task Triage: every open task in ONE clearly coloured bucket - overdue, today, soon, waiting, scheduled, no date, stale - plus what you finished. Quick actions on each row."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..core.models import Project
from ..core.persian import format_jalali, is_gregorian, now_utc, to_fa_digits, to_tehran, tr
from ..services import triage as tg
from .focus_widgets import BUCKET_COLOR, GREEN, PRIO_COLOR, STATUS_COLOR, Ring, chip
from .glass import GlassButton

log = logging.getLogger("worktracker.triage_ui")
ORDER = ("overdue", "today", "soon", "blocked", "scheduled", "backlog", "stale", "done")
OPEN_BY_DEFAULT = {"overdue", "today", "soon", "blocked"}
SHOW_FIRST = 8


def bucket_title(b: str) -> str:
    return {"overdue": tr("عقب‌افتاده", "Overdue"), "today": tr("امروز", "Due today"), "soon": tr("۳ روز آینده", "Next 3 days"), "blocked": tr("منتظر دیگران", "Waiting on others"), "scheduled": tr("برنامه‌ریزی‌شده", "Scheduled"),
            "backlog": tr("بدون تاریخ", "No date"), "stale": tr("رهاشده", "Stale"), "done": tr("انجام‌شده (۷ روز)", "Done (7 days)")}[b]


def due_text(r: Dict[str, Any]) -> str:
    """The badge of a row: how late / how soon / how long it has been waiting."""
    b = r["bucket"]
    if b == "overdue":
        return to_fa_digits(tr(f"{r['late_days']} روز دیر", f"{r['late_days']}d late"))
    if b == "today":
        return tr("امروز", "Today")
    if b == "soon":
        n = r["due_in_days"]
        return tr("فردا", "Tomorrow") if n == 1 else to_fa_digits(tr(f"{n} روز دیگر", f"in {n}d"))
    if b == "blocked":
        who = tr("کلاینت", "client") if r["blocked_by"] == "client" else tr("مانع", "blocker")
        return to_fa_digits(tr(f"منتظر {who} · {r['late_days']} روز", f"waiting {who} · {r['late_days']}d"))
    if b == "scheduled" and r["due"]:
        return to_fa_digits(format_jalali(to_tehran(r["due"]).date()) if not is_gregorian() else f"{to_tehran(r['due']):%b %d}")
    if b == "stale":
        return to_fa_digits(tr(f"{r['late_days']} روز بی‌حرکت", f"untouched {r['late_days']}d"))
    if b == "done":
        return tr("به‌موقع ✓", "on time ✓") if r["on_time"] else (tr("با تأخیر", "late") if r["on_time"] is False else tr("انجام شد", "done"))
    return tr("بدون تاریخ", "no date")


class TaskRow(QFrame):
    def __init__(self, win, r: Dict[str, Any], on_change) -> None:
        super().__init__()
        self.win, self.r = win, r
        col = BUCKET_COLOR[r["bucket"]]; pc = PRIO_COLOR[r["priority"]]
        self.setObjectName("trow")
        self.setStyleSheet(f"#trow{{background:rgba(255,255,255,0.055);border:1px solid rgba(255,255,255,0.09);border-radius:14px;}}#trow:hover{{background:rgba(255,255,255,0.10);border-color:{col};}}")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 10, 0); lay.setSpacing(10)
        stripe = QFrame(); stripe.setFixedWidth(5); stripe.setStyleSheet(f"background:{pc};border-top-left-radius:14px;border-bottom-left-radius:14px;"); lay.addWidget(stripe)
        done = r["bucket"] == "done"
        chk = QPushButton("✓" if done else ""); chk.setFixedSize(26, 26); chk.setCursor(Qt.PointingHandCursor); chk.setToolTip(tr("انجام شد", "Mark done") if not done else tr("بازگردانی", "Reopen"))
        chk.setStyleSheet(f"QPushButton{{border:2px solid {pc};border-radius:13px;background:{GREEN if done else 'transparent'};color:#06210F;font-weight:900;padding:0;}}QPushButton:hover{{background:{GREEN};}}")
        chk.clicked.connect(lambda: (tg.reopen if done else tg.mark_done)(win.db, r["id"]) or on_change()); lay.addWidget(chk)
        mid = QVBoxLayout(); mid.setSpacing(2); mid.setContentsMargins(0, 8, 0, 8)
        title = QLabel(("★ " if r["important"] else "") + r["title"]); title.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); title.setStyleSheet(f"font-size:15px;font-weight:700;{'text-decoration:line-through;color:#8DA3DB;' if done else ''}"); title.setWordWrap(False)
        mid.addWidget(title)
        meta = []
        if r["project"]:
            meta.append("📁 " + r["project"])
        if r["subtasks"]:
            meta.append(to_fa_digits(f"☑ {r['subtasks_done']}/{r['subtasks']}"))
        if r["attachments"]:
            meta.append(to_fa_digits(f"📎 {r['attachments']}"))
        if r["est_min"]:
            meta.append(to_fa_digits(f"⏱ {r['tracked_min'] // 60}:{r['tracked_min'] % 60:02d} / {r['est_min'] // 60}:{r['est_min'] % 60:02d}"))
        if r["blocked_by"] is None and r["bucket"] == "blocked":
            meta.append(r["reason"])
        m = QLabel("   ".join(meta)); m.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); m.setStyleSheet("color:#8DA3DB;font-size:11.5px;"); mid.addWidget(m)
        lay.addLayout(mid, 1)
        lay.addWidget(chip(tr({"urgent": "فوری", "high": "مهم", "medium": "متوسط", "low": "کم"}[r["priority"]], r["priority"]), pc))
        lay.addWidget(chip(due_text(r), col, filled=r["bucket"] in ("overdue", "today")))
        if not done:
            for text, to, tip in (("+۱", "tomorrow", tr("برای فردا", "Move to tomorrow")), ("+۷", "week", tr("هفته‌ی بعد", "Move a week"))):
                b = QPushButton(text if not is_gregorian() else text.replace("۱", "1").replace("۷", "7")); b.setToolTip(tip); b.setCursor(Qt.PointingHandCursor); b.setFixedSize(38, 28)
                b.setStyleSheet("QPushButton{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);border-radius:10px;color:#CFE0FF;font-weight:700;padding:0;}QPushButton:hover{background:rgba(60,141,255,0.35);}")
                b.clicked.connect(lambda _c=False, t=to: (tg.postpone(win.db, r["id"], t), on_change())); lay.addWidget(b)
        self.setCursor(Qt.PointingHandCursor); self.setMinimumHeight(54)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        open_entry(self.win, self.r["id"])


def open_entry(win, entry_id: str) -> None:
    from ..core.models import TimeEntry
    from .dialogs import TaskDialog
    e = win.db.get(TimeEntry, entry_id)
    if e is not None and TaskDialog(win, e).exec_():
        win.refresh_all()


def apply_filters(t: Dict[str, Any], bucket: Optional[str], project_id: Optional[str], priority: Optional[str], text: str) -> Dict[str, List[Dict[str, Any]]]:
    """Pure: the rows to show per bucket after the page's filters."""
    q = (text or "").strip().lower()
    out: Dict[str, List[Dict[str, Any]]] = {}
    for b in ORDER:
        if bucket and b != bucket:
            continue
        rows = t["done"] if b == "done" else t["buckets"][b]
        rows = [r for r in rows if (not project_id or r["project_id"] == project_id) and (not priority or r["priority"] == priority) and (not q or q in r["title"].lower() or q in (r["project"] or "").lower())]
        if rows:
            out[b] = rows
    return out


class Tile(QPushButton):
    def __init__(self, label: str, count: int, color: str, active: bool) -> None:
        super().__init__()
        self.setCursor(Qt.PointingHandCursor); self.setMinimumHeight(76); self.setMinimumWidth(110)
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 8, 14, 8); lay.setSpacing(0)
        n = QLabel(to_fa_digits(str(count))); n.setStyleSheet(f"font-size:26px;font-weight:900;color:{color};background:transparent;"); n.setAttribute(Qt.WA_TransparentForMouseEvents)
        t = QLabel(label); t.setStyleSheet("color:#CFE0FF;font-size:12px;font-weight:600;background:transparent;"); t.setAttribute(Qt.WA_TransparentForMouseEvents)
        for w in (n, t):
            w.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); lay.addWidget(w)
        self.setStyleSheet(f"QPushButton{{background:rgba(255,255,255,{0.13 if active else 0.06});border:{2 if active else 1}px solid {color if active else 'rgba(255,255,255,0.12)'};border-radius:16px;}}QPushButton:hover{{background:rgba(255,255,255,0.14);}}")


def build_triage(win) -> None:
    win.tri_state = {"bucket": None, "project": None, "priority": None}
    page = QWidget(); v = QVBoxLayout(page); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(10)
    win.tri_tiles = QHBoxLayout(); win.tri_tiles.setSpacing(10); v.addLayout(win.tri_tiles)
    win.tri_info = win.label("", 11, muted=True); win.tri_info.setWordWrap(True); v.addWidget(win.tri_info)
    bar = QHBoxLayout(); bar.setSpacing(8)
    win.tri_search = QLineEdit(); win.tri_search.setPlaceholderText(tr("جستجو در تسک‌ها…", "Search tasks…")); win.tri_search.textChanged.connect(lambda _t: refresh_triage(win)); bar.addWidget(win.tri_search, 1)
    win.tri_proj = QComboBox(); win.tri_proj.setMinimumWidth(170); win.tri_proj.currentIndexChanged.connect(lambda _i: _set(win, "project", win.tri_proj.currentData())); bar.addWidget(win.tri_proj)
    win.tri_prio = QComboBox(); win.tri_prio.setMinimumWidth(130)
    for lab, key in ((tr("هر اولویت", "Any priority"), None), (tr("فوری", "Urgent"), "urgent"), (tr("مهم", "High"), "high"), (tr("متوسط", "Medium"), "medium"), (tr("کم", "Low"), "low")):
        win.tri_prio.addItem(lab, key)
    win.tri_prio.currentIndexChanged.connect(lambda _i: _set(win, "priority", win.tri_prio.currentData())); bar.addWidget(win.tri_prio)
    nb = GlassButton(tr("تسک تازه", "New task"), win.theme, primary=True, icon="plus"); nb.clicked.connect(win.new_task); bar.addWidget(nb)
    v.addLayout(bar)
    win.tri_scroll = QScrollArea(); win.tri_scroll.setWidgetResizable(True); win.tri_scroll.setFrameShape(QFrame.NoFrame)
    win.tri_body = QWidget(); win.tri_list = QVBoxLayout(win.tri_body); win.tri_list.setContentsMargins(0, 0, 6, 0); win.tri_list.setSpacing(8); win.tri_scroll.setWidget(win.tri_body); v.addWidget(win.tri_scroll, 1)
    win.tri_expanded = set(OPEN_BY_DEFAULT); win.tri_showall = set()
    win.pages.addWidget(page)


def _set(win, key: str, value) -> None:
    if win.tri_state.get(key) != value:
        win.tri_state[key] = value; refresh_triage(win)


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()
        elif it is not None and it.layout() is not None:
            _clear(it.layout())


def refresh_triage(win) -> None:
    st = win.tri_state
    t = tg.triage(win.db, now_utc())
    _clear(win.tri_tiles)
    for key, label in (("overdue", tr("عقب‌افتاده", "Overdue")), ("today", tr("امروز", "Today")), ("soon", tr("۳ روز آینده", "Next 3 days")), ("blocked", tr("منتظر دیگران", "Waiting")), ("backlog", tr("بدون تاریخ", "No date")), ("done", tr("انجام‌شده", "Done"))):
        n = t["counts"][key]
        tile = Tile(label, n, BUCKET_COLOR[key], st["bucket"] == key); tile.clicked.connect(lambda _c=False, k=key: _set(win, "bucket", None if st["bucket"] == k else k)); win.tri_tiles.addWidget(tile)
    s = t["summary"]
    win.tri_info.setText(to_fa_digits(tr(f"📊 {s['open']} تسک باز · {s['needs_attention']} نیازمند توجه فوری · مجموع تأخیرها {s['total_late_days']} روز" + (f" · به‌موقع‌بودن {s['on_time_rate']:.0f}٪" if s["on_time_rate"] is not None else "") + f" · برآورد باقی‌مانده {s['estimated_open_hours']} ساعت",
                                          f"📊 {s['open']} open · {s['needs_attention']} need attention now · {s['total_late_days']} days of lateness in total" + (f" · on-time {s['on_time_rate']:.0f}%" if s["on_time_rate"] is not None else "") + f" · {s['estimated_open_hours']} h of estimates left")))
    cur = win.tri_proj.currentData() if win.tri_proj.count() else None
    win.tri_proj.blockSignals(True); win.tri_proj.clear(); win.tri_proj.addItem(tr("همه‌ی پروژه‌ها", "All projects"), None)
    for p in sorted(win.db.all(Project), key=lambda x: x.name.lower()):
        win.tri_proj.addItem(p.name, p.id)
    _i = win.tri_proj.findData(st["project"] if st["project"] else cur); win.tri_proj.setCurrentIndex(_i if isinstance(_i, int) and _i > 0 else 0); win.tri_proj.blockSignals(False)
    shown = apply_filters(t, st["bucket"], st["project"], st["priority"], win.tri_search.text())
    _clear(win.tri_list)
    if not shown:
        e = win.label(tr("🎉 چیزی برای نمایش نیست — یا همه‌چیز مرتب است یا فیلتر خیلی تنگ است.", "🎉 Nothing here — either everything is under control, or the filter is too narrow."), 12, muted=True); e.setWordWrap(True); win.tri_list.addWidget(e)
    for b, rows in shown.items():
        col = BUCKET_COLOR[b]
        head = QPushButton(f"{'▾' if b in win.tri_expanded else '▸'}  {bucket_title(b)}   ·   {to_fa_digits(str(len(rows)))}"); head.setCursor(Qt.PointingHandCursor)
        head.setStyleSheet(f"QPushButton{{text-align:start;background:transparent;border:none;border-bottom:2px solid {col};color:{col};font-size:14px;font-weight:800;padding:6px 4px;}}")
        head.clicked.connect(lambda _c=False, k=b: (win.tri_expanded.discard(k) if k in win.tri_expanded else win.tri_expanded.add(k), refresh_triage(win))); win.tri_list.addWidget(head)
        if b not in win.tri_expanded:
            continue
        lim = len(rows) if b in win.tri_showall else SHOW_FIRST
        for r in rows[:lim]:
            win.tri_list.addWidget(TaskRow(win, r, lambda: (win.refresh_all(),)))
        if len(rows) > lim:
            more = GlassButton(to_fa_digits(tr(f"نمایش همه‌ی {len(rows)} مورد", f"Show all {len(rows)}")), win.theme); more.clicked.connect(lambda _c=False, k=b: (win.tri_showall.add(k), refresh_triage(win))); win.tri_list.addWidget(more)
    win.tri_list.addStretch(1)
