"""Universal search: one box that finds tasks, projects, clients, calendar events, messages, attachments, lists and pages - ranked, grouped, with filters you can type.

Operators (anywhere in the query):  @project   #tag   !overdue   !today   !done   !open   >page-or-command
Ranking: exact > starts-with > word-start > contains; open and recent items first; overdue / today get a boost. Everything is local; passwords are never searched."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.database import Database
from ..core.models import Project, TimeEntry
from ..core.persian import now_utc, to_tehran
from . import day_analysis as da, triage as tg

PAGES = {"dashboard": ("داشبورد", "Dashboard"), "triage": ("وضعیت تسک‌ها", "Task Triage"), "tasks": ("تسک‌ها", "Tasks"), "today": ("امروز", "Today"), "lists": ("لیست‌ها", "Lists"), "board": ("برد", "Board"),
         "catchup": ("عقب‌افتاده‌ها", "Catch-up"), "radar": ("رادار پروژه‌ها", "Project Radar"), "projects": ("پروژه‌ها", "Projects"), "pm": ("کنترل پروژه", "Project control"), "sprints": ("اسپرینت‌ها و گانت", "Sprints & Gantt"), "calendar": ("تقویم", "Calendar"),
         "planner": ("برنامه‌ریز", "Planner"), "matrix": ("ماتریس آیزنهاور", "Eisenhower matrix"), "habits": ("عادت‌ها", "Habits"), "routines": ("روتین‌ها", "Routines"), "goals": ("اهداف", "Goals"), "team": ("تیم", "Team"),
         "billing": ("صورتحساب", "Billing"), "reports": ("گزارش‌ها", "Reports"), "client_reports": ("گزارش و مشتری‌ها", "Client reports & clients"), "insights": ("بینش‌ها", "Insights"), "analytics": ("تحلیل عمیق", "Deep analytics"),
         "screenshots": ("اسکرین‌شات‌ها", "Screenshots"), "entries": ("ثبت‌ها", "Time entries"), "tools": ("ابزارها", "Tools"), "settings": ("تنظیمات", "Settings"), "vault": ("رمزها", "Passwords"), "notifications": ("اعلان‌ها", "Notifications"), "news": ("اخبار فناوری", "Tech News"), "about": ("درباره", "About")}
KIND_ORDER = ("page", "task", "project", "client", "event", "message", "attachment", "list")


def norm(s: str) -> str:
    """Case-insensitive, Persian-friendly: unify Arabic / Persian letters and drop digits' script differences."""
    s = (s or "").lower().replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه").replace("\u200c", " ")
    return s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def parse(q: str) -> Dict[str, Any]:
    """Split a query into free text and operators."""
    ops: Dict[str, Any] = {"project": None, "tags": [], "flags": set(), "page": None}
    words = []
    for w in (q or "").split():
        if w.startswith("@") and len(w) > 1:
            ops["project"] = norm(w[1:])
        elif w.startswith("#") and len(w) > 1:
            ops["tags"].append(norm(w[1:]))
        elif w.startswith("!") and len(w) > 1:
            ops["flags"].add(norm(w[1:]))
        elif w.startswith(">") and len(w) > 1:
            ops["page"] = norm(w[1:])
        else:
            words.append(w)
    return {"text": norm(" ".join(words)), **ops}


def score(text: str, hay: str) -> float:
    """0 = no match. Every word of ``text`` must occur; better when at the start of the title / of a word."""
    if not text:
        return 1.0
    h = norm(hay)
    total = 0.0
    for w in text.split():
        if w not in h:
            return 0.0
        i = h.index(w)
        total += 100 if h == w else 80 if i == 0 else 60 if re.search(r"(^|[\s\-_/])" + re.escape(w), h) else 30
    return total / len(text.split())


def search(db: Database, q: str, now: Optional[dt.datetime] = None, limit: int = 40, per_kind: int = 8) -> List[Dict[str, Any]]:
    """[{'kind', 'id', 'title', 'subtitle', 'score', 'target' (page key), 'meta'}] best first, at most ``per_kind`` per group."""
    now = now or now_utc()
    o = parse(q)
    out: List[Dict[str, Any]] = []
    names = {p.id: p.name for p in db.all(Project)}
    if o["page"] is not None or (o["text"] and not o["flags"] and not o["project"] and not o["tags"]):
        for k, (fa, en) in PAGES.items():
            sc = score(o["page"] if o["page"] is not None else o["text"], f"{fa} {en} {k}")
            if sc:
                out.append({"kind": "page", "id": k, "title": fa if True else en, "subtitle": en, "score": sc + (20 if o["page"] is not None else -15), "target": k, "meta": {}})
    if o["page"] is not None:
        return sorted(out, key=lambda r: -r["score"])[:limit]
    lo, hi = da.day_bounds(to_tehran(now).date())
    rows = db.conn.execute("SELECT * FROM entries WHERE source NOT IN ('auto','prompt','quick') AND status IN ('planned','done','running') ORDER BY created_at DESC LIMIT 4000").fetchall()
    for r in rows:
        e = TimeEntry.from_row(r)
        proj = names.get(e.project_id or "", "")
        open_ = e.status.value != "done" and e.column not in ("done", "cancelled")
        if o["project"] and o["project"] not in norm(proj):
            continue
        if o["tags"] and not all(any(t in norm(x) for x in e.tags) for t in o["tags"]):
            continue
        fl = o["flags"]
        if "done" in fl and open_ or "open" in fl and not open_:
            continue
        if "overdue" in fl and not (open_ and e.due_utc and e.due_utc < lo):
            continue
        if "today" in fl and not (open_ and e.due_utc and lo <= e.due_utc < hi):
            continue
        sc = score(o["text"], f"{e.title} {proj} {' '.join(e.tags)} {e.notes or ''} {e.description or ''}")
        if not sc:
            continue
        boost = (12 if open_ else -8) + (25 if open_ and e.due_utc and e.due_utc < lo else 12 if open_ and e.due_utc and lo <= e.due_utc < hi else 0)
        sub = " · ".join(x for x in (proj, ("⚠ " if open_ and e.due_utc and e.due_utc < lo else "") + (f"{to_tehran(e.due_utc):%m-%d}" if e.due_utc else ""), "✓" if not open_ else "") if x)
        out.append({"kind": "task", "id": e.id, "title": e.title, "subtitle": sub, "score": sc + boost, "target": "triage", "meta": {"open": open_, "project_id": e.project_id}})
    if not o["flags"] and not o["tags"]:
        for p in db.all(Project):
            sc = score(o["text"], f"{p.name} {p.code or ''} {p.description or ''}")
            if sc and (not o["project"] or o["project"] in norm(p.name)):
                out.append({"kind": "project", "id": p.id, "title": p.name, "subtitle": p.status.value, "score": sc + 8, "target": "radar", "meta": {}})
        from ..core.crm import Store
        st = Store(db)
        for c in st.rows("clients"):
            sc = score(o["text"], f"{c['name']} {c.get('company') or ''} {c.get('email') or ''}")
            if sc:
                out.append({"kind": "client", "id": c["id"], "title": c["name"], "subtitle": c.get("company") or c.get("email") or "", "score": sc + 4, "target": "client_reports", "meta": {}})
        for m in st.rows("communications", "", (), "created_at DESC", 300):
            sc = score(o["text"], f"{m['subject']} {m['draft']}")
            if sc:
                out.append({"kind": "message", "id": m["id"], "title": m["subject"] or m["kind"], "subtitle": m["status"], "score": sc - 5, "target": "client_reports", "meta": {}})
        for a in st.rows("attachments", "", (), "added_at DESC", 500):
            sc = score(o["text"], f"{a['name']} {a['note']}")
            if sc:
                out.append({"kind": "attachment", "id": a["id"], "title": a["name"], "subtitle": a["kind"], "score": sc - 3, "target": "triage", "meta": {"owner_id": a["owner_id"]}})
        for ev in st.rows("events", "", (), "start_utc DESC", 300):
            sc = score(o["text"], f"{ev['title']} {ev.get('location') or ''} {ev.get('notes') or ''}")
            if sc:
                out.append({"kind": "event", "id": ev["id"], "title": ev["title"], "subtitle": str(ev["start_utc"])[:16], "score": sc, "target": "calendar", "meta": {}})
        for l in st.rows("task_lists") if db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='task_lists'").fetchone() else []:
            sc = score(o["text"], l.get("name", ""))
            if sc:
                out.append({"kind": "list", "id": l["id"], "title": l["name"], "subtitle": "", "score": sc, "target": "lists", "meta": {}})
    out.sort(key=lambda r: (-r["score"], KIND_ORDER.index(r["kind"])))
    seen: Dict[str, int] = {}
    final = []
    for r in out:
        if seen.get(r["kind"], 0) < per_kind:
            seen[r["kind"]] = seen.get(r["kind"], 0) + 1; final.append(r)
    return final[:limit]


def recent(db: Database, now: Optional[dt.datetime] = None, n: int = 6) -> List[Dict[str, Any]]:
    """What to show before anything is typed: the most urgent open tasks and the main pages."""
    t = tg.triage(db, now or now_utc())
    rows = [r for b in ("overdue", "today", "soon") for r in t["buckets"][b]][:n]
    out = [{"kind": "task", "id": r["id"], "title": r["title"], "subtitle": r["project"], "score": r["severity"], "target": "triage", "meta": {"open": True, "project_id": r["project_id"]}} for r in rows]
    out += [{"kind": "page", "id": k, "title": PAGES[k][0], "subtitle": PAGES[k][1], "score": 0, "target": k, "meta": {}} for k in ("triage", "radar", "calendar", "dashboard")]
    return out
