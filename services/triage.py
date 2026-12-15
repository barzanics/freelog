"""Task triage - the answer to "which of my 75 tasks are done, late, due now, waiting, or just noise?".

Every open task lands in exactly ONE bucket, with a severity score and a plain reason:
  overdue (late N days) | today | soon (next 3 days) | blocked (waiting on someone) | scheduled (later) | backlog (no date) | stale (untouched for weeks)
Done tasks are reported separately. Quick actions (done, postpone, set today, unblock) are here too, so the UI is only buttons."""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from ..core.database import Database
from ..core.models import Project, Status, TimeEntry
from ..core.persian import now_utc, to_tehran
from . import day_analysis as da

BUCKETS = ("overdue", "today", "soon", "blocked", "scheduled", "backlog", "stale")
PRIORITY = {0: "urgent", 1: "urgent", 2: "high", 3: "medium"}                       # anything above 3 is "low"
BASE = {"overdue": 70, "today": 55, "blocked": 48, "soon": 40, "stale": 22, "scheduled": 20, "backlog": 10}
STALE_DAYS = 21


def priority_name(p: int) -> str:
    return PRIORITY.get(int(p or 3), "low")


def _open(e: TimeEntry) -> bool:
    return e.status != Status.DONE and e.column not in ("done", "cancelled")


def classify(e: TimeEntry, now: dt.datetime) -> Dict[str, Any]:
    """{'bucket', 'severity', 'late_days', 'due_in_days', 'reason'} for one OPEN task."""
    lo, hi = da.day_bounds(to_tehran(now).date())
    prio = priority_name(e.priority)
    bonus = {"urgent": 12, "high": 6, "medium": 0, "low": -6}[prio] + (4 if e.important else 0)
    late, due_in = 0, None
    if e.column == "delayed":
        bucket, reason = "blocked", (e.extra or {}).get("blocked_reason") or "waiting"
        since = (e.extra or {}).get("blocked_since")
        late = (to_tehran(now).date() - to_tehran(dt.datetime.fromisoformat(since)).date()).days if since else 0
        sev = BASE["blocked"] + min(20, late * 2) + bonus
        return {"bucket": bucket, "severity": max(0, min(100, sev)), "late_days": late, "due_in_days": None, "reason": reason}
    if e.due_utc:
        if e.due_utc < lo:
            late = (to_tehran(now).date() - to_tehran(e.due_utc).date()).days
            return {"bucket": "overdue", "severity": min(100, BASE["overdue"] + min(25, late * 3) + bonus), "late_days": late, "due_in_days": -late, "reason": f"{late}d late"}
        due_in = (to_tehran(e.due_utc).date() - to_tehran(now).date()).days
        if e.due_utc < hi:
            return {"bucket": "today", "severity": min(100, BASE["today"] + bonus), "late_days": 0, "due_in_days": 0, "reason": "due today"}
        if due_in <= 3:
            return {"bucket": "soon", "severity": min(100, BASE["soon"] + (3 - due_in) * 3 + bonus), "late_days": 0, "due_in_days": due_in, "reason": f"due in {due_in}d"}
        return {"bucket": "scheduled", "severity": max(0, BASE["scheduled"] + bonus - min(10, due_in // 7)), "late_days": 0, "due_in_days": due_in, "reason": f"due in {due_in}d"}
    born = e.created_at or e.start_utc
    age = (now - born).days if born else 0                                         # never worked on and older than three weeks = stale
    if age >= STALE_DAYS and not e.duration_sec:
        return {"bucket": "stale", "severity": max(0, BASE["stale"] + bonus), "late_days": age, "due_in_days": None, "reason": f"untouched {age}d"}
    return {"bucket": "backlog", "severity": max(0, BASE["backlog"] + bonus), "late_days": 0, "due_in_days": None, "reason": "no date"}


def _row(e: TimeEntry, names: Dict[str, str], subs: Dict[str, List[TimeEntry]], now: dt.datetime, att: Dict[str, int]) -> Dict[str, Any]:
    kids = subs.get(e.id, [])
    done_kids = sum(1 for k in kids if not _open(k))
    c = classify(e, now) if _open(e) else {"bucket": "done", "severity": 0, "late_days": 0, "due_in_days": None, "reason": "done"}
    on_time = None
    if not _open(e) and e.due_utc and e.completed_at:
        on_time = e.completed_at <= e.due_utc + dt.timedelta(hours=12)
    return {"id": e.id, "title": e.title, "project_id": e.project_id, "project": names.get(e.project_id or "", ""), "priority": priority_name(e.priority), "important": bool(e.important),
            "due": e.due_utc, "est_min": e.estimated_min or 0, "tracked_min": int((e.duration_sec or 0) // 60), "subtasks": len(kids), "subtasks_done": done_kids, "attachments": att.get(e.id, 0),
            "blocked_by": (e.extra or {}).get("blocked_by") if e.column == "delayed" else None, "completed_at": e.completed_at, "on_time": on_time, "column": e.column, **c}


def triage(db: Database, now: Optional[dt.datetime] = None, project_id: Optional[str] = None, done_days: int = 7) -> Dict[str, Any]:
    """{'buckets': {name: [rows sorted by severity]}, 'done': [...], 'counts': {...}, 'summary': {...}} for top-level tasks (sub-tasks are counted inside their parent)."""
    from . import attachments as at
    now = now or now_utc()
    names = {p.id: p.name for p in db.all(Project)}
    where = "parent_id IS NULL AND source NOT IN ('auto','prompt','quick') AND status IN ('planned','done','running')" + (" AND project_id=?" if project_id else "")
    rows = [TimeEntry.from_row(r) for r in db.conn.execute(f"SELECT * FROM entries WHERE {where}", (project_id,) if project_id else ())]
    kids: Dict[str, List[TimeEntry]] = {}
    for r in db.conn.execute("SELECT * FROM entries WHERE parent_id IS NOT NULL"):
        k = TimeEntry.from_row(r); kids.setdefault(k.parent_id, []).append(k)
    att = at.counts(db, [e.id for e in rows])
    buckets: Dict[str, List[Dict[str, Any]]] = {b: [] for b in BUCKETS}
    done: List[Dict[str, Any]] = []
    cut = now - dt.timedelta(days=done_days)
    for e in rows:
        if _open(e):
            r = _row(e, names, kids, now, att); buckets[r["bucket"]].append(r)
        elif e.column == "done" and e.completed_at and e.completed_at >= cut:
            done.append(_row(e, names, kids, now, att))
    for b in buckets.values():
        b.sort(key=lambda r: (-r["severity"], r["due"] or dt.datetime.max.replace(tzinfo=dt.timezone.utc)))
    done.sort(key=lambda r: r["completed_at"], reverse=True)
    counts = {b: len(v) for b, v in buckets.items()}
    counts["open"] = sum(counts[b] for b in BUCKETS); counts["done"] = len(done)
    with_due = [r for r in done if r["on_time"] is not None]
    total_late_days = sum(r["late_days"] for r in buckets["overdue"])
    summary = {"open": counts["open"], "needs_attention": counts["overdue"] + counts["today"] + counts["blocked"], "done_recent": len(done), "completion_rate": round(100 * len(done) / max(1, len(done) + counts["open"]), 1),
               "on_time_rate": round(100 * sum(1 for r in with_due if r["on_time"]) / len(with_due), 1) if with_due else None, "total_late_days": total_late_days,
               "oldest_overdue": max((r["late_days"] for r in buckets["overdue"]), default=0), "estimated_open_hours": round(sum(r["est_min"] for b in BUCKETS for r in buckets[b]) / 60, 1)}
    return {"buckets": buckets, "done": done, "counts": counts, "summary": summary}


# ------------------------------------------------------------------ one-click actions
def mark_done(db: Database, entry_id: str, now: Optional[dt.datetime] = None) -> TimeEntry:
    e = db.get(TimeEntry, entry_id)
    if e is None:
        raise KeyError(entry_id)
    e.column, e.status, e.completed_at, e.progress = "done", Status.DONE, now or now_utc(), 100
    if not e.end_utc:
        e.end_utc = e.completed_at
    db.save(e)
    return e


def reopen(db: Database, entry_id: str) -> TimeEntry:
    e = db.get(TimeEntry, entry_id)
    if e is None:
        raise KeyError(entry_id)
    e.column, e.status, e.completed_at = "backlog", Status.PLANNED, None
    db.save(e)
    return e


def postpone(db: Database, entry_id: str, to: str = "tomorrow", now: Optional[dt.datetime] = None) -> TimeEntry:
    """to: 'today' | 'tomorrow' | 'week' (next Saturday-based working week start is not assumed: +7 days) | 'clear' (remove the date). The due time of day is kept (default 17:00 Tehran)."""
    now = now or now_utc()
    e = db.get(TimeEntry, entry_id)
    if e is None:
        raise KeyError(entry_id)
    if to == "clear":
        e.due_utc = None
    else:
        day = to_tehran(now).date() + dt.timedelta(days={"today": 0, "tomorrow": 1, "week": 7}[to])
        t = to_tehran(e.due_utc).time() if e.due_utc else dt.time(17, 0)
        e.due_utc = da.day_bounds(day)[0] + dt.timedelta(hours=t.hour, minutes=t.minute)
    if e.column == "delayed" and to != "clear":
        pass
    db.save(e)
    return e
