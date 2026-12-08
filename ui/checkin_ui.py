"""The hourly check-in window: modal, always on top, and it cannot be dismissed - you either submit, say you were away, or use one of the few snoozes.
Left: what you did in the last hour (measured minutes, apps, the blocks you planned, a one-line log). Right: what you will do in the next hour (suggestions, free text, a break).
All rules live in services/checkin.py; ``apply_values`` is the only place this file touches them, so it is tested without a display."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget

from ..core.models import Project
from ..core.persian import to_fa_digits, to_tehran, tr
from ..services import checkin as ck, outline
from .dialogs import PopDialog
from .forms import FlowLayout, Segmented, chip_button
from .glass import GlassButton, LiquidCheck, LiquidSwitch

log = logging.getLogger("worktracker.checkin_ui")


def parse_plan_lines(text: str, default_min: int = 20, cap: int = 120) -> List[Dict[str, Any]]:
    """'- Write proposal 30m' / one item per line -> [{'title', 'minutes'}] (sub-lines are ignored: an hour has room for a few real tasks)."""
    out = []
    for n in outline.parse(text, max_depth=1, max_lines=12):
        out.append({"title": n.title, "minutes": max(5, min(cap, n.minutes or default_min)), "project_id": None})
    return out


def apply_values(win, hour: dt.datetime, *, away: bool = False, done_ids: Optional[List[str]] = None, carry_ids: Optional[List[str]] = None, log_title: str = "", log_minutes: int = 30,
                 log_project: Optional[str] = None, log_start: Optional[dt.datetime] = None, picked: Optional[List[Dict[str, Any]]] = None, plan_text: str = "", plan_project: Optional[str] = None,
                 free_hour: bool = False, add_break: bool = False) -> Dict[str, Any]:
    """Submit one check-in from plain values (raises ck.CheckinError with a user-facing message when something required is missing)."""
    plans = parse_plan_lines(plan_text, ck.config(win.db)["default_plan_min"])
    for p in plans:
        p["project_id"] = plan_project
    logged = {"title": log_title, "minutes": log_minutes, "project_id": log_project, "start": log_start} if log_title.strip() else None
    return ck.submit(win.db, hour, done_ids=done_ids, carry_ids=carry_ids, logged=logged, away=away, picked=picked, new_plans=plans, free_hour=free_hour, add_break=add_break)


class CheckinDialog(PopDialog):
    def __init__(self, win, hour: dt.datetime) -> None:
        local = to_tehran(hour)
        super().__init__(win, tr("چک‌این ساعتی", "Hourly check-in") + to_fa_digits(f"  ·  {local:%H:%M}"), "clock", 940, top=True)
        self.hour, self.result, self.snoozed = hour, None, False
        cfg = ck.config(self.db)
        self.pr = ck.past_report(self.db, hour)
        self.nx = ck.next_hour_candidates(self.db, hour)
        self.brk = ck.needs_break(self.db, hour)
        self.setWindowModality(Qt.ApplicationModal)
        projects = [(tr("بدون پروژه", "No project"), None)] + [(f"{p.icon} {p.name}", p.id) for p in sorted(self.db.all(Project), key=lambda x: x.name.lower())]
        cols = QHBoxLayout(); cols.setSpacing(14)
        self.p_checks: List[tuple] = []
        self.c_checks: List[tuple] = []
        if cfg["mode"] in ("both", "past"):
            cols.addWidget(self._past_card(projects), 1)
        if cfg["mode"] in ("both", "future"):
            cols.addWidget(self._future_card(projects), 1)
        self.body.addLayout(cols)
        st = ck.stats(self.db)
        left = self.win.label(to_fa_digits(tr(f"🔥 {st['streak']} چک‌این پشت‌سرهم", f"🔥 {st['streak']} check-ins in a row")) + (to_fa_digits(tr(f"   ·   {st['follow_through_pct']}٪ برنامه‌هایت را انجام داده‌ای",
                              f"   ·   you kept {st['follow_through_pct']}% of your plans")) if st["follow_through_pct"] is not None else ""), 9, muted=True)
        self.footer.insertWidget(0, left)
        self.snooze_b = GlassButton(to_fa_digits(tr(f"بعداً ({ck.snoozes_left(self.db, hour)} بار مانده)", f"Snooze {cfg['snooze_min']} min ({ck.snoozes_left(self.db, hour)} left)")), self.theme, icon="clock")
        self.snooze_b.setEnabled(ck.snoozes_left(self.db, hour) > 0); self.snooze_b.clicked.connect(self._snooze)
        ok = GlassButton(tr("ثبت چک‌این  (Ctrl+Enter)", "Submit check-in  (Ctrl+Enter)"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._submit)
        self.buttons(self.snooze_b, ok)

    # ------------------------------------------------------------------ the two halves
    def _past_card(self, projects) -> QWidget:
        c = self.win.card(); v = QVBoxLayout(c); v.setContentsMargins(16, 14, 16, 14); v.setSpacing(8)
        rep, sug = self.pr["report"], self.pr["suggestion"]
        v.addWidget(self.win.label(tr("ساعت قبل چه کردی؟", "What did you do last hour?") + to_fa_digits(f"  ({to_tehran(self.pr['hour']):%H:%M}–{to_tehran(self.hour):%H:%M})"), 12, True))
        info = to_fa_digits(tr(f"اندازه‌گیری: {rep['engaged_sec'] // 60} دقیقه فعال · {rep['logged_sec'] // 60} دقیقه ثبت‌شده · {rep['unlogged_sec'] // 60} دقیقه ثبت‌نشده",
                               f"Measured: {rep['engaged_sec'] // 60} min active · {rep['logged_sec'] // 60} min logged · {rep['unlogged_sec'] // 60} min unlogged"))
        lab = QLabel(info); lab.setWordWrap(True); lab.setProperty("accent", True); v.addWidget(lab)
        if rep["apps"]:
            row = QWidget(); fl = FlowLayout(row, 6)
            for app, sec in rep["apps"][:4]:
                b = chip_button(to_fa_digits(f"{app.replace('.exe', '')} · {sec // 60}m")); b.clicked.connect(lambda _c=False, a=app: self.log_title.setText(tr(f"کار با {a.replace('.exe', '')}", f"Work in {a.replace('.exe', '')}"))); fl.addWidget(b)
            v.addWidget(row)
        if self.pr["planned"]:
            v.addWidget(self.win.label(tr("برنامه‌ی ساعت قبل — تیک = انجام شد، بدون تیک = به این ساعت منتقل می‌شود", "Planned last hour — tick = done, unticked = carried into this hour"), 9, muted=True))
            for e in self.pr["planned"]:
                chk = LiquidCheck(to_fa_digits(f"{e.title}  ·  {e.estimated_min}m"), self.theme, False); v.addWidget(chk); self.p_checks.append((e.id, chk))
        self.away = LiquidCheck(tr("نبودم / استراحت بودم", "I was away / on a break"), self.theme, False); v.addWidget(self.away)
        self.log_title = __import__("PyQt5.QtWidgets", fromlist=["QLineEdit"]).QLineEdit(); self.log_title.setPlaceholderText(tr("چه کردی؟ (یک خط)", "What did you do? (one line)")); v.addWidget(self.log_title)
        r = QHBoxLayout(); self.log_project = QComboBox(); [self.log_project.addItem(t, d) for t, d in projects]; self.log_min = QSpinBox(); self.log_min.setRange(1, 240); self.log_min.setSuffix(" " + tr("دقیقه", "min"))
        self.log_min.setValue(max(1, sug["minutes"]) if sug else max(1, min(60, rep["unlogged_sec"] // 60 or 30))); r.addWidget(self.log_project, 1); r.addWidget(self.log_min); v.addLayout(r)
        if sug:
            self.log_title.setText(sug["title_hint"])
        last = self.db.conn.execute("SELECT title, project_id FROM entries WHERE status='done' AND source!='auto' ORDER BY end_utc DESC LIMIT 1").fetchone()
        if last:
            same = chip_button(tr("مثل قبلی", "Same as last")); same.clicked.connect(lambda: (self.log_title.setText(last[0]), self.log_project.setCurrentIndex(max(0, self.log_project.findData(last[1]))))); v.addWidget(same)
        v.addStretch()
        return c

    def _future_card(self, projects) -> QWidget:
        c = self.win.card(); v = QVBoxLayout(c); v.setContentsMargins(16, 14, 16, 14); v.setSpacing(8)
        v.addWidget(self.win.label(tr("ساعت بعد چه می‌کنی؟", "What will you do next hour?") + to_fa_digits(f"  ({to_tehran(self.hour):%H:%M}–{to_tehran(self.hour + dt.timedelta(hours=1)):%H:%M})"), 12, True))
        for o in self.nx["events"]:
            mins = int((o["start"] - self.hour).total_seconds() // 60)
            t = QLabel(to_fa_digits(f"⏰ {o['title']} — {to_tehran(o['start']):%H:%M}" + (f"  ({tr('تا', 'in')} {mins} {tr('دقیقه', 'min')})" if mins > 0 else ""))); t.setProperty("accent", True); v.addWidget(t)
        if self.nx["candidates"]:
            v.addWidget(self.win.label(tr("پیشنهادها (تیک بزن تا در برنامه بیاید)", "Suggestions (tick to plan them)"), 9, muted=True))
            for cnd in self.nx["candidates"][:6]:
                chk = LiquidCheck(to_fa_digits(f"{cnd['title']}  ·  {cnd['minutes']}m  ·  {cnd['why']}"), self.theme, False); v.addWidget(chk); self.c_checks.append((cnd, chk))
        self.plan_text = QPlainTextEdit(); self.plan_text.setMinimumHeight(70); self.plan_text.setPlaceholderText(tr("- نوشتن پیشنهاد 30m\n- جواب ایمیل‌ها", "- Write proposal 30m\n- Reply to emails")); v.addWidget(self.plan_text)
        self.plan_project = QComboBox(); [self.plan_project.addItem(t, d) for t, d in projects]; v.addWidget(self.plan_project)
        self.free = LiquidCheck(tr("ساعت آزاد (جلسه/استراحت) — برنامه‌ای ندارم", "Free hour (meeting / break) — nothing to plan"), self.theme, False); v.addWidget(self.free)
        self.brk_chk = LiquidCheck(to_fa_digits(tr(f"☕ {self.brk // 60} ساعت بی‌وقفه کار کرده‌ای؛ ۱۰ دقیقه استراحت بگذار", f"☕ {self.brk // 60} h without a break — add a 10-minute break")) if self.brk else tr("☕ ۱۰ دقیقه استراحت اضافه کن", "☕ Add a 10-minute break"), self.theme, bool(self.brk)); v.addWidget(self.brk_chk)
        v.addStretch()
        return c

    # ------------------------------------------------------------------ actions
    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key_Escape:
            e.ignore(); return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and (e.modifiers() & Qt.ControlModifier):
            self._submit(); return
        super().keyPressEvent(e)

    def reject(self) -> None:
        if self.result is not None or self.snoozed:
            super().reject()
        else:
            self.win.toast(tr("چک‌این را ثبت کن یا «بعداً» را بزن", "Submit the check-in or use Snooze"))

    def closeEvent(self, e) -> None:  # noqa: N802
        if self.result is None and not self.snoozed:
            e.ignore()
        else:
            super().closeEvent(e)

    def _snooze(self) -> None:
        if ck.snooze(self.db, self.hour):
            self.snoozed = True
            self.win.toast(to_fa_digits(tr(f"{ck.config(self.db)['snooze_min']} دقیقه دیگر دوباره می‌پرسم", f"I will ask again in {ck.config(self.db)['snooze_min']} minutes")))
            self.accept()

    def _submit(self) -> None:
        cfg = ck.config(self.db)
        past = hasattr(self, "log_title")
        fut = hasattr(self, "plan_text")
        try:
            self.result = apply_values(
                self.win, self.hour, away=past and self.away.isChecked(), done_ids=[i for i, c in self.p_checks if c.isChecked()], carry_ids=[i for i, c in self.p_checks if not c.isChecked()],
                log_title=self.log_title.text() if past else "", log_minutes=self.log_min.value() if past else 30, log_project=self.log_project.currentData() if past else None,
                log_start=self.pr["suggestion"]["from"] if (past and self.pr["suggestion"]) else self.pr["hour"], picked=[{**c, "id": c["id"]} for c, chk in self.c_checks if chk.isChecked()] if fut else [],
                plan_text=self.plan_text.toPlainText() if fut else "", plan_project=self.plan_project.currentData() if fut else None, free_hour=fut and self.free.isChecked(), add_break=fut and self.brk_chk.isChecked())
        except ck.CheckinError as exc:
            self.show_error(str(exc)); return
        if self.theme.fx is not None:
            self.theme.fx.play("success")
        r = self.result
        self.win.toast(to_fa_digits(tr(f"چک‌این ثبت شد: {r['logged']} ثبت · {r['done']} انجام‌شده · {r['planned']} برنامه", f"Check-in saved: {r['logged']} logged · {r['done']} done · {r['planned']} planned")))
        self.accept()


def settings_row(win) -> QWidget:
    """Settings: switch, which halves to ask, and how many snoozes are allowed."""
    w = QWidget(); l = QHBoxLayout(w); l.setContentsMargins(0, 0, 0, 0)
    cfg = ck.config(win.db)
    sw = LiquidSwitch(win.theme); sw.setChecked(bool(cfg["enabled"])); sw.toggled.connect(lambda on: ck.set_config(win.db, enabled=bool(on)))
    mode = Segmented([(tr("هر دو", "Both"), "both"), (tr("ساعت قبل", "Last hour"), "past"), (tr("ساعت بعد", "Next hour"), "future")], wrap=False); mode.setValue(cfg["mode"], emit=False)
    mode.changed.connect(lambda m: ck.set_config(win.db, mode=m))
    sn = QSpinBox(); sn.setRange(0, 5); sn.setValue(int(cfg["max_snooze"])); sn.setSuffix(" " + tr("بار «بعداً»", "snoozes")); sn.valueChanged.connect(lambda n: ck.set_config(win.db, max_snooze=int(n)))
    l.addWidget(win.label(tr("چک‌این ساعتی اجباری", "Forced hourly check-in"), 10)); l.addWidget(sw); l.addWidget(mode); l.addWidget(sn); l.addStretch()
    return w
