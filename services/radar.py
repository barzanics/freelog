"""Project radar: for every project, HOW DONE is it, how healthy, what is blocking it, and what exactly to do next - all computed from the records, each score explained.

``cards`` is the project list (sorted by urgency), ``detail`` the drill-down, ``bottlenecks`` the global "what is stopping me" ranking, ``capacity`` the next weeks' load vs. your weekly capacity."""
from __future__ import annotations

import datetime as dt
import math
from typing import Any, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.models import Project, TimeEntry
from ..core.persian import now_utc, to_tehran, tr
from . import deliverable_center as dc, project_health as ph, triage as tg

ACTIVE = ("active", "planning")
W_GREEN, W_AMBER = 75, 50


def _status_of(score: int) -> str:
    return "green" if score >= W_GREEN else "amber" if score >= W_AMBER else "red"


def breakdown(db: Database, pid: str, now: dt.datetime) -> Dict[str, int]:
    """Top-level tasks of the project by state: done / in_progress / blocked / overdue / todo."""
    t = tg.triage(db, now, pid, done_days=3650)
    c = t["counts"]
    running = sum(1 for b in tg.BUCKETS for r in t["buckets"][b] if r["column"] in ("in_progress", "review"))
    return {"done": c["done"], "overdue": c["overdue"], "blocked": c["blocked"], "in_progress": running, "todo": max(0, c["open"] - c["overdue"] - c["blocked"] - running), "total": c["open"] + c["done"]}


def _score(db: Database, p: Project, now: dt.datetime, bd: Dict[str, int]) -> Dict[str, Any]:
    pid, drivers = p.id, []

    def drv(key: str, penalty: float, detail: str) -> None:
        if penalty > 0:
            drivers.append({"key": key, "penalty": round(penalty), "detail": detail})
    fc = ph.forecast(db, pid, now)
    days_left = (to_tehran(p.deadline).date() - to_tehran(now).date()).days if p.deadline else None
    prog = ph.weighted_progress(db, pid)["pct"]
    if days_left is not None and days_left < 0 and prog < 100:
        drv("deadline", 40, tr(f"{-days_left} روز از ددلاین گذشته، {prog:.0f}٪ انجام شده", f"deadline passed {-days_left} days ago, {prog:.0f}% done"))
    elif fc.get("late_days") and fc["late_days"] > 0:
        drv("deadline", min(35, 5 + fc["late_days"] * 2), tr(f"پیش‌بینی: {fc['late_days']} روز بعد از ددلاین تمام می‌شود", f"forecast finishes {fc['late_days']} days after the deadline"))
    elif days_left is not None and days_left <= 3 and prog < 80:
        drv("deadline", 20, tr(f"{days_left} روز مانده و فقط {prog:.0f}٪ انجام شده", f"{days_left} days left, only {prog:.0f}% done"))
    drv("overdue", min(25, bd["overdue"] * 4), tr(f"{bd['overdue']} تسک عقب‌افتاده", f"{bd['overdue']} overdue task(s)"))
    bl = ph.blockers(db, pid, 0, now)
    cl = [b for b in bl if b["by"] == "client"]
    drv("client_wait", min(20, sum(min(10, b["days"]) for b in cl)), tr(f"{len(cl)} مورد منتظر کلاینت، تا {max((b['days'] for b in cl), default=0)} روز", f"{len(cl)} item(s) waiting on the client, up to {max((b['days'] for b in cl), default=0)} days"))
    drv("blocked", min(10, sum(min(5, b["days"]) for b in bl if b["by"] != "client")), tr("موانع داخلی", "internal blockers"))
    b = ph.budget_status(db, pid)
    pct = max([x for x in (b.get("hours_pct"), b.get("amount_pct")) if x is not None], default=None)
    if pct is not None:
        drv("budget", 25 if pct >= 100 else 15 if pct >= 90 else 6 if pct >= 75 else 0, tr(f"{pct:.0f}٪ از بودجه مصرف شده", f"{pct:.0f}% of the budget used"))
    sc = ph.scope_creep(db, pid)
    if sc["baseline_hours"] and sc["added_hours"] / sc["baseline_hours"] > 0.2:
        drv("scope", 10, tr(f"{sc['added_hours']:.1f} ساعت فراتر از خط مبنا اضافه شده", f"{sc['added_hours']:.1f} h added beyond the baseline"))
    od = [d for d in dc.overdue_reviews(db, now) if d["project_id"] == pid]
    drv("approvals", min(12, 4 * len(od)), tr(f"{len(od)} تحویلی از موعد بازبینی گذشته", f"{len(od)} deliverable(s) past their review date"))
    last = db.conn.execute("SELECT MAX(COALESCE(completed_at, end_utc, start_utc)) FROM entries WHERE project_id=? AND status='done'", (pid,)).fetchone()[0]
    if bd["total"] - bd["done"] > 0 and (not last or (now - dt.datetime.fromisoformat(last)).days >= 14):
        drv("idle", 12, tr("۱۴ روز یا بیشتر کاری ثبت نشده در حالی که تسک باز دارید", "no work recorded for 14+ days while tasks are open"))
    score = max(0, 100 - sum(d["penalty"] for d in drivers))
    return {"score": score, "status": _status_of(score), "drivers": sorted(drivers, key=lambda d: -d["penalty"]), "days_left": days_left, "progress": prog, "forecast": fc, "budget": b, "blockers": bl}


def next_actions(db: Database, p: Project, now: dt.datetime, sc: Dict[str, Any], bd: Dict[str, int]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    cl = [b for b in sc["blockers"] if b["by"] == "client"]
    if cl:
        w = max(cl, key=lambda b: b["days"]); out.append({"kind": "message", "msg_kind": "blocker", "label": tr(f"از کلاینت بپرس: {w['title']} ({w['days']} روز منتظر)", f"Ask the client: {w['title']} (waiting {w['days']} days)"), "entry_id": w["id"], "weight": 90})
    if bd["overdue"]:
        out.append({"kind": "triage", "bucket": "overdue", "label": tr(f"{bd['overdue']} تسک عقب‌افتاده را رسیدگی کن", f"Resolve {bd['overdue']} overdue task(s)"), "weight": 80})
    if any(d["project_id"] == p.id for d in dc.overdue_reviews(db, now)):
        out.append({"kind": "message", "msg_kind": "approval_request", "label": tr("به کلاینت یادآوری کن تحویلی را بازبینی کند", "Remind the client to review the submitted deliverable"), "weight": 70})
    pct = max([x for x in (sc["budget"].get("hours_pct"), sc["budget"].get("amount_pct")) if x is not None], default=0)
    if pct >= 90:
        out.append({"kind": "message", "msg_kind": "budget_warning", "label": tr(f"بودجه {pct:.0f}٪ مصرف شده — درباره‌ی ادامه توافق کن", f"Budget {pct:.0f}% used - agree how to continue"), "weight": 75})
    if sc["days_left"] is not None and 0 <= sc["days_left"] and bd["total"] - bd["done"] and (sc["status"] != "green" or sc["days_left"] <= 7):     # a plan is only worth a button when time is getting short
        rem = sum(r["est_min"] for b in tg.BUCKETS for r in tg.triage(db, now, p.id)["buckets"][b]) / 60
        if rem and sc["days_left"]:
            out.append({"kind": "plan", "label": tr(f"{rem:.0f} ساعت برآورد باقی مانده و {sc['days_left']} روز تا ددلاین", f"{rem:.0f} h of estimates left, {sc['days_left']} day(s) to the deadline"), "weight": 50})
    if not out:
        nxt = next((r for b in ("today", "soon", "backlog") for r in tg.triage(db, now, p.id)["buckets"][b]), None)
        out.append({"kind": "open", "label": tr(f"طبق برنامه — بعدی: {nxt['title']}", f"On track - next: {nxt['title']}") if nxt else tr("طبق برنامه", "On track"), "entry_id": nxt["id"] if nxt else None, "weight": 10})
    return sorted(out, key=lambda a: -a["weight"])[:4]


def card(db: Database, p: Project, now: dt.datetime) -> Dict[str, Any]:
    bd = breakdown(db, p.id, now)
    sc = _score(db, p, now, bd)
    ms = Store(db).rows("milestones", "project_id=? AND completed=0 AND due IS NOT NULL", (p.id,), "due", 1)
    return {"id": p.id, "name": p.name, "color": p.color, "client_id": p.client_id, "breakdown": bd, **{k: sc[k] for k in ("score", "status", "drivers", "days_left", "progress")},
            "done_pct": round(100 * bd["done"] / bd["total"], 1) if bd["total"] else 0.0, "actions": next_actions(db, p, now, sc, bd), "next_milestone": ms[0] if ms else None,
            "projected": sc["forecast"].get("projected_date"), "budget_pct": max([x for x in (sc["budget"].get("hours_pct"), sc["budget"].get("amount_pct")) if x is not None], default=None)}


def cards(db: Database, now: Optional[dt.datetime] = None, include_inactive: bool = False) -> List[Dict[str, Any]]:
    """Projects with a score, a done-percentage, an explained status and concrete next actions - the most urgent first."""
    now = now or now_utc()
    out = [card(db, p, now) for p in db.all(Project) if include_inactive or p.status.value in ACTIVE]
    return sorted(out, key=lambda c: (c["score"], -c["breakdown"]["overdue"]))


def bottlenecks(db: Database, now: Optional[dt.datetime] = None, limit: int = 12) -> List[Dict[str, Any]]:
    """Everything that is stopping work right now, across projects, ranked: client-blocked items, overdue tasks, overdue reviews, budget, deadlines."""
    now = now or now_utc()
    out: List[Dict[str, Any]] = []
    for c in cards(db, now):
        for d in c["drivers"]:
            out.append({"project_id": c["id"], "project": c["name"], "key": d["key"], "severity": d["penalty"], "detail": d["detail"], "action": next((a for a in c["actions"] if a.get("kind") != "open"), None)})
    return sorted(out, key=lambda b: -b["severity"])[:limit]


def capacity(db: Database, now: Optional[dt.datetime] = None, weeks: int = 4) -> Dict[str, Any]:
    """Estimated hours of dated open tasks per week vs. your weekly capacity (setting ``weekly_capacity_h``, default 30), plus overdue carry-over and undated hours."""
    now = now or now_utc()
    cap = float(db.get_setting("weekly_capacity_h", 30))
    t = tg.triage(db, now)
    today = to_tehran(now).date()
    start = today - dt.timedelta(days=(today.weekday() + 2) % 7)                      # week starts Saturday
    rows = []
    carry = sum(r["est_min"] for r in t["buckets"]["overdue"]) / 60.0
    for w in range(weeks):
        a, b = start + dt.timedelta(days=7 * w), start + dt.timedelta(days=7 * w + 7)
        hours = sum(r["est_min"] for k in ("today", "soon", "scheduled") for r in t["buckets"][k] if r["due"] and a <= to_tehran(r["due"]).date() < b) / 60.0
        if w == 0:
            hours += carry
        rows.append({"week_start": a, "hours": round(hours, 1), "capacity": cap, "load_pct": round(100 * hours / cap, 0) if cap else 0, "over": hours > cap})
    return {"weeks": rows, "carry_over_hours": round(carry, 1), "undated_hours": round(sum(r["est_min"] for k in ("backlog", "stale", "blocked") for r in t["buckets"][k]) / 60.0, 1), "capacity": cap}


def earnings(db: Database, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Billable time and money in the last 30 days and the value still ahead (remaining estimated hours x rate)."""
    now = now or now_utc()
    since = (now - dt.timedelta(days=30)).isoformat()
    total_h, total_amt, by = 0.0, 0.0, {}
    for p in db.all(Project):
        secs = db.conn.execute("SELECT COALESCE(SUM(duration_sec),0) FROM entries WHERE project_id=? AND status='done' AND billable=1 AND start_utc>=?", (p.id, since)).fetchone()[0]
        if secs:
            rate = ph._rate(db, p); h = secs / 3600.0
            total_h += h; total_amt += h * rate; by[p.name] = round(h * rate, 2)
    ahead = 0.0
    for p in db.all(Project):
        if p.status.value in ACTIVE:
            rem = sum(r["est_min"] for b in tg.BUCKETS for r in tg.triage(db, now, p.id)["buckets"][b]) / 60.0
            ahead += rem * ph._rate(db, p)
    return {"hours_30d": round(total_h, 1), "amount_30d": round(total_amt, 2), "by_project": by, "ahead_value": round(ahead, 2)}


def burndown(db: Database, pid: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Remaining estimated hours day by day since the start of the project: the ideal line to the deadline, what really happened, and where today's pace leads."""
    now = now or now_utc()
    p = db.get(Project, pid)
    rows = [TimeEntry.from_row(r) for r in db.conn.execute("SELECT * FROM entries WHERE project_id=? AND parent_id IS NULL AND source NOT IN ('auto','prompt','quick') AND status IN ('planned','done','running') AND column!='cancelled'", (pid,))]
    est = lambda e: (e.estimated_min or 60) / 60.0
    total = sum(est(e) for e in rows)
    today = to_tehran(now).date()
    first = min([to_tehran(e.created_at or e.start_utc).date() for e in rows if (e.created_at or e.start_utc)] + [today])
    start = to_tehran(p.start).date() if p and p.start else first
    deadline = to_tehran(p.deadline).date() if p and p.deadline else None
    end = max([d for d in (deadline, today) if d] or [today])
    start = max(start, end - dt.timedelta(days=120))
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    done = [(to_tehran(e.completed_at).date(), est(e)) for e in rows if e.status.value == "done" and e.completed_at]
    actual = [round(total - sum(h for d0, h in done if d0 <= d), 2) for d in days if d <= today]
    ideal = None
    if deadline and deadline > start:
        span = (deadline - start).days
        ideal = [round(max(0.0, total * (1 - (d - start).days / span)), 2) for d in days]
    remaining = actual[-1] if actual else total
    recent = sum(h for d0, h in done if (today - d0).days < 14) / 14.0
    projected = None
    if remaining <= 0:
        projected = today
    elif recent > 0:
        projected = today + dt.timedelta(days=int(math.ceil(remaining / recent)))
    return {"days": days, "ideal": ideal, "actual": actual, "total_h": round(total, 1), "remaining_h": round(remaining, 1), "projected_end": projected, "deadline": deadline, "today_index": len(actual) - 1, "velocity_h_per_day": round(recent, 2)}


def control(db: Database, pid: str, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Everything the Project Control page shows for one project."""
    from . import scope as sc
    now = now or now_utc()
    p = db.get(Project, pid)
    st = Store(db)
    c = card(db, p, now)
    prog = ph.weighted_progress(db, pid)
    sm = sc.summary(db, pid)
    dels = [d for d in st.rows("deliverables", "project_id=? AND visible=1 AND status IN ('submitted','under_review','pending')", (pid,))]
    return {"card": c, "burndown": burndown(db, pid, now), "milestones": prog["milestones"], "client_blockers": [b for b in ph.blockers(db, pid, 0, now) if b["by"] == "client"], "awaiting": dels,
            "overdue_reviews": [d for d in dc.overdue_reviews(db, now) if d["project_id"] == pid], "scope": {k: v for k, v in sm.items() if k != "requests_list"}, "budget": ph.budget_status(db, pid), "name": p.name}
