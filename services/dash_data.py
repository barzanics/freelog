"""Numbers for the FreeLog dashboard (pure functions, no Qt): today's tracked / billable time with its change, tasks done of today's, a focus score, the time-activity bars, the
filtered task list, kanban columns, the project-health card, upcoming events and the month grid. Every figure comes from your own entries - nothing is invented."""
from __future__ import annotations

import calendar
import datetime as dt
from typing import Any, Dict, List, Optional

from ..core.database import Database
from ..core.models import Client, Project, Status, TimeEntry
from ..core.persian import TEHRAN, UTC, date_to_jalali, is_gregorian, jalali_month_length, jalali_to_date, now_utc, to_tehran
from . import calendar_events as ce, day_analysis as da, project_health as ph

FOCUS_BLOCK_MIN = 25
MEET_WORDS = ("meeting", "call", "calls", "meetings", "interview", "جلسه")
ADMIN_WORDS = ("admin", "email", "finance", "planning", "management", "billing", "ادمین", "مدیریت")


def category_of(e_cat: str) -> str:
    c = (e_cat or "").lower()
    return "meet" if any(w in c for w in MEET_WORDS) else ("admin" if any(w in c for w in ADMIN_WORDS) else "focus")


def _rate(db: Database, pid: Optional[str], cache: Dict[str, float]) -> float:
    if not pid:
        return 0.0
    if pid not in cache:
        p = db.get(Project, pid)
        c = db.get(Client, p.client_id) if p and p.client_id else None
        cache[pid] = (p.rate_per_hour if p and p.rate_per_hour else (c.default_rate if c else 0.0)) or 0.0
    return cache[pid]


def focus_score(ds: Dict[str, Any]) -> int:
    """0-100 for one day: 70 % the share of tracked time spent in unbroken blocks of 25+ minutes, 30 % how much of a 4-hour target was reached."""
    total = ds["total_min"]
    if total <= 0:
        return 0
    segs = sorted(ds["segments"], key=lambda s: s["start"])
    blocks, cur = [], None
    for s in segs:
        if cur and (s["start"] - cur[1]).total_seconds() < 5 * 60:
            cur = (cur[0], max(cur[1], s["end"]))
        else:
            if cur:
                blocks.append(cur)
            cur = (s["start"], s["end"])
    if cur:
        blocks.append(cur)
    long_min = sum((b - a).total_seconds() / 60 for a, b in blocks if (b - a).total_seconds() / 60 >= FOCUS_BLOCK_MIN)
    return max(0, min(100, round(100 * (0.7 * min(1.0, long_min / total) + 0.3 * min(1.0, total / 240.0)))))


def stats(db: Database, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    today = to_tehran(now).date()
    ds, yd = da.day_summary(db, today, now), da.day_summary(db, today - dt.timedelta(days=1), now)
    rates: Dict[str, float] = {}
    amount = sum(s["minutes"] / 60 * _rate(db, s["project_id"], rates) for s in ds["segments"] if s["billable"])
    bill_h = [0.0] * 24
    lo = da.day_bounds(today)[0]
    for s in ds["segments"]:
        if s["billable"]:
            a = s["start"]
            while a < s["end"]:
                k = min(23, int((a - lo).total_seconds() // 3600)); nxt = min(s["end"], lo + dt.timedelta(hours=k + 1))
                bill_h[k] += (nxt - a).total_seconds() / 60; a = nxt
    cur = next((p.currency for p in db.all(Project) if p.currency), "USD")
    lo_utc, hi_utc = da.day_bounds(today)
    done = [TimeEntry.from_row(r) for r in db.conn.execute("SELECT * FROM entries WHERE column='done' AND completed_at>=? AND completed_at<? AND source NOT IN ('auto','prompt','quick')", (lo_utc.isoformat(), hi_utc.isoformat()))]
    open_ = [TimeEntry.from_row(r) for r in db.conn.execute(
        "SELECT * FROM entries WHERE status='planned' AND column NOT IN ('done','cancelled') AND parent_id IS NULL AND source NOT IN ('auto','prompt','quick') AND ((due_utc>=? AND due_utc<?) OR (start_utc>=? AND start_utc<?))",
        (lo_utc.isoformat(), hi_utc.isoformat(), lo_utc.isoformat(), hi_utc.isoformat()))]
    total_tasks = len(done) + len(open_)
    days14 = [da.day_summary(db, today - dt.timedelta(days=i), now) for i in range(13, -1, -1)]
    fs = [focus_score(d) for d in days14]
    return {"tracked_min": ds["total_min"], "yesterday_min": yd["total_min"], "delta_pct": round(100 * (ds["total_min"] - yd["total_min"]) / yd["total_min"]) if yd["total_min"] else None,
            "spark": ds["hour_minutes"], "billable_min": ds["billable_min"], "amount": round(amount, 2), "currency": cur, "bill_spark": [round(x, 1) for x in bill_h],
            "tasks_done": len(done), "tasks_total": total_tasks, "tasks_pct": round(100 * len(done) / total_tasks) if total_tasks else 0, "focus": fs[-1], "focus_spark": fs, "running": ds["running"]}


def activity(db: Database, span: str = "today", now: Optional[dt.datetime] = None, start: Optional[dt.date] = None, end: Optional[dt.date] = None) -> Dict[str, Any]:
    """Bars (hours for 'today', days for '7d' / '30d' / a custom range) with the dominant category of each, plus legend totals."""
    now = now or now_utc()
    today = to_tehran(now).date()
    if span == "today":
        ds = da.day_summary(db, today, now)
        lo = da.day_bounds(today)[0]
        cats = [{"focus": 0.0, "meet": 0.0, "admin": 0.0} for _ in range(24)]
        cat_of = {e[0]: category_of(e[1]) for e in db.conn.execute("SELECT id, category FROM entries WHERE status IN ('done','running') AND start_utc>=? AND start_utc<?", ((lo - dt.timedelta(days=1)).isoformat(), (lo + dt.timedelta(days=1)).isoformat()))}
        for s in ds["segments"]:
            c = cat_of.get(s["entry_id"], "focus"); a = s["start"]
            while a < s["end"]:
                k = min(23, int((a - lo).total_seconds() // 3600)); nxt = min(s["end"], lo + dt.timedelta(hours=k + 1))
                cats[k][c] += (nxt - a).total_seconds() / 60; a = nxt
        idle = _idle_by_hour(db, lo)
        bars = []
        for h in range(24):
            tot = sum(cats[h].values())
            dom = max(cats[h], key=cats[h].get) if tot else "idle"
            bars.append({"value": round(tot if tot else idle[h] / 4, 1), "cat": dom, "label": h})
        legend = {k: round(sum(c[k] for c in cats)) for k in ("focus", "meet", "admin")}; legend["idle"] = round(sum(idle))
        labels = ["12 AM", "4 AM", "8 AM", "12 PM", "4 PM", "8 PM", "12 AM"]
    else:
        n = {"7d": 7, "30d": 30}.get(span, max(1, ((end or today) - (start or today)).days + 1))
        last = end or today
        days = [last - dt.timedelta(days=i) for i in range(n - 1, -1, -1)]
        bars, legend = [], {"focus": 0, "meet": 0, "admin": 0, "idle": 0}
        for d in days:
            ds = da.day_summary(db, d, now)
            c = {"focus": 0.0, "meet": 0.0, "admin": 0.0}
            for s in ds["segments"]:
                row = db.conn.execute("SELECT category FROM entries WHERE id=?", (s["entry_id"],)).fetchone()
                c[category_of(row[0] if row else "")] += s["minutes"]
            for k in c:
                legend[k] += round(c[k])
            bars.append({"value": ds["total_min"], "cat": max(c, key=c.get) if ds["total_min"] else "idle", "label": d.day})
        labels = [str(days[i].day) for i in range(0, n, max(1, n // 6))]
    mx = max((b["value"] for b in bars), default=0)
    for b in sorted((b for b in bars if b["cat"] == "focus"), key=lambda b: -b["value"])[:2]:
        if mx and b["value"] >= 0.92 * mx:
            b["cat"] = "peak"                                          # the standout focus hours / days glow orange, as in the design
    return {"bars": bars, "legend": legend, "labels": labels, "max": mx}


def _idle_by_hour(db: Database, lo: dt.datetime) -> List[float]:
    out = [0.0] * 24
    for r in db.conn.execute("SELECT hour_start, idle_sec FROM hour_log WHERE hour_start>=? AND hour_start<?", (lo.isoformat(), (lo + dt.timedelta(days=1)).isoformat())):
        k = int((dt.datetime.fromisoformat(r[0]) - lo).total_seconds() // 3600)
        if 0 <= k < 24:
            out[k] = r[1] / 60.0
    return out


def task_counts(db: Database, now: Optional[dt.datetime] = None) -> Dict[str, int]:
    return {k: len(task_rows(db, k, now, limit=10 ** 6)) for k in ("all", "today", "overdue", "completed")}


def task_rows(db: Database, flt: str = "all", now: Optional[dt.datetime] = None, limit: int = 4) -> List[Dict[str, Any]]:
    now = now or now_utc()
    lo, hi = da.day_bounds(to_tehran(now).date())
    names = {p.id: p.name for p in db.all(Project)}
    base = "source NOT IN ('auto','prompt','quick') AND parent_id IS NULL AND "
    q = {"all": "status!='done' AND column NOT IN ('done','cancelled') ORDER BY (due_utc IS NULL), due_utc, priority",
         "today": "column NOT IN ('done','cancelled') AND due_utc>=? AND due_utc<? ORDER BY due_utc",
         "overdue": "column NOT IN ('done','cancelled') AND due_utc<? ORDER BY due_utc",
         "completed": "column='done' AND completed_at>=? ORDER BY completed_at DESC"}[flt]
    args = {"all": (), "today": (lo.isoformat(), hi.isoformat()), "overdue": (lo.isoformat(),), "completed": ((lo - dt.timedelta(days=6)).isoformat(),)}[flt]
    out = []
    for r in db.conn.execute(f"SELECT * FROM entries WHERE status IN ('planned','done','running') AND {base}{q}", args).fetchall()[:limit]:
        e = TimeEntry.from_row(r)
        due = e.due_utc
        label = ""
        if due:
            d = to_tehran(due).date(); t = to_tehran(now).date()
            label = "overdue" if due < lo and e.column != "done" else ("today" if d == t else ("tomorrow" if d == t + dt.timedelta(days=1) else d.isoformat()))
        out.append({"id": e.id, "title": e.title, "project": names.get(e.project_id or "", "") or (e.tags[0] if e.tags else ""), "due": label, "overdue": label == "overdue", "important": e.important, "done": e.column == "done"})
    return out


def kanban(db: Database, now: Optional[dt.datetime] = None, per_col: int = 2) -> Dict[str, Any]:
    now = now or now_utc()
    cols = {"todo": ("column IN ('backlog','delayed') AND status!='done'", ()), "doing": ("column IN ('in_progress','review') AND status!='done'", ()),
            "done": ("column='done' AND completed_at>=?", ((now - dt.timedelta(days=7)).isoformat(),))}
    out = {}
    for k, (w, a) in cols.items():
        rows = db.conn.execute(f"SELECT * FROM entries WHERE {w} AND source NOT IN ('auto','prompt','quick') AND parent_id IS NULL ORDER BY priority, rank", a).fetchall()
        cards = [{"id": r["id"] if hasattr(r, "keys") else None, **(lambda e: {"id": e.id, "title": e.title, "est_min": e.estimated_min, "assignees": [w_[:1].upper() for w_ in ([e.extra.get("assignee")] if e.extra.get("assignee") else [])]})(TimeEntry.from_row(r))} for r in rows[:per_col]]
        out[k] = {"count": len(rows), "cards": cards}
    return out


def project_card(db: Database, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or now_utc()
    projs = [p for p in db.all(Project) if p.status.value in ("active", "planning")] or db.all(Project)
    if not projs:
        return None
    p = sorted(projs, key=lambda x: (x.deadline is None, x.deadline or now))[0]
    h, b, prog = ph.health(db, p.id, now), ph.budget_status(db, p.id), ph.weighted_progress(db, p.id)
    from ..core.crm import Store
    nxt = next((m for m in Store(db).rows("milestones", "project_id=? AND completed=0 AND due IS NOT NULL", (p.id,), "due") if dt.datetime.fromisoformat(m["due"]) >= now), None)
    open_ms = len(Store(db).rows("milestones", "project_id=? AND completed=0", (p.id,)))
    return {"id": p.id, "milestones_open": open_ms, "name": p.name, "status": h["status"], "reason": h["reasons"][0]["text"] if h["reasons"] else "", "progress": prog["pct"], "currency": b["currency"], "amount_used": b["amount_used"],
            "amount_budget": b["amount_budget"], "hours_used": b["hours_used"], "milestone": dt.datetime.fromisoformat(nxt["due"]).date() if nxt else (p.deadline.date() if p.deadline else None), "milestone_name": nxt["name"] if nxt else "",
            "spark": [round(x, 1) for x in _weekly_hours(db, p.id, now)]}


def _weekly_hours(db: Database, pid: str, now: dt.datetime, weeks: int = 8) -> List[float]:
    out = []
    for i in range(weeks - 1, -1, -1):
        hi = now - dt.timedelta(weeks=i); lo = hi - dt.timedelta(weeks=1)
        out.append(db.conn.execute("SELECT COALESCE(SUM(duration_sec),0)/3600.0 FROM entries WHERE project_id=? AND status='done' AND start_utc>=? AND start_utc<?", (pid, lo.isoformat(), hi.isoformat())).fetchone()[0])
    return out


def upcoming(db: Database, now: Optional[dt.datetime] = None, limit: int = 3) -> List[Dict[str, Any]]:
    now = now or now_utc()
    items = [{"title": o["title"], "start": o["start"], "kind": "video" if o["link"] else ("deadline" if o["kind"] == "deadline" else "event"), "link": o["link"]} for o in ce.upcoming(db, now, 8, 14)]
    for r in db.conn.execute("SELECT * FROM entries WHERE status='planned' AND column NOT IN ('done','cancelled') AND end_utc IS NOT NULL AND start_utc>=? AND source NOT IN ('auto','prompt','quick') ORDER BY start_utc LIMIT 6", (now.isoformat(),)):
        e = TimeEntry.from_row(r); items.append({"title": e.title, "start": e.start_utc, "kind": "task", "link": ""})
    return sorted(items, key=lambda i: i["start"])[:limit]


def when_label(start: dt.datetime, now: Optional[dt.datetime] = None) -> str:
    now = now or now_utc()
    d, t = to_tehran(start), to_tehran(now)
    day = "Today" if d.date() == t.date() else ("Tomorrow" if d.date() == t.date() + dt.timedelta(days=1) else d.strftime("%b %d"))
    return f"{day} • {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def month_grid(year: int, month: int, today: Optional[dt.date] = None, event_days: Optional[set] = None) -> Dict[str, Any]:
    """Rows of 7 cells ``{day, in_month, today, event, date}``. Gregorian: Sunday first. Jalali (Persian mode): Saturday first - ``year`` / ``month`` are then Jalali."""
    today = today or to_tehran(now_utc()).date()
    event_days = event_days or set()
    cells = []
    if is_gregorian():
        first = dt.date(year, month, 1)
        pad = (first.weekday() + 1) % 7
        start = first - dt.timedelta(days=pad)
        n = ((pad + calendar.monthrange(year, month)[1] + 6) // 7) * 7
        for i in range(n):
            d = start + dt.timedelta(days=i)
            cells.append({"day": d.day, "in_month": d.month == month, "today": d == today, "event": d in event_days, "date": d})
        title = f"{calendar.month_name[month]} {year}"
    else:
        first = jalali_to_date(year, month, 1)
        pad = (first.weekday() + 2) % 7
        start = first - dt.timedelta(days=pad)
        n = ((pad + jalali_month_length(year, month) + 6) // 7) * 7
        for i in range(n):
            d = start + dt.timedelta(days=i); jy, jm, jd = date_to_jalali(d)
            cells.append({"day": jd, "in_month": jm == month, "today": d == today, "event": d in event_days, "date": d})
        title = f"{year}/{month:02d}"
    return {"title": title, "rows": [cells[i:i + 7] for i in range(0, len(cells), 7)], "year": year, "month": month}


def quick_add_task(db: Database, text: str, now: Optional[dt.datetime] = None) -> TimeEntry:
    """The dashboard's 'Add new task...' line: understands ``#tag @project 45m`` and creates a planned task for today."""
    from . import quick
    from .quickadd import resolve_project
    cap = quick.parse(text)
    now = now or now_utc()
    e = TimeEntry(title=cap.title, start_utc=now, status=Status.PLANNED, column="backlog", tags=list(cap.tags), project_id=resolve_project(db, cap.project), estimated_min=cap.minutes,
                  due_utc=da.day_bounds(to_tehran(now).date())[1] - dt.timedelta(minutes=1), source="dash")
    db.save(e)
    return e
