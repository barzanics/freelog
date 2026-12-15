"""The search palette (Ctrl+K): one box for everything - tasks, projects, clients, events, messages, attachments, pages. Grouped, ranked, keyboard-driven, with typed operators."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtWidgets import QDialog, QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..core.persian import is_gregorian, now_utc, to_fa_digits, tr
from ..services import usearch as sr

log = logging.getLogger("worktracker.search_ui")
ICON = {"page": "➜", "task": "☑", "project": "📁", "client": "👤", "event": "📅", "message": "✉", "attachment": "📎", "list": "☰"}
GROUP = {"page": ("صفحه‌ها", "Pages"), "task": ("تسک‌ها", "Tasks"), "project": ("پروژه‌ها", "Projects"), "client": ("کلاینت‌ها", "Clients"), "event": ("رویدادها", "Events"), "message": ("پیام‌ها", "Messages"),
         "attachment": ("پیوست‌ها", "Attachments"), "list": ("لیست‌ها", "Lists")}


def activate(win, row: Dict[str, Any]) -> None:
    """Go where a result points."""
    from . import radar_ui, triage_ui
    k = row["kind"]
    if k == "task" or (k == "attachment" and row["meta"].get("owner_id")):
        eid = row["id"] if k == "task" else row["meta"]["owner_id"]
        triage_ui.open_entry(win, eid)
    elif k == "project":
        win.rad_sel = row["id"]; win.goto("radar")
    else:
        win.goto(row["target"])


def grouped(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows interleaved with group headers (``{'header': title}``), in the order of the best result of each group."""
    order: List[str] = []
    for r in rows:
        if r["kind"] not in order:
            order.append(r["kind"])
    out: List[Dict[str, Any]] = []
    for k in order:
        out.append({"header": GROUP[k][1 if is_gregorian() else 0]})
        out += [r for r in rows if r["kind"] == k]
    return out


class SearchPalette(QDialog):
    def __init__(self, win) -> None:
        super().__init__(win, Qt.Popup | Qt.FramelessWindowHint)
        self.win = win; self.setAttribute(Qt.WA_TranslucentBackground, True); self.resize(720, 560)
        self.rows: List[Dict[str, Any]] = []
        outer = QVBoxLayout(self); outer.setContentsMargins(14, 14, 14, 14)
        panel = QFrame(); panel.setObjectName("spanel")
        panel.setStyleSheet("#spanel{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #0E1A4D,stop:1 #1A1448);border:1px solid rgba(125,170,255,0.45);border-radius:24px;}"
                            "QLineEdit{background:rgba(255,255,255,0.08);border:1.5px solid rgba(125,170,255,0.5);border-radius:18px;padding:12px 18px;font-size:17px;color:#FFFFFF;}"
                            "QListWidget{background:transparent;border:none;outline:0;font-size:14px;color:#EAF0FF;}"
                            "QListWidget::item{padding:9px 12px;border-radius:12px;margin:1px 2px;}"
                            "QListWidget::item:selected{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #4DA3FF,stop:1 #1E6BFF);color:#FFFFFF;}"
                            "QLabel{color:#8DA3DB;font-size:11.5px;background:transparent;}")
        outer.addWidget(panel); lay = QVBoxLayout(panel); lay.setContentsMargins(16, 16, 16, 12); lay.setSpacing(8)
        self.input = QLineEdit(); self.input.setPlaceholderText(tr("جستجو در همه‌چیز…", "Search everything…")); self.input.installEventFilter(self); lay.addWidget(self.input)
        self.hint = QLabel(tr("@پروژه  ·  #برچسب  ·  !عقب‌افتاده  !امروز  !انجام‌شده  ·  >صفحه", "@project  ·  #tag  ·  !overdue  !today  !done  ·  >page")); self.hint.setWordWrap(True); lay.addWidget(self.hint)
        self.list = QListWidget(); self.list.itemActivated.connect(lambda _i: self.open_current()); self.list.itemClicked.connect(lambda _i: self.open_current()); lay.addWidget(self.list, 1)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.setInterval(110); self.timer.timeout.connect(self.run)
        self.input.textChanged.connect(lambda _t: self.timer.start()); self.run(); self.input.setFocus()

    def run(self) -> None:
        q = self.input.text().strip()
        try:
            self.rows = sr.search(self.win.db, q, now_utc()) if q else sr.recent(self.win.db, now_utc())
        except Exception:  # noqa: BLE001 - a bad record must not break the palette
            log.exception("search failed"); self.rows = []
        self.list.clear(); first = None
        if not self.rows:
            it = QListWidgetItem(tr("نتیجه‌ای پیدا نشد", "No results")); it.setFlags(Qt.NoItemFlags); self.list.addItem(it); return
        if not q:
            h = QListWidgetItem(tr("پیشنهاد: فوری‌ترین تسک‌ها و صفحه‌ها", "Suggested: your most urgent tasks and pages")); h.setFlags(Qt.NoItemFlags); self.list.addItem(h)
        for r in (grouped(self.rows) if q else self.rows):
            if "header" in r:
                it = QListWidgetItem("  " + r["header"]); it.setFlags(Qt.NoItemFlags); f = it.font(); f.setBold(True); f.setPointSizeF(9.5); it.setFont(f)
            else:
                it = QListWidgetItem(f"{ICON[r['kind']]}   {r['title']}" + (f"\n      {to_fa_digits(r['subtitle'])}" if r["subtitle"] else "")); it.setData(Qt.UserRole, r)
                first = first or it
            self.list.addItem(it)
        if first is not None:
            self.list.setCurrentItem(first)

    def _move(self, d: int) -> None:
        n = self.list.count(); i = self.list.currentRow()
        for _ in range(n):
            i = (i + d) % n
            if self.list.item(i).flags() & Qt.ItemIsSelectable:
                self.list.setCurrentRow(i); return

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.input and ev.type() == QEvent.KeyPress:
            if ev.key() in (Qt.Key_Down, Qt.Key_Up):
                self._move(1 if ev.key() == Qt.Key_Down else -1); return True
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.open_current(); return True
            if ev.key() == Qt.Key_Escape:
                self.reject(); return True
        return False

    def open_current(self) -> None:
        it = self.list.currentItem()
        row = it.data(Qt.UserRole) if it is not None else None
        if row:
            self.accept(); activate(self.win, row)
