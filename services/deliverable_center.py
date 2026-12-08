"""Deliverables with a real lifecycle. An internally finished task is NOT an approved deliverable: a deliverable moves preparing -> ready -> submitted -> under_review -> approved /
changes_requested / rejected, can be superseded by a new version, keeps every transition (who / when / why) and counts revisions. Evidence references are restricted to http(s) links and
plain relative file names - no absolute paths, no ``..``, no drive letters."""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse
from typing import Any, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import now_utc, tr
from ..reports import locale_us as us
from . import client_ops as ops

STATUSES = ("preparing", "ready", "submitted", "under_review", "approved", "changes_requested", "rejected", "superseded")
ALIAS = {"pending": "submitted"}                                   # the older single "pending" state means: submitted, waiting for the client
TRANSITIONS = {"preparing": {"ready", "submitted", "superseded"}, "ready": {"preparing", "submitted", "superseded"}, "submitted": {"under_review", "approved", "changes_requested", "rejected", "superseded"},
               "under_review": {"approved", "changes_requested", "rejected", "superseded"}, "changes_requested": {"preparing", "ready", "submitted", "superseded"}, "rejected": {"preparing", "superseded"},
               "approved": {"superseded"}, "superseded": set()}


class DeliverableError(ValueError):
    """Illegal deliverable operation (message is user-facing)."""


def safe_ref(ref: str) -> str:
    """An evidence / file reference: an http(s) URL, or a plain relative file name. Anything that could point outside the project is refused."""
    r = (ref or "").strip()
    if not r:
        return ""
    if re.match(r"^https?://", r, re.IGNORECASE):
        if not urllib.parse.urlparse(r).netloc or re.search(r"[\s\x00-\x1f]", r):
            raise DeliverableError(tr("پیوند نامعتبر", "Invalid link"))
        return r
    if r.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", r) or ".." in re.split(r"[\\/]", r) or "\x00" in r or r.lower().startswith(("file:", "javascript:", "data:")):
        raise DeliverableError(tr("مسیر فایل باید نسبی و بی‌خطر باشد", "File references must be plain relative names"))
    return r[:300]


def _row(db: Database, did: str) -> Dict[str, Any]:
    d = Store(db).get("deliverables", did)
    if d is None:
        raise KeyError(did)
    d["status"] = ALIAS.get(d["status"], d["status"])
    return d


def create(db: Database, project_id: str, title: str, description: str = "", milestone_id: Optional[str] = None, refs: Optional[List[str]] = None, review_days: int = 3,
           visible: bool = True, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    if not title.strip():
        raise DeliverableError(tr("نام تحویلی را بنویس", "Name the deliverable"))
    now = now or now_utc()
    d = Store(db).add("deliverables", project_id=project_id, milestone_id=milestone_id, title=title.strip()[:200], description=description.strip()[:2000], kind="link", ref="", status="preparing",
                      evidence=[safe_ref(r) for r in (refs or [])] if False else "\n".join(safe_ref(r) for r in (refs or []) if r.strip()), visible=int(visible), version=1, revision_count=0)
    Store(db).add("deliverable_events", deliverable_id=d["id"], at=now.isoformat(), from_status="", to_status="preparing", note="created")
    return _row(db, d["id"])


def transition(db: Database, did: str, to: str, note: str = "", now: Optional[dt.datetime] = None, review_business_days: int = 3) -> Dict[str, Any]:
    now = now or now_utc()
    if to not in STATUSES:
        raise DeliverableError(tr("وضعیت نامعتبر", "Unknown status"))
    d = _row(db, did)
    if to not in TRANSITIONS[d["status"]]:
        raise DeliverableError(tr(f"از «{d['status']}» نمی‌شود به «{to}» رفت", f"Cannot move from '{d['status']}' to '{to}'"))
    f: Dict[str, Any] = {"status": to}
    if to == "submitted":
        f.update(delivered_at=now.isoformat(), review_due=us.add_business_days(now.date(), review_business_days).isoformat())
    if to in ("approved", "changes_requested", "rejected"):
        f.update(decided_at=now.isoformat(), feedback=(note or d["feedback"])[:2000])
    if to == "changes_requested":
        f["revision_count"] = d["revision_count"] + 1
    Store(db).update("deliverables", did, **f)
    Store(db).add("deliverable_events", deliverable_id=did, at=now.isoformat(), from_status=d["status"], to_status=to, note=note[:500])
    if to in ("approved", "changes_requested", "rejected"):
        ops.log_change(db, d["project_id"], {"approved": "Approved: ", "changes_requested": "Changes requested: ", "rejected": "Not accepted: "}[to] + d["title"], "approval", bool(d["visible"]), now)
    return _row(db, did)


def new_version(db: Database, did: str, note: str = "", now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Replace a deliverable with its next version: the old one becomes 'superseded' (kept as evidence of what was submitted), the new one starts in preparation."""
    old = _row(db, did)
    if old["status"] == "superseded":
        raise DeliverableError(tr("این نسخه قبلاً جایگزین شده", "This version is already superseded"))
    transition(db, did, "superseded", note or "new version", now)
    new = Store(db).add("deliverables", project_id=old["project_id"], milestone_id=old["milestone_id"], title=old["title"], description=old["description"], kind=old["kind"], ref=old["ref"], status="preparing",
                        evidence="", visible=old["visible"], version=old["version"] + 1, revision_count=old["revision_count"])
    Store(db).add("deliverable_events", deliverable_id=new["id"], at=(now or now_utc()).isoformat(), from_status="", to_status="preparing", note=f"version {old['version'] + 1}")
    return _row(db, new["id"])


def history(db: Database, did: str) -> List[Dict[str, Any]]:
    return Store(db).rows("deliverable_events", "deliverable_id=?", (did,), "at")


def overdue_reviews(db: Database, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Submitted / under-review deliverables whose expected review date (business days) has passed - these need a polite reminder."""
    today = (now or now_utc()).date()
    out = []
    for d in Store(db).rows("deliverables", "status IN ('submitted','under_review','pending') AND review_due IS NOT NULL"):
        due = dt.date.fromisoformat(d["review_due"][:10])
        if due < today:
            out.append({**d, "days_overdue": (today - due).days})
    return sorted(out, key=lambda x: -x["days_overdue"])


def summary(db: Database, project_id: str) -> Dict[str, Any]:
    rows = [dict(d, status=ALIAS.get(d["status"], d["status"])) for d in Store(db).rows("deliverables", "project_id=?", (project_id,), "delivered_at")]
    live = [d for d in rows if d["status"] != "superseded"]
    return {"total": len(live), "approved": sum(d["status"] == "approved" for d in live), "awaiting_client": sum(d["status"] in ("submitted", "under_review") for d in live),
            "changes_requested": sum(d["status"] == "changes_requested" for d in live), "in_preparation": sum(d["status"] in ("preparing", "ready") for d in live), "revisions": sum(d["revision_count"] for d in live)}
