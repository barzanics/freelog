"""Scope & change requests: spot work that may be outside what was agreed, record it, estimate its cost, decide it, and say it politely. Classification is a *suggestion*: an ambiguous
request is never labelled extra paid work automatically - it becomes 'needs_clarification'. Budget / deadline are changed only when you explicitly apply an approved request."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Set

from ..core.crm import Store
from ..core.database import Database
from ..core.models import Project, Status, TimeEntry
from ..core.persian import now_utc, tr
from . import project_health as ph

CLASSES = ("within_scope", "potentially_outside", "needs_clarification", "approved_change", "rejected_change")
STOP = set("the a an and or to of for in on with is are be it this that we you i my your please can could would should add make do get need want also new some more as at by from have has will build create implement develop update fix improve change support polish adjust modify work task feature project item thing stuff".split())


def tokens(text: str) -> Set[str]:
    return {w for w in re.findall(r"[\w\u0600-\u06FF]{3,}", (text or "").lower()) if w not in STOP}


def _baseline_items(db: Database, pid: str) -> List[Dict[str, str]]:
    st = Store(db)
    base = (st.get("projects", pid) or {}).get("baseline") or {}
    known = set(base.get("task_ids", []))
    items = [{"kind": "baseline task", "text": t.title} for t in ph.project_tasks(db, pid) if t.id in known]
    items += [{"kind": "deliverable", "text": d["title"] + " " + d.get("description", "")} for d in st.rows("deliverables", "project_id=?", (pid,))]
    items += [{"kind": "milestone", "text": m["name"] + " " + (m.get("description") or "")} for m in st.rows("milestones", "project_id=?", (pid,))]
    items += [{"kind": "approved change", "text": c["description"]} for c in st.rows("change_requests", "project_id=? AND status='approved'", (pid,))]
    return items


def classify(db: Database, pid: str, text: str) -> Dict[str, Any]:
    """{'classification', 'matches', 'reason'} - overlap with the agreed scope (baseline tasks, deliverables, milestones, approved changes)."""
    want = tokens(text)
    items = _baseline_items(db, pid)
    if not items:
        return {"classification": "needs_clarification", "matches": [], "reason": tr("دامنه‌ی توافق‌شده ثبت نشده؛ اول خط مبنا را ثبت کن", "No agreed scope is recorded yet - set a baseline first")}
    if not want:
        return {"classification": "needs_clarification", "matches": [], "reason": tr("توضیح کافی نیست", "The request is too short to compare")}
    scored = sorted(((len(want & tokens(i["text"])) / len(want), i) for i in items), key=lambda x: -x[0])
    best, top = scored[0]
    matches = [{"kind": i["kind"], "text": i["text"][:120], "overlap": round(s, 2)} for s, i in scored[:3] if s > 0]
    approved = next((i for s, i in scored if i["kind"] == "approved change" and s >= 0.6), None)
    if approved:
        return {"classification": "approved_change", "matches": matches, "reason": tr("با تغییر تأییدشده‌ی قبلی هم‌خوان است", "Matches a change that was already approved")}
    if best >= 0.6:                                                   # only a strong overlap counts as 'within scope'; half a match is a question, not an answer
        return {"classification": "within_scope", "matches": matches, "reason": tr(f"با «{top['text'][:60]}» هم‌پوشانی زیادی دارد", f"Strong overlap with “{top['text'][:60]}”")}
    if best < 0.15:
        return {"classification": "potentially_outside", "matches": matches, "reason": tr("به هیچ مورد توافق‌شده شباهتی ندارد؛ باید تأیید شود، نه اینکه خودکار کار اضافه حساب شود", "Nothing in the agreed scope resembles it - confirm with the client; it is not automatically extra work")}
    return {"classification": "needs_clarification", "matches": matches, "reason": tr("تا حدی به دامنه نزدیک است؛ شفاف‌سازی لازم است", "Partly related to the agreed scope - needs clarification")}


def _hist(entry: str, by: str, now: dt.datetime) -> Dict[str, str]:
    return {"at": now.isoformat(), "by": by, "event": entry}


def add_request(db: Database, pid: str, description: str, requested_by: str = "client", deliverable_id: Optional[str] = None, reason: str = "", est_hours: float = 0.0,
                deadline_impact_days: int = 0, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    if not description.strip():
        raise ValueError(tr("درخواست را توضیح بده", "Describe the request"))
    if est_hours < 0 or deadline_impact_days < 0:
        raise ValueError(tr("مقدار منفی مجاز نیست", "Negative values are not allowed"))
    now = now or now_utc()
    p = db.get(Project, pid)
    if p is None:
        raise KeyError(pid)
    c = classify(db, pid, description)
    rate = p.rate_per_hour or 0.0
    return Store(db).add("change_requests", project_id=pid, description=description.strip()[:2000], requested_by=requested_by, requested_at=now.isoformat(), deliverable_id=deliverable_id, reason=reason[:1000],
                         est_hours=est_hours, budget_impact=round(est_hours * rate, 2), deadline_impact_days=deadline_impact_days, classification=c["classification"], status="open",
                         history=[_hist(f"created ({c['classification']}): {c['reason']}", requested_by, now)])


def decide(db: Database, rid: str, decision: str, note: str = "", by: str = "freelancer", apply: bool = False, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """approved / rejected. With ``apply=True`` an approved change adds its hours to the project estimate, its cost to the budget, shifts the deadline and creates a planned task."""
    if decision not in ("approved", "rejected"):
        raise ValueError("Decision must be approved or rejected")
    st, now = Store(db), now or now_utc()
    r = st.get("change_requests", rid)
    if r is None:
        raise KeyError(rid)
    if r["status"] != "open":
        raise ValueError(tr("این درخواست قبلاً تصمیم‌گیری شده", "This request was already decided"))
    hist = list(r["history"]) + [_hist(f"{decision}: {note}".strip(": "), by, now)]
    f: Dict[str, Any] = {"status": decision, "classification": "approved_change" if decision == "approved" else "rejected_change", "history": hist}
    if decision == "approved" and apply:
        p = db.get(Project, r["project_id"])
        p.estimated_hours = (p.estimated_hours or 0) + r["est_hours"]; p.budget = (p.budget or 0) + r["budget_impact"]
        if p.deadline and r["deadline_impact_days"]:
            p.deadline = p.deadline + dt.timedelta(days=r["deadline_impact_days"])
        db.save(p)
        t = TimeEntry(title=r["description"][:200], start_utc=now, status=Status.PLANNED, column="backlog", project_id=r["project_id"], estimated_min=int(r["est_hours"] * 60), source="change_request", extra={"change_request": rid})
        db.save(t); f["task_id"] = t.id
        hist.append(_hist("applied to budget / deadline", by, now))
    return st.update("change_requests", rid, **f)


def message(db: Database, rid: str, lang: str = "en") -> str:
    """The cooperative, protective reply to an out-of-scope request (copy-ready)."""
    r = Store(db).get("change_requests", rid)
    if r is None:
        raise KeyError(rid)
    est = (f" Based on a first look, I expect about {r['est_hours']:g} additional hours" + (f" and roughly {r['deadline_impact_days']} extra day(s) on the timeline" if r["deadline_impact_days"] else "") + ".") if r["est_hours"] else ""
    if lang == "fa":
        return ("ممنون از درخواست اضافه‌تان. به‌نظر می‌رسد این مورد فراتر از تحویلی‌هایی است که ابتدا روی آن‌ها توافق کردیم. با کمال میل انجامش می‌دهم؛ پیشنهاد می‌کنم اول برآورد زمان و زمان‌بندی را بفرستم تا پیش از شروع، دامنه را با هم تأیید کنیم."
                + (f" برآورد اولیه حدود {r['est_hours']:g} ساعت کار اضافه است." if r["est_hours"] else ""))
    return ("Thank you for the additional request. This item appears to extend beyond the originally agreed deliverables. I would be happy to implement it. "
            f"I can first provide an estimate of the additional effort and timeline so we can confirm the scope before proceeding.{est}")


def summary(db: Database, pid: str) -> Dict[str, Any]:
    st = Store(db)
    rows = st.rows("change_requests", "project_id=?", (pid,), "requested_at DESC")
    base = ph.scope_creep(db, pid)
    b = ph.budget_status(db, pid)
    sums = lambda status: round(sum(r["est_hours"] for r in rows if r["status"] == status), 1)
    return {"baseline_hours": base["baseline_hours"], "unplanned_added_hours": base["added_hours"], "requests": len(rows), "open": sum(r["status"] == "open" for r in rows), "approved_hours": sums("approved"), "pending_hours": sums("open"),
            "rejected": sum(r["status"] == "rejected" for r in rows), "budget_used": b["amount_used"], "budget": b["amount_budget"], "budget_remaining": round((b["amount_budget"] or 0) - b["amount_used"], 2) if b["amount_budget"] else None,
            "unreviewed_additions": [a["title"] for a in base["added"] if not any(tokens(a["title"]) & tokens(r["description"]) for r in rows)], "requests_list": rows}
