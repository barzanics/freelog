"""Project Control - the page that replaces the Gantt chart: pick a project and see, on one screen, how done it is, whether it will make the deadline (burndown with today's pace), what is waiting
on the client, milestone progress, scope growth and budget - with the next actions as buttons."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..core.models import Project
from ..core.persian import format_jalali, is_gregorian, now_utc, to_fa_digits, to_tehran, tr
from ..services import radar
from .focus_widgets import AMBER, BLUE, GREEN, RED, STATUS_COLOR, Burndown, Ring, StackBar
from .glass import GlassButton
from .radar_ui import legend, parts_of, run_action

log = logging.getLogger("worktracker.control_ui")


def _card(title: str) -> tuple:
    f = QFrame(); f.setObjectName("cc"); f.setStyleSheet("#cc{background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);border-radius:18px;}QLabel{background:transparent;}")
    lay = QVBoxLayout(f); lay.setContentsMargins(16, 12, 16, 14); lay.setSpacing(6)
    t = QLabel(title); t.setStyleSheet("font-size:14px;font-weight:800;color:#CFE0FF;"); t.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); lay.addWidget(t)
    return f, lay


def _line(text: str, color: str = "#EAF0FF", size: float = 12.5, bold: bool = False) -> QLabel:
    l = QLabel(text); l.setWordWrap(True); l.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); l.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{800 if bold else 500};")
    return l


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()
        elif it is not None and it.layout() is not None:
            _clear(it.layout())


def build_control(win) -> None:
    win.ctl_sel = None
    page = QWidget(); v = QVBoxLayout(page); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(12)
    top = QHBoxLayout(); win.ctl_combo = QComboBox(); win.ctl_combo.setMinimumWidth(240); win.ctl_combo.currentIndexChanged.connect(lambda _i: _pick(win)); top.addWidget(win.ctl_combo, 1)
    win.ctl_draft = GlassButton(tr("پیش‌نویس به‌روزرسانی برای کلاینت", "Draft a client update"), win.theme, primary=True, icon="check"); win.ctl_draft.clicked.connect(lambda: _draft(win)); top.addWidget(win.ctl_draft)
    tb = GlassButton(tr("تسک‌های این پروژه", "Its tasks"), win.theme, icon="tasks"); tb.clicked.connect(lambda: _tasks(win)); top.addWidget(tb)
    v.addLayout(top)
    win.ctl_body = QWidget(); win.ctl_lay = QVBoxLayout(win.ctl_body); win.ctl_lay.setSpacing(12); win.ctl_lay.setContentsMargins(0, 0, 0, 0); v.addWidget(win.ctl_body, 1)
    win.pages.addWidget(page)


def _pick(win) -> None:
    pid = win.ctl_combo.currentData()
    if isinstance(pid, str) and pid != win.ctl_sel:
        win.ctl_sel = pid; refresh_control(win)


def _draft(win) -> None:
    if win.ctl_sel:
        from .comm_ui import MessageDraftDialog
        MessageDraftDialog(win, win.ctl_sel, "weekly").exec_(); win.refresh_all()


def _tasks(win) -> None:
    if win.ctl_sel:
        win.tri_state.update(bucket=None, project=win.ctl_sel); win.goto("triage")


def kpi(win, label: str, value: str, color: str, ring: Optional[float] = None) -> QFrame:
    f = QFrame(); f.setObjectName("kpi"); f.setStyleSheet(f"#kpi{{background:rgba(255,255,255,0.07);border:1px solid {color};border-radius:16px;}}QLabel{{background:transparent;}}")
    lay = QHBoxLayout(f); lay.setContentsMargins(14, 10, 14, 10); lay.setSpacing(10)
    if ring is not None:
        lay.addWidget(Ring(ring, color, 52, text=value, thickness=6))
    col = QVBoxLayout(); col.setSpacing(0)
    if ring is None:
        col.addWidget(_line(value, color, 22, True))
    col.addWidget(_line(label, "#8DA3DB", 11.5)); lay.addLayout(col, 1)
    return f


def refresh_control(win) -> None:
    now = now_utc()
    projects = [p for p in sorted(win.db.all(Project), key=lambda x: x.name.lower()) if p.status.value in radar.ACTIVE]
    win.ctl_combo.blockSignals(True); win.ctl_combo.clear()
    for p in projects:
        win.ctl_combo.addItem(p.name, p.id)
    if projects and win.ctl_sel not in {p.id for p in projects}:
        win.ctl_sel = win.rad_sel if win.rad_sel in {p.id for p in projects} else projects[0].id
    _i = win.ctl_combo.findData(win.ctl_sel); win.ctl_combo.setCurrentIndex(_i if isinstance(_i, int) and _i > 0 else 0); win.ctl_combo.blockSignals(False)
    _clear(win.ctl_lay)
    if not projects:
        win.ctl_lay.addWidget(win.label(tr("پروژه‌ی فعالی نیست.", "No active projects."), 12, muted=True)); return
    d = radar.control(win.db, win.ctl_sel, now); c = d["card"]; col = STATUS_COLOR[c["status"]]; bd = c["breakdown"]
    row = QHBoxLayout(); row.setSpacing(10)
    row.addWidget(kpi(win, tr("انجام‌شده", "Done"), f"{c['done_pct']:.0f}", GREEN, c["done_pct"])); row.addWidget(kpi(win, tr("سلامت پروژه", "Health"), f"{c['score']}", col, c["score"]))
    dl = c["days_left"]; row.addWidget(kpi(win, tr("روز تا ددلاین", "Days to deadline") if dl is None or dl >= 0 else tr("روز از ددلاین گذشته", "Days past deadline"), "—" if dl is None else to_fa_digits(str(abs(dl))), RED if (dl is not None and dl < 0) else AMBER if (dl is not None and dl <= 5) else BLUE))
    bp = c["budget_pct"]; row.addWidget(kpi(win, tr("بودجه‌ی مصرف‌شده", "Budget used"), "—" if bp is None else to_fa_digits(f"{bp:.0f}٪" if not is_gregorian() else f"{bp:.0f}%"), RED if (bp or 0) >= 90 else AMBER if (bp or 0) >= 75 else GREEN))
    row.addWidget(kpi(win, tr("ساعت باقی‌مانده", "Hours left"), to_fa_digits(f"{d['burndown']['remaining_h']:.0f}"), BLUE)); win.ctl_lay.addLayout(row)
    bar = StackBar(parts_of(bd), 16); win.ctl_lay.addWidget(bar); lg = win.label(legend(bd), 10.5, muted=True); lg.setWordWrap(True); win.ctl_lay.addWidget(lg)
    f, L = _card(tr("نمودار کار باقی‌مانده (Burndown) — آیا به ددلاین می‌رسیم؟", "Burndown — will we make the deadline?"))
    bdn = Burndown(); bdn.set(d["burndown"]); L.addWidget(bdn); b = d["burndown"]
    if b["projected_end"] and b["remaining_h"] > 0:
        late = b["deadline"] and b["projected_end"] > b["deadline"]
        end = format_jalali(b["projected_end"]) if not is_gregorian() else f"{b['projected_end']:%b %d, %Y}"
        L.addWidget(_line(to_fa_digits(tr(f"با سرعت فعلی ({b['velocity_h_per_day']} ساعت در روز) پروژه حدود {end} تمام می‌شود" + (" — بعد از ددلاین ⚠" if late else " ✓"), f"At the current pace ({b['velocity_h_per_day']} h/day) it finishes around {end}" + (" — after the deadline ⚠" if late else " ✓"))), RED if late else GREEN, 12.5, True))
    elif b["remaining_h"] > 0:
        L.addWidget(_line(tr("هنوز سرعت قابل‌اتکایی ثبت نشده؛ چند تسک را انجام‌شده کن تا پیش‌بینی ممکن شود.", "No pace recorded yet — finish a few tasks to get a forecast."), AMBER, 12.5, True))
    L.addWidget(_line(tr("خط چین نارنجی = مسیر ایده‌آل · خط آبی = واقعیت · نقطه‌چین بنفش = ادامه با سرعت امروز · خط قرمز = ددلاین", "orange dashed = ideal · blue = actual · purple dotted = today's pace · red = deadline"), "#8DA3DB", 10.5)); win.ctl_lay.addWidget(f)
    cols = QHBoxLayout(); cols.setSpacing(12)
    f1, L1 = _card(tr("مایلستون‌ها", "Milestones"))
    for m in d["milestones"][:8] or []:
        r = QHBoxLayout(); r.addWidget(_line(m["name"], size=12.5, bold=True), 1); r.addWidget(_line(to_fa_digits(f"{m['pct']:.0f}٪" if not is_gregorian() else f"{m['pct']:.0f}%"), GREEN if m["pct"] >= 100 else BLUE, 12.5, True)); L1.addLayout(r)
        L1.addWidget(StackBar([(m["pct"], GREEN if m["pct"] >= 100 else BLUE), (max(0, 100 - m["pct"]), "#00000000")], 8))
    if not d["milestones"]:
        L1.addWidget(_line(tr("مایلستونی تعریف نشده. با تعریف مایلستون، پیشرفت پروژه دقیق‌تر می‌شود.", "No milestones yet — define some to make progress measurable."), "#8DA3DB"))
    cols.addWidget(f1, 1)
    f2, L2 = _card(tr("منتظر دیگران", "Waiting & approvals"))
    for bl in d["client_blockers"][:5]:
        L2.addWidget(_line(to_fa_digits(f"⛔ {bl['title']} — " + tr(f"{bl['days']} روز منتظر کلاینت", f"{bl['days']} days waiting on the client")), AMBER if bl["days"] < 5 else RED))
    for dv in d["awaiting"][:5]:
        L2.addWidget(_line("📨 " + dv["title"] + " — " + tr("منتظر تأیید کلاینت", "awaiting the client's approval")))
    for dv in d["overdue_reviews"][:3]:
        L2.addWidget(_line(to_fa_digits("⏰ " + dv["title"] + " — " + tr(f"{dv['days_overdue']} روز از موعد بازبینی گذشته", f"{dv['days_overdue']} days past the review date")), RED))
    if not (d["client_blockers"] or d["awaiting"] or d["overdue_reviews"]):
        L2.addWidget(_line(tr("✓ چیزی منتظر کلاینت نیست.", "✓ Nothing is waiting on the client."), GREEN))
    cols.addWidget(f2, 1)
    f3, L3 = _card(tr("دامنه و بودجه", "Scope & budget")); s = d["scope"]
    L3.addWidget(_line(to_fa_digits(tr(f"خط مبنا: {s['baseline_hours']} ساعت · اضافه‌شده بدون توافق: {s['unplanned_added_hours']} ساعت", f"Baseline: {s['baseline_hours']} h · added without agreement: {s['unplanned_added_hours']} h")), RED if s["unplanned_added_hours"] > 0.2 * max(1, s["baseline_hours"]) else "#EAF0FF"))
    L3.addWidget(_line(to_fa_digits(tr(f"درخواست تغییر باز: {s['open']} ({s['pending_hours']} ساعت) · تأییدشده: {s['approved_hours']} ساعت", f"Open change requests: {s['open']} ({s['pending_hours']} h) · approved: {s['approved_hours']} h"))))
    if s["unreviewed_additions"]:
        L3.addWidget(_line("⚠ " + tr("کارهای اضافه‌شده که هنوز درخواست تغییر ندارند: ", "Added work without a change request: ") + "، ".join(s["unreviewed_additions"][:3]), AMBER))
    bu = d["budget"]
    if s["budget"]:
        L3.addWidget(_line(to_fa_digits(tr(f"بودجه: {s['budget_used']:,.0f} از {s['budget']:,.0f} · باقی‌مانده {s['budget_remaining']:,.0f}", f"Budget: {s['budget_used']:,.0f} of {s['budget']:,.0f} · {s['budget_remaining']:,.0f} left"))))
    cols.addWidget(f3, 1); win.ctl_lay.addLayout(cols)
    acts = QHBoxLayout()
    for a in c["actions"][:3]:
        btn = GlassButton(a["label"], win.theme, primary=a is c["actions"][0]); btn.clicked.connect(lambda _c=False, act=a, pid=c["id"]: run_action(win, pid, act)); acts.addWidget(btn)
    win.ctl_lay.addLayout(acts); win.ctl_lay.addStretch(1)
