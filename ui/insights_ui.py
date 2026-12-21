"""Insights: what your records say about how you work - KPIs with change vs. the previous period, plain-language findings with the numbers behind them, where the time went, your rhythm
(weekdays and hours), estimate accuracy, delivery trend and income by client. Computed by services/insight_engine.py."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..core.persian import format_jalali, is_gregorian, now_utc, to_fa_digits, tr
from ..services import insight_engine as ie
from .control_ui import _card, _clear, _line, kpi
from .focus_widgets import AMBER, BLUE, GREEN, PURPLE, RED, Bars, StackBar, StackWhenNarrow

log = logging.getLogger("worktracker.insights_ui")
SEV = {"warn": (RED, "⚠"), "good": (GREEN, "✓"), "info": (BLUE, "ℹ")}
PERIODS = (7, 30, 90)
WEEKDAYS = ("ش", "ی", "د", "س", "چ", "پ", "ج"), ("Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri")
PROJECT_COLORS = (BLUE, PURPLE, GREEN, AMBER, "#FF6B8B", "#2AC4E0", "#8DA3DB")


def fmt_delta(d) -> str:
    return "" if d is None else (f" ▲{d:.0f}%" if d >= 0 else f" ▼{-d:.0f}%")


def fmt_money(v: float) -> str:
    return f"{v:,.0f}"


def hour_labels() -> List[str]:
    return [f"{h:02d}" if h % 3 == 0 else "" for h in range(24)]


def build_insights(win) -> None:
    win.ins_days = 30
    page = QWidget(); v = QVBoxLayout(page); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(12)
    top = QHBoxLayout(); top.setSpacing(8); win.ins_title = win.label("", 12, True); top.addWidget(win.ins_title, 1)
    win.ins_btns = {}
    for d in PERIODS:
        b = QPushButton(to_fa_digits(tr(f"{d} روز", f"{d} days"))); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _c=False, n=d: _set_days(win, n)); top.addWidget(b); win.ins_btns[d] = b
    v.addLayout(top)
    win.ins_body = QWidget(); win.ins_lay = QVBoxLayout(win.ins_body); win.ins_lay.setSpacing(12); win.ins_lay.setContentsMargins(0, 0, 0, 0); v.addWidget(win.ins_body, 1)
    win.pages.addWidget(page)


def _set_days(win, n: int) -> None:
    if win.ins_days != n:
        win.ins_days = n; refresh_insights(win)


def _row_pair(win, left: QFrame, right: QFrame, narrow_at: int = 900) -> QHBoxLayout:
    r = QHBoxLayout(); r.setSpacing(12); r.addWidget(left, 1); r.addWidget(right, 1)
    win.__dict__.setdefault("_ins_flips", []).append(StackWhenNarrow(win.ins_body, r, narrow_at))
    return r


def refresh_insights(win) -> None:
    o = ie.overview(win.db, win.ins_days, now_utc())
    win.__dict__["_ins_flips"] = []
    for d, b in win.ins_btns.items():
        on = d == win.ins_days
        b.setStyleSheet(f"QPushButton{{background:{'qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #4DA3FF,stop:1 #1E6BFF)' if on else 'rgba(255,255,255,0.07)'};color:#FFFFFF;border:1px solid rgba(255,255,255,0.15);border-radius:15px;padding:7px 18px;font-weight:700;}}")
    win.ins_title.setText(to_fa_digits(tr(f"📊 {o['days']} روز اخیر — در مقایسه با {o['days']} روز قبل از آن", f"📊 Last {o['days']} days — compared with the {o['days']} days before")))
    L = win.ins_lay; _clear(L)
    ar = lambda d: (tr(" ▲", " ▲") if (d or 0) >= 0 else " ▼")
    tiles = QHBoxLayout(); tiles.setSpacing(10)
    dl = o["deltas"]
    for label, value, color in ((tr("زمان ثبت‌شده", "Tracked"), f"{o['tracked_h']:.0f}h{fmt_delta(dl['tracked'])}", BLUE), (tr("درآمد", "Earned"), f"{fmt_money(o['earned'])}{fmt_delta(dl['earned'])}", GREEN),
                                (tr("قابل‌صورتحساب", "Billable"), f"{o['billable_pct']:.0f}%", AMBER if o["billable_pct"] < 70 else GREEN), (tr("تسک انجام‌شده", "Tasks done"), f"{o['tasks_done']}{fmt_delta(dl['tasks'])}", PURPLE),
                                (tr("به‌موقع", "On time"), "—" if o["on_time_rate"] is None else f"{o['on_time_rate']:.0f}%", RED if (o["on_time_rate"] or 100) < 70 else GREEN),
                                (tr("درآمد هر ساعت", "Per tracked hour"), fmt_money(o["effective_rate"]), BLUE)):
        tiles.addWidget(kpi(win, label, to_fa_digits(value), color))
    L.addLayout(tiles)
    f, FL = _card(tr("نتیجه‌گیری‌ها — چه کنم؟", "Findings — what to do"))
    for it in o["findings"]:
        col, icon = SEV[it["severity"]]
        row = QFrame(); row.setStyleSheet(f"QFrame{{background:rgba(255,255,255,0.05);border-left:4px solid {col};border-radius:12px;}}QLabel{{background:transparent;border:none;}}")
        rl = QHBoxLayout(row); rl.setContentsMargins(12, 8, 12, 8); rl.addWidget(_line(icon + "  " + to_fa_digits(it["text"]), "#EAF0FF", 13)); FL.addWidget(row)
    L.addWidget(f)
    # where the time went
    f1, L1 = _card(tr("وقتت کجا رفت؟", "Where the time went"))
    for i, p in enumerate(o["by_project"]):
        head = QHBoxLayout(); head.addWidget(_line(p["name"], size=13, bold=True), 1); head.addWidget(_line(to_fa_digits(f"{p['hours']}h · {p['pct']:.0f}%" + (f" · {fmt_money(p['earned'])}" if p["earned"] else "")), "#8DA3DB", 12)); L1.addLayout(head)
        L1.addWidget(StackBar([(p["pct"], PROJECT_COLORS[i % len(PROJECT_COLORS)]), (max(0, 100 - p["pct"]), "#00000000")], 9))
    if not o["by_project"]:
        L1.addWidget(_line(tr("هنوز زمانی ثبت نشده.", "Nothing tracked yet."), "#8DA3DB"))
    # rhythm
    f2, L2 = _card(tr("ریتم کاری تو", "Your rhythm"))
    wd = Bars(); names = WEEKDAYS[1 if is_gregorian() else 0]; wd.set([(names[i], o["weekday_h"][i], False) for i in range(7)], 0.0); wd.setMinimumHeight(120); L2.addWidget(_line(tr("ساعت کار در هر روز هفته", "Hours by weekday"), "#8DA3DB", 11.5)); L2.addWidget(wd)
    hh = Bars(); hh.set([(lab, o["hour_h"][i], False) for i, lab in enumerate(hour_labels())], 0.0); hh.setMinimumHeight(120); L2.addWidget(_line(tr("ساعت کار در هر ساعت شبانه‌روز", "Hours by time of day")), ); L2.addWidget(hh)
    L.addLayout(_row_pair(win, f1, f2))
    # estimates & delivery
    f3, L3 = _card(tr("دقت برآورد", "Estimate accuracy")); e = o["estimate"]
    if e["n"] >= 1 and e["mean_ratio"]:
        pct = (e["mean_ratio"] - 1) * 100
        L3.addWidget(_line(to_fa_digits(tr(f"میانگین: کار واقعی {e['mean_ratio']:.2f} برابر برآورد است ({e['n']} تسک) — " + (f"{pct:.0f}٪ کمتر برآورد می‌کنی" if pct > 5 else f"{-pct:.0f}٪ بیشتر برآورد می‌کنی" if pct < -5 else "برآوردهایت دقیق است ✓"),
                                           f"On average the real work is {e['mean_ratio']:.2f}× the estimate ({e['n']} tasks) — " + (f"you underestimate by {pct:.0f}%" if pct > 5 else f"you overestimate by {-pct:.0f}%" if pct < -5 else "your estimates are accurate ✓"))), "#EAF0FF", 13, True))
        for w in e["worst"]:
            L3.addWidget(_line(to_fa_digits(f"{w['name']}: ×{w['ratio']:.2f} ({w['n']})"), RED if w["ratio"] >= 1.25 else GREEN, 12))
    else:
        L3.addWidget(_line(tr("برای دیدن دقت برآورد، روی تسک‌ها «تخمین زمان» بگذار و آن‌ها را تمام کن.", "Set time estimates on tasks and finish them to see your accuracy."), "#8DA3DB"))
    f4, L4 = _card(tr("روند تحویل (۸ هفته)", "Delivery trend (8 weeks)"))
    wk = Bars(); wk.set([((format_jalali(w["week_start"])[5:] if not is_gregorian() else f"{w['week_start']:%m/%d}"), float(w["done"]), False) for w in o["weekly"]], 0.0); wk.setMinimumHeight(130)
    L4.addWidget(_line(tr("تسک‌های انجام‌شده در هر هفته", "Tasks finished per week"), "#8DA3DB", 11.5)); L4.addWidget(wk)
    L.addLayout(_row_pair(win, f3, f4))
    if o["clients"]:
        f5, L5 = _card(tr("درآمد به تفکیک کلاینت", "Income by client"))
        for i, c in enumerate(o["clients"][:6]):
            head = QHBoxLayout(); head.addWidget(_line(c["name"], size=13, bold=True), 1); head.addWidget(_line(to_fa_digits(f"{fmt_money(c['earned'])} · {c['pct']:.0f}%"), RED if c["pct"] >= 60 else "#8DA3DB", 12, c["pct"] >= 60)); L5.addLayout(head)
            L5.addWidget(StackBar([(c["pct"], RED if c["pct"] >= 60 else PROJECT_COLORS[i % len(PROJECT_COLORS)]), (max(0, 100 - c["pct"]), "#00000000")], 9))
        L.addWidget(f5)
    L.addStretch(1)
