"""Client Communication Assistant: context-aware draft messages (14 kinds x 7 tones x English / Persian), a communication log with *honest* statuses, "should I send an update?" suggestions that
never spam, and the Upwork workflow (manual, no scraping). Everything a draft says comes from your records; what is missing is reported in ``missing`` instead of being invented."""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.models import Client, Project
from ..core.persian import now_utc
from ..reports import locale_us as us
from . import client_ops as ops, deliverable_center as dc, project_health as ph, scope as sc

KINDS = ("daily", "weekly", "progress", "delivery", "approval_request", "clarification", "blocker", "deadline_change", "scope_change", "budget_warning", "meeting_followup", "thank_you", "completion", "maintenance")
TONES = ("professional", "friendly", "concise", "detailed", "diplomatic", "technical", "executive")
FLOW = {"drafted": {"approved"}, "approved": {"copied", "manually_sent", "delivered"}, "copied": {"manually_sent", "delivered"}, "manually_sent": set(), "delivered": set()}
GREET = {"en": {"professional": ("Hello {n},", "Best regards,"), "friendly": ("Hi {n}!", "Thanks, and have a great day!"), "concise": ("Hi {n},", "Thanks,"),
                "detailed": ("Hello {n},", "Please tell me if you would like more detail on any item.\n\nKind regards,"), "diplomatic": ("Dear {n},", "Thank you for your time and collaboration.\n\nWarm regards,"),
                "technical": ("Hi {n},", "Regards,"), "executive": ("Hello {n},", "Regards,")},
         "fa": {"professional": ("سلام {n}،", "با احترام،"), "friendly": ("سلام {n} عزیز!", "ممنون و روز خوبی داشته باشید!"), "concise": ("سلام {n}،", "ممنون،"),
                "detailed": ("سلام {n}،", "اگر درباره‌ی هر مورد جزئیات بیشتری لازم است بفرمایید.\n\nبا احترام،"), "diplomatic": ("{n} گرامی،", "از وقت و همکاری شما سپاسگزارم.\n\nبا احترام،"),
                "technical": ("سلام {n}،", "با تشکر،"), "executive": ("سلام {n}،", "با احترام،")}}
T = {"en": {"update": "Progress update — {p}", "done": "Completed", "doing": "In progress", "next": "Coming next", "wait": "Waiting on you", "pct": "The project is {x:.0f}% complete and {s}.", "ready": "ready for your review",
            "ask_review": "Could you please review it by {d}?", "none": ""},
     "fa": {"update": "گزارش پیشرفت — {p}", "done": "انجام‌شده", "doing": "در حال انجام", "next": "مرحله‌ی بعد", "wait": "منتظر شما", "pct": "پروژه {x:.0f}٪ پیش رفته و {s}.", "ready": "برای بازبینی آماده است",
            "ask_review": "لطفاً تا {d} بازبینی کنید.", "none": ""}}
STATUS = {"en": {"on_track": "on track", "at_risk": "at risk", "off_track": "behind schedule"}, "fa": {"on_track": "طبق برنامه است", "at_risk": "در معرض خطر است", "off_track": "عقب‌تر از برنامه است"}}


class CommError(ValueError):
    """Illegal communication operation (message is user-facing)."""


def business_days_between(a: dt.date, b: dt.date) -> int:
    n, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        n += 1 if us.is_business_day(d) else 0
    return n


def context(db: Database, pid: str, now: Optional[dt.datetime] = None, days: int = 7) -> Dict[str, Any]:
    """Everything a message may mention, gathered from the records (nothing typed in twice)."""
    now = now or now_utc()
    st = Store(db)
    p = db.get(Project, pid)
    if p is None:
        raise KeyError(pid)
    cl = st.get("clients", p.client_id) if p.client_id else {}
    tasks = ph.project_tasks(db, pid)
    cut = now - dt.timedelta(days=days)
    done = [t for t in tasks if not t.parent_id and ph.is_done(t) and t.completed_at and t.completed_at >= cut]
    doing = [t for t in tasks if not t.parent_id and not ph.is_done(t) and t.column in ("in_progress", "review")]
    nxt = sorted((t for t in tasks if not t.parent_id and not ph.is_done(t) and t.column == "backlog"), key=lambda t: (t.priority, t.rank))[:4]
    blk = ph.blockers(db, pid, 2, now)
    ms = [m for m in st.rows("milestones", "project_id=? AND completed=0 AND due IS NOT NULL", (pid,), "due")]
    last_meet = st.rows("meetings", "project_id=? OR (project_id IS NULL AND client_id=?)", (pid, p.client_id), "at DESC", 1)
    prog = ph.weighted_progress(db, pid)
    return {"project": p, "client": cl or {}, "name": (cl or {}).get("contact_name") or (cl or {}).get("name") or "", "done": done, "doing": doing, "next": nxt,
            "client_blockers": [b for b in blk if b["by"] == "client"], "internal_blockers": [b for b in blk if b["by"] != "client"], "health": ph.health(db, pid, now), "progress": prog["pct"],
            "budget": ph.budget_status(db, pid), "forecast": ph.forecast(db, pid, now), "promises": ops.promises(db, (cl or {}).get("id"), "open") if cl else [], "deliverables": dc.summary(db, pid),
            "awaiting": [d for d in st.rows("deliverables", "project_id=? AND visible=1 AND status IN ('submitted','under_review','pending')", (pid,))], "next_milestone": ms[0] if ms else None,
            "meeting": last_meet[0] if last_meet else None, "now": now, "hours": round(sum(t.duration_sec for t in done) / 3600, 1)}


def _bul(items: List[str]) -> str:
    return "\n".join(f"• {i}" for i in items)


def compose(db: Database, pid: str, kind: str = "weekly", tone: str = "professional", lang: str = "en", now: Optional[dt.datetime] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{'subject', 'body', 'sources', 'missing'}. Deterministic and fact-based; empty sections are omitted and reported as missing instead of invented."""
    if kind not in KINDS or tone not in TONES or lang not in ("en", "fa"):
        raise CommError("Unknown message kind, tone or language")
    extra = extra or {}
    c = context(db, pid, now)
    t, g = T[lang], GREET[lang][tone]
    p, missing, sources = c["project"], [], []
    parts: List[str] = []
    wait = [f"{b['title']}" + (f" — {b['reason']}" if b["reason"] else "") for b in c["client_blockers"]]
    ask = (lambda s: s) if tone != "diplomatic" else (lambda s: ("When convenient, " + s[0].lower() + s[1:]) if lang == "en" else s)
    if kind in ("daily", "weekly", "progress"):
        if c["done"]:
            parts.append(t["done"] + ":\n" + _bul([x.title + (f" ({x.duration_sec / 3600:.1f} h)" if tone in ("detailed", "technical") and x.duration_sec else "") for x in c["done"][:6]])); sources += [{"type": "task", "id": x.id, "label": x.title} for x in c["done"][:6]]
        else:
            missing.append("No completed tasks found for the period")
        if c["doing"] and tone not in ("concise", "executive"):
            parts.append(t["doing"] + ":\n" + _bul([x.title for x in c["doing"][:4]])); sources += [{"type": "task", "id": x.id, "label": x.title} for x in c["doing"][:4]]
        if c["next"] and tone not in ("concise", "executive"):
            parts.append(t["next"] + ":\n" + _bul([x.title for x in c["next"]]))
        if c["progress"] or c["done"]:
            parts.insert(0, t["pct"].format(x=c["progress"], s=STATUS[lang][c["health"]["status"]]))
        if wait:
            parts.append(t["wait"] + ":\n" + _bul(wait)); sources += [{"type": "blocker", "id": b["id"], "label": b["title"]} for b in c["client_blockers"]]
        if c["next_milestone"] and tone in ("executive", "detailed"):
            parts.append(f"Next milestone: {c['next_milestone']['name']} ({us.fmt_date(dt.datetime.fromisoformat(c['next_milestone']['due']).date())})")
        if not c["health"]["status"] == "on_track":
            parts.append(c["health"]["reasons"][0]["text"])
        subject = t["update"].format(p=p.name)
    elif kind in ("delivery", "approval_request"):
        items = c["awaiting"] or []
        if not items:
            missing.append("No deliverable is submitted for review"); parts.append("")
        for d in items[:5]:
            sources.append({"type": "deliverable", "id": d["id"], "label": d["title"]})
            line = f"{d['title']} (v{d.get('version', 1)}) — {t['ready']}" + (f"\n{d['evidence'].splitlines()[0]}" if d.get("evidence") else "")
            parts.append(line + (("\n" + t["ask_review"].format(d=us.fmt_date(dt.date.fromisoformat(d["review_due"][:10])))) if d.get("review_due") else ""))
        subject = ("Ready for review — " if kind == "delivery" else "Approval needed — ") + p.name
    elif kind == "blocker":
        if not wait:
            missing.append("No blocker is waiting on the client")
        parts.append(ask("Could you please help us unblock the following so development can continue?") + "\n" + _bul(wait)); sources += [{"type": "blocker", "id": b["id"], "label": b["title"]} for b in c["client_blockers"]]
        subject = f"Input needed to continue — {p.name}"
    elif kind == "clarification":
        q = (extra.get("question") or "").strip()
        if not q:
            missing.append("Write the question to clarify")
        parts.append(ask("I would like to confirm one point before proceeding:") + f"\n{q}"); subject = f"Quick clarification — {p.name}"
    elif kind == "deadline_change":
        nd, why = extra.get("new_deadline"), (extra.get("reason") or "").strip()
        if not nd:
            missing.append("Enter the new date")
        parts.append(f"I need to adjust the expected delivery date to {nd or '[date]'}." + (f" Reason: {why}." if why else "")); subject = f"Timeline update — {p.name}"
    elif kind == "scope_change":
        rid = extra.get("request_id")
        if not rid:
            missing.append("Choose the change request"); parts.append("")
        else:
            parts.append(sc.message(db, rid, lang)); sources.append({"type": "change_request", "id": rid, "label": "change request"})
        subject = f"Scope confirmation — {p.name}"
    elif kind == "budget_warning":
        b = c["budget"]
        pct = max([x for x in (b["hours_pct"], b["amount_pct"]) if x is not None], default=None)
        if pct is None:
            missing.append("No budget is set for this project"); parts.append("")
        else:
            parts.append(f"A quick budget note: {pct:.0f}% of the agreed budget is now used ({b['hours_used']:.1f} h tracked)." + (" Let's agree how to proceed for the remaining work." if pct >= 90 else "")); sources.append({"type": "budget", "id": pid, "label": "budget"})
        subject = f"Budget update — {p.name}"
    elif kind == "meeting_followup":
        m = c["meeting"]
        if not m:
            missing.append("No meeting is logged"); parts.append("")
        else:
            parts.append("Thank you for the meeting. Summary:\n" + (m["summary"] or "—") + ("\nAction items:\n" + _bul([i.get("text", "") for i in m["action_items"]]) if m["action_items"] else "")); sources.append({"type": "meeting", "id": m["id"], "label": "meeting"})
        subject = f"Meeting follow-up — {p.name}"
    elif kind == "completion":
        d = c["deliverables"]
        parts.append(f"The project is complete. {d['approved']} of {d['total']} deliverables are approved." if d["total"] else "The project is complete."); subject = f"Project completed — {p.name}"
    elif kind == "maintenance":
        parts.append("To keep everything running smoothly, I recommend a short maintenance plan (updates, monitoring, small fixes). I would be glad to outline options and costs."); subject = f"Maintenance options — {p.name}"
    else:
        parts.append("Thank you for the great collaboration. I enjoyed working on this and I am happy to help with anything next."); subject = f"Thank you — {p.name}"
    if not c["name"]:
        missing.append("The client's contact name is not set")
    body = g[0].format(n=c["name"] or ("there" if lang == "en" else "")).replace("  ", " ") + "\n\n" + "\n\n".join(x for x in parts if x) + "\n\n" + g[1]
    return {"subject": subject, "body": body.strip(), "sources": sources, "missing": missing, "kind": kind, "tone": tone, "lang": lang}


# ------------------------------------------------------------------ the log (honest statuses)
def save_draft(db: Database, pid: str, draft: Dict[str, Any], followup_days: Optional[int] = None, now: Optional[dt.datetime] = None, promise_id: Optional[str] = None) -> Dict[str, Any]:
    now = now or now_utc()
    p = Store(db).get("projects", pid)
    return Store(db).add("communications", project_id=pid, client_id=(p or {}).get("client_id"), kind=draft["kind"], tone=draft["tone"], lang=draft["lang"], subject=draft["subject"], draft=draft["body"], status="drafted",
                         sources=draft.get("sources", []), related_promise_id=promise_id, followup_due=(now + dt.timedelta(days=followup_days)).isoformat() if followup_days else None, created_at=now.isoformat(), updated_at=now.isoformat())


def _move(db: Database, cid: str, to: str, **f: Any) -> Dict[str, Any]:
    st = Store(db)
    c = st.get("communications", cid)
    if c is None:
        raise KeyError(cid)
    if to not in FLOW[c["status"]]:
        raise CommError(f"Cannot move a '{c['status']}' message to '{to}'")
    return st.update("communications", cid, status=to, updated_at=now_utc().isoformat(), **f)


def approve(db: Database, cid: str, text: Optional[str] = None) -> Dict[str, Any]:
    c = Store(db).get("communications", cid)
    final = (text if text is not None else c["draft"]).strip() if c else ""
    if not final:
        raise CommError("An empty message cannot be approved")
    return _move(db, cid, "approved", approved=final)


def mark_copied(db: Database, cid: str) -> Dict[str, Any]:
    return _move(db, cid, "copied")                                   # copying is NOT sending


def mark_manually_sent(db: Database, cid: str, channel: str = "", external_ref: str = "", followup_days: Optional[int] = None, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    return _move(db, cid, "manually_sent", channel=channel[:60], external_ref=external_ref[:300], **({"followup_due": (now + dt.timedelta(days=followup_days)).isoformat()} if followup_days else {}))


def mark_delivered(db: Database, cid: str, channel: str, external_ref: str) -> Dict[str, Any]:
    if not channel.strip() or not external_ref.strip():
        raise CommError("'Delivered' needs the authorised channel and a delivery reference")
    return _move(db, cid, "delivered", channel=channel, external_ref=external_ref)


def history(db: Database, pid: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
    return Store(db).rows("communications", "project_id=?" if pid else "", (pid,) if pid else (), "created_at DESC", limit)


def due_followups(db: Database, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    now = now or now_utc()
    return [c for c in Store(db).rows("communications", "followup_due IS NOT NULL AND status IN ('manually_sent','delivered')", (), "followup_due") if dt.datetime.fromisoformat(c["followup_due"]) <= now]


# ------------------------------------------------------------------ should I send an update?
def suggestions(db: Database, now: Optional[dt.datetime] = None, blocker_days: int = 2) -> List[Dict[str, Any]]:
    """Per active project: nothing / weekly report / send now / follow up - with the evidence. Never suggests what was already drafted today or recently sent."""
    now = now or now_utc()
    today = now.date()
    out = []
    for p in db.all(Project):
        if p.status.value not in ("active", "planning"):
            continue
        hist = history(db, p.id, 30)
        recent = lambda kinds, hours: any(h["kind"] in kinds and dt.datetime.fromisoformat(h["created_at"]) > now - dt.timedelta(hours=hours) for h in hist)
        last_sent = next((dt.datetime.fromisoformat(h["updated_at"]) for h in hist if h["status"] in ("manually_sent", "delivered")), None)
        cands: List[Dict[str, Any]] = []
        cb = [b for b in ph.blockers(db, p.id, 1, now) if b["by"] == "client" and business_days_between(today - dt.timedelta(days=b["days"]), today) >= blocker_days]
        if cb and not recent(("blocker", "clarification"), 48):
            cands.append({"level": "follow_up", "kind": "blocker", "reason": f"{len(cb)} item(s) have waited on the client for {blocker_days}+ business days", "evidence": [b["title"] for b in cb]})
        od = dc.overdue_reviews(db, now)
        od = [d for d in od if d["project_id"] == p.id]
        if od and not recent(("approval_request",), 72):
            cands.append({"level": "follow_up", "kind": "approval_request", "reason": f"{len(od)} deliverable(s) are past their review date", "evidence": [d["title"] for d in od]})
        cp = [x for x in ops.promises(db, p.client_id, "open") if x.get("owner") == "client" and x["due"] and dt.datetime.fromisoformat(x["due"]) < now and (not x["project_id"] or x["project_id"] == p.id)] if p.client_id else []
        if cp and not recent(("clarification",), 72):
            cands.append({"level": "follow_up", "kind": "clarification", "reason": "The client has not delivered what they promised", "evidence": [x["text"] for x in cp]})
        ready = [d for d in Store(db).rows("deliverables", "project_id=? AND status='ready'", (p.id,))]
        if ready and not recent(("delivery",), 24):
            cands.append({"level": "now", "kind": "delivery", "reason": "A deliverable is ready to submit", "evidence": [d["title"] for d in ready]})
        b = ph.budget_status(db, p.id)
        if b["crossed"] and max(b["crossed"]) >= 90 and not recent(("budget_warning",), 24 * 7):
            cands.append({"level": "now", "kind": "budget_warning", "reason": f"{max(b['crossed'])}% of the budget is used", "evidence": [f"{b['hours_used']} h tracked"]})
        recent_ms = [c for c in ops.public_changes(db, p.id, now - dt.timedelta(days=2)) if c["text"].startswith("Milestone completed")]
        if recent_ms and not recent(("progress", "completion"), 48):
            cands.append({"level": "now", "kind": "progress", "reason": "A milestone was completed", "evidence": [c["text"] for c in recent_ms]})
        week_secs = Store(db).db.conn.execute("SELECT COALESCE(SUM(duration_sec),0) FROM entries WHERE project_id=? AND status='done' AND start_utc>=?", (p.id, (now - dt.timedelta(days=7)).isoformat())).fetchone()[0]
        if not cands and week_secs > 0 and (last_sent is None or (now - last_sent).days >= 7) and not recent(("weekly", "progress"), 24 * 3):
            cands.append({"level": "weekly", "kind": "weekly", "reason": "Work was done this week and the client has not heard from you in 7+ days", "evidence": [f"{week_secs / 3600:.1f} h tracked"]})
        order = {"now": 0, "follow_up": 1, "weekly": 2}
        cands.sort(key=lambda x: order[x["level"]])
        out.append({"project_id": p.id, "project": p.name, **(cands[0] if cands else {"level": "none", "kind": None, "reason": "No update needed right now", "evidence": []}), "more": len(cands) - 1 if cands else 0})
    return sorted(out, key=lambda x: {"now": 0, "follow_up": 1, "weekly": 2, "none": 3}[x["level"]])


# ------------------------------------------------------------------ Upwork (manual workflow, no scraping)
def set_upwork(db: Database, pid: str, **kw: Any) -> Dict[str, Any]:
    allowed = {"contract_ref", "client_profile_ref", "type", "rate", "weekly_limit_h", "milestone_budget", "status", "preferences", "payment_notes"}
    bad = set(kw) - allowed
    if bad:
        raise CommError(f"Unknown field(s): {sorted(bad)}")
    if "type" in kw and kw["type"] not in ("hourly", "fixed"):
        raise CommError("Contract type must be hourly or fixed")
    for k in ("rate", "weekly_limit_h", "milestone_budget"):
        if k in kw and float(kw[k]) < 0:
            raise CommError("Numbers must not be negative")
    st = Store(db)
    p = st.get("projects", pid)
    if p is None:
        raise KeyError(pid)
    rs = dict(p.get("report_settings") or {})
    up = {**rs.get("upwork", {}), **{k: (str(v)[:300] if isinstance(v, str) else v) for k, v in kw.items()}}
    st.update("projects", pid, report_settings={**rs, "upwork": up})
    return up


def upwork(db: Database, pid: str) -> Dict[str, Any]:
    return (Store(db).get("projects", pid) or {}).get("report_settings", {}).get("upwork", {}) or {}


def weekly_limit_status(db: Database, pid: str, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
    now = now or now_utc()
    lim = float(upwork(db, pid).get("weekly_limit_h") or 0)
    if not lim:
        return None
    lo, _hi = us.week_bounds(now.date())
    start = dt.datetime.combine(lo, dt.time(), tzinfo=dt.timezone.utc)
    used = db.conn.execute("SELECT COALESCE(SUM(duration_sec),0)/3600.0 FROM entries WHERE project_id=? AND status='done' AND start_utc>=?", (pid, start.isoformat())).fetchone()[0]
    return {"used": round(used, 2), "limit": lim, "remaining": round(max(0.0, lim - used), 2), "pct": round(100 * used / lim, 1), "over": used > lim}


def workflow(db: Database, pid: str) -> List[Dict[str, Any]]:
    """The 11 stages of a typical Upwork engagement, each marked from real records."""
    st = Store(db)
    p = st.get("projects", pid)
    if p is None:
        raise KeyError(pid)
    comms = history(db, pid, 200)
    sent = [c for c in comms if c["status"] in ("manually_sent", "delivered", "approved", "copied")]
    dels = st.rows("deliverables", "project_id=?", (pid,))
    ms = st.rows("milestones", "project_id=?", (pid,))
    base = (p.get("baseline") or {}).get("set_at")
    steps = [("onboarding", "Client onboarding", ops.onboarding_progress(db, p["client_id"])["done"] > 0 if p.get("client_id") else False), ("requirements", "Project requirements", bool((p.get("description") or "").strip())),
             ("scope", "Scope confirmation (baseline)", bool(base)), ("milestones", "Milestones defined", bool(ms)),
             ("updates", "Development updates sent", any(c["kind"] in ("daily", "weekly", "progress") for c in sent)), ("submission", "Deliverable submitted", any(d["status"] in ("submitted", "under_review", "approved", "changes_requested", "pending") for d in dels)),
             ("feedback", "Client feedback recorded", bool(st.rows("client_comments", "project_id=? AND kind='feedback'", (pid,), None, 1)) or any(d["feedback"] for d in dels)),
             ("revisions", "Revisions tracked", any(d["revision_count"] for d in dels)), ("milestone_done", "Milestone completed", any(m["completed"] for m in ms)),
             ("handover", "Final handover", p["status"] == "completed"), ("followup", "Follow-up / repeat work", any(c["kind"] in ("thank_you", "maintenance") for c in sent))]
    return [{"key": k, "label": lab, "done": bool(done)} for k, lab, done in steps]


def record_client_feedback(db: Database, pid: str, text: str, source: str = "upwork", now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Paste what the client wrote (e.g. from an Upwork message) so it becomes part of the project record."""
    if not text.strip():
        raise CommError("Paste the client's feedback")
    now = now or now_utc()
    st = Store(db)
    p = st.get("projects", pid)
    if p is None:
        raise KeyError(pid)
    row = st.add("client_comments", project_id=pid, at=now.isoformat(), author="client", text=f"[{source}] {text.strip()[:3000]}", kind="feedback")
    if p.get("client_id"):
        ops.touch_contact(db, p["client_id"], now)
    return row
