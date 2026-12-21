"""Project Radar: for every project - how DONE is it, is it healthy and WHY, what is stopping it, and the next concrete actions. Click a project for the full explanation."""
from __future__ import annotations

import logging
from typing import Any, Dict

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..core.persian import format_jalali, is_gregorian, now_utc, to_fa_digits, to_tehran, tr
from ..services import radar
from .focus_widgets import AMBER, BLUE, GRAY, GREEN, PURPLE, RED, STATUS_COLOR, Bars, Ring, StackBar, chip
from .glass import GlassButton

log = logging.getLogger("worktracker.radar_ui")
DRIVER = {"deadline": ("ددلاین", "Deadline"), "overdue": ("تسک‌های عقب‌افتاده", "Overdue tasks"), "client_wait": ("انتظار برای کلاینت", "Waiting on the client"), "blocked": ("موانع داخلی", "Internal blockers"),
          "budget": ("بودجه", "Budget"), "scope": ("افزایش دامنه", "Scope growth"), "approvals": ("تأییدهای معوق", "Overdue approvals"), "idle": ("بی‌حرکتی", "No recent work")}
STATUS_TEXT = {"green": ("سالم", "Healthy"), "amber": ("نیازمند توجه", "Needs attention"), "red": ("بحرانی", "Critical")}


def _t(pair) -> str:
    return pair[1] if is_gregorian() else pair[0]


def parts_of(bd: Dict[str, int]):
    """Segments of the progress bar: done, in progress, waiting, overdue, to do."""
    return [(bd["done"], GREEN), (bd["in_progress"], BLUE), (bd["blocked"], PURPLE), (bd["overdue"], RED), (bd["todo"], "#5B6FA8")]


def legend(bd: Dict[str, int]) -> str:
    return to_fa_digits(tr(f"✔ {bd['done']} انجام · ⏳ {bd['in_progress']} در جریان · ⛔ {bd['blocked']} منتظر · ⚠ {bd['overdue']} عقب‌افتاده · ◻ {bd['todo']} مانده", f"✔ {bd['done']} done · ⏳ {bd['in_progress']} in progress · ⛔ {bd['blocked']} waiting · ⚠ {bd['overdue']} overdue · ◻ {bd['todo']} to do"))


def deadline_text(c: Dict[str, Any]) -> str:
    d = c["days_left"]
    if d is None:
        return tr("بدون ددلاین", "No deadline")
    return to_fa_digits(tr(f"{d} روز تا ددلاین" if d >= 0 else f"{-d} روز از ددلاین گذشته", f"{d} days to the deadline" if d >= 0 else f"deadline passed {-d} days ago"))


class ProjectCardW(QFrame):
    def __init__(self, win, c: Dict[str, Any], selected: bool, on_pick) -> None:
        super().__init__()
        col = STATUS_COLOR[c["status"]]
        self.setObjectName("pcard"); self.setCursor(Qt.PointingHandCursor); self.c, self.on_pick = c, on_pick
        self.setStyleSheet(f"#pcard{{background:rgba(255,255,255,{0.12 if selected else 0.06});border:{2 if selected else 1}px solid {col if selected else 'rgba(255,255,255,0.12)'};border-radius:18px;}}#pcard:hover{{background:rgba(255,255,255,0.12);}}")
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 12, 14, 12); lay.setSpacing(14)
        lay.addWidget(Ring(c["score"], col, 64))
        mid = QVBoxLayout(); mid.setSpacing(4)
        top = QHBoxLayout(); n = QLabel(c["name"]); n.setStyleSheet("font-size:16px;font-weight:800;background:transparent;"); n.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); n.setWordWrap(True); top.addWidget(n, 1); top.addWidget(chip(_t(STATUS_TEXT[c["status"]]), col, True)); mid.addLayout(top)
        bar = StackBar(parts_of(c["breakdown"]), 12); mid.addWidget(bar)
        l = QLabel(legend(c["breakdown"]) + "   ·   " + to_fa_digits(tr(f"{c['done_pct']:.0f}٪ انجام‌شده", f"{c['done_pct']:.0f}% done"))); l.setStyleSheet("color:#CFE0FF;font-size:11.5px;background:transparent;"); l.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); l.setWordWrap(True); mid.addWidget(l)
        why = c["drivers"][0]["detail"] if c["drivers"] else tr("همه‌چیز طبق برنامه است", "Everything is on track")
        w = QLabel(deadline_text(c) + "   ·   " + why); w.setStyleSheet(f"color:{col if c['drivers'] else '#8DA3DB'};font-size:11.5px;font-weight:600;background:transparent;"); w.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); w.setWordWrap(True); mid.addWidget(w)
        lay.addLayout(mid, 1)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self.on_pick(self.c["id"])


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()
        elif it is not None and it.layout() is not None:
            _clear(it.layout())


def run_action(win, pid: str, a: Dict[str, Any]) -> None:
    from . import triage_ui as tri
    k = a["kind"]
    if k == "message":
        from .comm_ui import MessageDraftDialog
        MessageDraftDialog(win, pid, a["msg_kind"]).exec_(); win.refresh_all()
    elif k == "triage":
        win.tri_state.update(bucket=a.get("bucket"), project=pid); win.goto("triage")
    elif a.get("entry_id"):
        tri.open_entry(win, a["entry_id"])
    else:
        win.tri_state.update(bucket=None, project=pid); win.goto("triage")


class RadarPage(QWidget):
    def resizeEvent(self, e) -> None:  # noqa: N802
        self.root.setDirection(QBoxLayout.TopToBottom if self.width() < 1000 else QBoxLayout.LeftToRight); super().resizeEvent(e)


def build_radar(win) -> None:
    win.rad_sel = None
    page = RadarPage(); root = QBoxLayout(QBoxLayout.LeftToRight, page); page.root = root; root.setContentsMargins(4, 4, 4, 4); root.setSpacing(12)
    left = QVBoxLayout(); win.rad_head = win.label("", 11, muted=True); win.rad_head.setWordWrap(True); left.addWidget(win.rad_head)
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); sa.setMinimumWidth(300); sa.setMinimumHeight(360)
    win.rad_body = QWidget(); win.rad_list = QVBoxLayout(win.rad_body); win.rad_list.setSpacing(10); win.rad_list.setContentsMargins(0, 0, 6, 0); sa.setWidget(win.rad_body); left.addWidget(sa, 1)
    root.addLayout(left, 5)
    sb = QScrollArea(); sb.setWidgetResizable(True); sb.setFrameShape(QFrame.NoFrame); sb.setMinimumWidth(300); sb.setMinimumHeight(420)
    win.rad_detail_w = QWidget(); win.rad_detail = QVBoxLayout(win.rad_detail_w); win.rad_detail.setSpacing(10); sb.setWidget(win.rad_detail_w); root.addWidget(sb, 6)
    win.pages.addWidget(page)


def _pick(win, pid: str) -> None:
    win.rad_sel = pid; refresh_radar(win)


def refresh_radar(win) -> None:
    now = now_utc()
    cs = radar.cards(win.db, now)
    _clear(win.rad_list)
    red = sum(1 for c in cs if c["status"] == "red"); amber = sum(1 for c in cs if c["status"] == "amber")
    win.rad_head.setText(to_fa_digits(tr(f"{len(cs)} پروژه‌ی فعال · {red} بحرانی · {amber} نیازمند توجه — مرتب‌شده بر اساس فوریت", f"{len(cs)} active projects · {red} critical · {amber} need attention — most urgent first")))
    if not cs:
        win.rad_list.addWidget(win.label(tr("پروژه‌ی فعالی نیست. از صفحه‌ی پروژه‌ها یکی بساز.", "No active projects. Create one on the Projects page."), 12, muted=True))
    if cs and win.rad_sel not in {c["id"] for c in cs}:
        win.rad_sel = cs[0]["id"]
    for c in cs:
        win.rad_list.addWidget(ProjectCardW(win, c, c["id"] == win.rad_sel, lambda pid: _pick(win, pid)))
    win.rad_list.addStretch(1)
    _clear(win.rad_detail)
    cur = next((c for c in cs if c["id"] == win.rad_sel), None)
    if cur is not None:
        _detail(win, cur)
    _capacity(win, now)


def _detail(win, c: Dict[str, Any]) -> None:
    col = STATUS_COLOR[c["status"]]; L = win.rad_detail
    head = QHBoxLayout(); head.addWidget(Ring(c["score"], col, 84, thickness=9))
    t = QVBoxLayout(); n = win.label(c["name"], 18, True); n.setWordWrap(True); t.addWidget(n);  _h = win.label(to_fa_digits(tr(f"امتیاز سلامت {c['score']} از ۱۰۰ — {_t(STATUS_TEXT[c['status']])}", f"Health {c['score']}/100 — {_t(STATUS_TEXT[c['status']])}")), 11, muted=True); _h.setWordWrap(True); t.addWidget(_h); head.addLayout(t, 1); L.addLayout(head)
    L.addWidget(StackBar(parts_of(c["breakdown"]), 16)); lg = win.label(legend(c["breakdown"]), 10.5, muted=True); lg.setWordWrap(True); L.addWidget(lg)
    facts = [deadline_text(c)]
    if c["projected"]:
        facts.append(to_fa_digits(tr("پیش‌بینی پایان: ", "Projected finish: ") + (format_jalali(c["projected"]) if not is_gregorian() else f"{c['projected']:%b %d, %Y}")))
    if c["budget_pct"] is not None:
        facts.append(to_fa_digits(tr(f"بودجه: {c['budget_pct']:.0f}٪ مصرف", f"Budget: {c['budget_pct']:.0f}% used")))
    if c["next_milestone"]:
        facts.append(tr("مایلستون بعدی: ", "Next milestone: ") + c["next_milestone"]["name"])
    f = win.label("   ·   ".join(facts), 11); f.setWordWrap(True); L.addWidget(f)
    L.addWidget(win.label(tr("چرا این امتیاز؟", "Why this score?"), 13, True))
    if not c["drivers"]:
        L.addWidget(win.label(tr("✓ هیچ ریسکی پیدا نشد.", "✓ No risks found."), 11, muted=True))
    for d in c["drivers"]:
        row = QHBoxLayout(); lab = QLabel(_t(DRIVER[d["key"]])); lab.setMinimumWidth(130); lab.setStyleSheet("font-weight:700;background:transparent;"); row.addWidget(lab)
        bar = StackBar([(d["penalty"], RED if d["penalty"] >= 20 else AMBER), (max(0, 40 - d["penalty"]), "#00000000")], 10); row.addWidget(bar, 1); pen = QLabel(to_fa_digits(f"−{d['penalty']}")); pen.setStyleSheet(f"color:{RED if d['penalty'] >= 20 else AMBER};font-weight:800;background:transparent;"); row.addWidget(pen)
        L.addLayout(row); dt = win.label(d["detail"], 10.5, muted=True); dt.setWordWrap(True); L.addWidget(dt)
    L.addWidget(win.label(tr("کارهای بعدی پیشنهادی", "Next actions"), 13, True))
    for a in c["actions"]:
        b = GlassButton(a["label"], win.theme, primary=a is c["actions"][0], icon="check"); b.clicked.connect(lambda _c=False, act=a, pid=c["id"]: run_action(win, pid, act)); L.addWidget(b)


def _capacity(win, now) -> None:
    L = win.rad_detail
    cap = radar.capacity(win.db, now); ea = radar.earnings(win.db, now)
    L.addWidget(win.label(tr("بار کاری ۴ هفته‌ی آینده (ساعت) در برابر ظرفیت شما", "Next 4 weeks: planned hours vs your capacity"), 13, True))
    bars = Bars(); bars.set([(to_fa_digits(format_jalali(w["week_start"])[5:]) if not is_gregorian() else f"{w['week_start']:%b %d}", w["hours"], w["over"]) for w in cap["weeks"]], cap["capacity"]); L.addWidget(bars)
    over = [w for w in cap["weeks"] if w["over"]]
    msg = tr(f"⚠ {len(over)} هفته بیش از ظرفیت {cap['capacity']:.0f} ساعت پر شده — تسک‌ها را جابه‌جا یا ددلاین را مذاکره کن.", f"⚠ {len(over)} week(s) exceed your {cap['capacity']:.0f} h capacity — move tasks or renegotiate.") if over else tr("✓ بار کاری ۴ هفته‌ی آینده در ظرفیت شماست.", "✓ The next 4 weeks fit your capacity.")
    m = win.label(to_fa_digits(msg + (tr(f"  ·  {cap['undated_hours']} ساعت کار بدون تاریخ", f"  ·  {cap['undated_hours']} h undated") if cap["undated_hours"] else "")), 10.5, muted=True); m.setWordWrap(True); L.addWidget(m)
    e = win.label(to_fa_digits(tr(f"💰 ۳۰ روز اخیر: {ea['hours_30d']} ساعت قابل‌صورتحساب ≈ {ea['amount_30d']:,.0f} · ارزش کار پیش‌رو ≈ {ea['ahead_value']:,.0f}", f"💰 last 30 days: {ea['hours_30d']} billable h ≈ {ea['amount_30d']:,.0f} · work ahead ≈ {ea['ahead_value']:,.0f}")), 11); e.setWordWrap(True); L.addWidget(e)
    L.addStretch(1)
