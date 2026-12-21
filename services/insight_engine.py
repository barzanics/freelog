"""Insights for a freelancer: where the time went, when you work best, how good your estimates are, what an hour really earns you, how concentrated your income is - and a short list of
plain-language findings, each with the numbers behind it. Everything is computed from your records for a period (7 / 30 / 90 days) and compared with the period before it."""
from __future__ import annotations

import datetime as dt
import statistics
from typing import Any, Dict, List, Optional, Tuple

from ..core.database import Database
from ..core.models import Client, Project
from ..core.persian import now_utc, to_tehran, tr
from . import day_analysis as da, project_health as ph


def _range(now: dt.datetime, days: int) -> Tuple[dt.datetime, dt.datetime, dt.datetime]:
    today = to_tehran(now).date()
    hi = da.day_bounds(today)[1]
    lo = da.day_bounds(today - dt.timedelta(days=days - 1))[0]
    return lo, hi, da.day_bounds(today - dt.timedelta(days=2 * days - 1))[0]


def _entries(db: Database, lo: dt.datetime, hi: dt.datetime):
    return db.conn.execute("SELECT start_utc, end_utc, duration_sec, project_id, billable FROM entries WHERE status='done' AND duration_sec>0 AND start_utc>=? AND start_utc<?", (lo.isoformat(), hi.isoformat())).fetchall()


def _hours_by(rows, key) -> Dict[Any, float]:
    out: Dict[Any, float] = {}
    for r in rows:
        out[key(r)] = out.get(key(r), 0.0) + r["duration_sec"] / 3600.0
    return out


def _spread_by_hour(rows) -> List[float]:
    """Hours of work per hour of the day (Tehran time), an entry spread over the hours it covers."""
    hours = [0.0] * 24
    for r in rows:
        a = dt.datetime.fromisoformat(r["start_utc"]); b = dt.datetime.fromisoformat(r["end_utc"]) if r["end_utc"] else a + dt.timedelta(seconds=r["duration_sec"])
        cur, guard = to_tehran(a), 0
        end = to_tehran(b)
        while cur < end and guard < 48:
            nxt = min(end, cur.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1))
            hours[cur.hour] += (nxt - cur).total_seconds() / 3600.0; cur = nxt; guard += 1
    return [round(h, 2) for h in hours]


def _delta(cur: float, prev: float) -> Optional[float]:
    return None if not prev else round(100.0 * (cur - prev) / prev, 1)


def overview(db: Database, days: int = 30, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now or now_utc()
    lo, hi, plo = _range(now, days)
    cur, prev = _entries(db, lo, hi), _entries(db, plo, lo)
    projects = {p.id: p for p in db.all(Project)}
    rate = {pid: ph._rate(db, p) for pid, p in projects.items()}
    clients = {c.id: c.name for c in db.all(Client)}
    tracked = sum(r["duration_sec"] for r in cur) / 3600.0
    ptracked = sum(r["duration_sec"] for r in prev) / 3600.0
    bill = sum(r["duration_sec"] for r in cur if r["billable"]) / 3600.0
    earn = lambda rows: sum(r["duration_sec"] / 3600.0 * rate.get(r["project_id"], 0.0) for r in rows if r["billable"] and r["project_id"])
    earned, pearned = earn(cur), earn(prev)
    days_worked = len({to_tehran(dt.datetime.fromisoformat(r["start_utc"])).date() for r in cur})
    by_proj = sorted(_hours_by(cur, lambda r: r["project_id"]).items(), key=lambda kv: -kv[1])
    plist = [{"project_id": pid, "name": projects[pid].name if pid in projects else tr("بدون پروژه", "No project"), "hours": round(h, 1), "pct": round(100 * h / tracked, 1) if tracked else 0.0,
              "earned": round(h * rate.get(pid, 0.0), 2) if pid else 0.0} for pid, h in by_proj]
    if len(plist) > 6:
        rest = plist[6:]; plist = plist[:6] + [{"project_id": None, "name": tr("سایر", "Other"), "hours": round(sum(x["hours"] for x in rest), 1), "pct": round(sum(x["pct"] for x in rest), 1), "earned": round(sum(x["earned"] for x in rest), 2)}]
    wd = [0.0] * 7
    for r in cur:
        wd[(to_tehran(dt.datetime.fromisoformat(r["start_utc"])).weekday() + 2) % 7] += r["duration_sec"] / 3600.0
    hod = _spread_by_hour(cur)
    best3 = max(range(22), key=lambda h: sum(hod[h:h + 3])) if tracked else None
    # tasks: completed, on time, estimate accuracy
    tasks = db.conn.execute("SELECT project_id, due_utc, completed_at, estimated_min, duration_sec FROM entries WHERE parent_id IS NULL AND column='done' AND completed_at>=? AND completed_at<?", (lo.isoformat(), hi.isoformat())).fetchall()
    ptasks = db.conn.execute("SELECT COUNT(*) FROM entries WHERE parent_id IS NULL AND column='done' AND completed_at>=? AND completed_at<?", (plo.isoformat(), lo.isoformat())).fetchone()[0]
    due = [t for t in tasks if t["due_utc"]]
    on_time = [t for t in due if dt.datetime.fromisoformat(t["completed_at"]) <= dt.datetime.fromisoformat(t["due_utc"]) + dt.timedelta(hours=12)]
    est = [(t, t["duration_sec"] / 60.0 / t["estimated_min"]) for t in tasks if (t["estimated_min"] or 0) > 0 and (t["duration_sec"] or 0) > 0]
    ratios = [r for _t, r in est]
    per_proj: Dict[str, List[float]] = {}
    for t, r in est:
        per_proj.setdefault(t["project_id"] or "", []).append(r)
    worst = sorted(({"name": projects[pid].name if pid in projects else tr("بدون پروژه", "No project"), "ratio": round(statistics.mean(v), 2), "n": len(v)} for pid, v in per_proj.items()), key=lambda x: -x["ratio"])[:4]
    weekly = []
    today = to_tehran(now).date(); wstart = today - dt.timedelta(days=(today.weekday() + 2) % 7)
    for k in range(7, -1, -1):
        a, b = wstart - dt.timedelta(days=7 * k), wstart - dt.timedelta(days=7 * k - 7)
        wlo, whi = da.day_bounds(a)[0], da.day_bounds(b)[0]
        d = db.conn.execute("SELECT COUNT(*) FROM entries WHERE parent_id IS NULL AND column='done' AND completed_at>=? AND completed_at<?", (wlo.isoformat(), whi.isoformat())).fetchone()[0]
        h = sum(r["duration_sec"] for r in _entries(db, wlo, whi)) / 3600.0
        weekly.append({"week_start": a, "done": d, "hours": round(h, 1)})
    # clients
    cl_earn: Dict[str, float] = {}
    for r in cur:
        p = projects.get(r["project_id"] or "")
        if p and r["billable"]:
            name = clients.get(p.client_id or "", tr("بدون کلاینت", "No client")); cl_earn[name] = cl_earn.get(name, 0.0) + r["duration_sec"] / 3600.0 * rate.get(p.id, 0.0)
    cl = sorted(({"name": k, "earned": round(v, 2), "pct": round(100 * v / earned, 1) if earned else 0.0} for k, v in cl_earn.items()), key=lambda x: -x["earned"])
    long_days = sum(1 for d in {to_tehran(dt.datetime.fromisoformat(r["start_utc"])).date() for r in cur}
                    if sum(x["duration_sec"] for x in cur if to_tehran(dt.datetime.fromisoformat(x["start_utc"])).date() == d) / 3600.0 > 10)
    idle = [p.name for p in projects.values() if p.status.value in ("active", "planning") and p.id not in {r["project_id"] for r in _entries(db, hi - dt.timedelta(days=14), hi)}]
    nominal = statistics.mean([r for pid, r in rate.items() if r and projects[pid].status.value in ("active", "planning")] or [0.0])
    out = {"days": days, "tracked_h": round(tracked, 1), "billable_h": round(bill, 1), "billable_pct": round(100 * bill / tracked, 1) if tracked else 0.0, "earned": round(earned, 2), "worked_days": days_worked,
           "avg_per_worked_day": round(tracked / days_worked, 1) if days_worked else 0.0, "tasks_done": len(tasks), "on_time_rate": round(100 * len(on_time) / len(due), 1) if len(due) >= 3 else None,
           "deltas": {"tracked": _delta(tracked, ptracked), "earned": _delta(earned, pearned), "tasks": _delta(len(tasks), ptasks)}, "by_project": plist, "weekday_h": [round(x, 1) for x in wd], "hour_h": hod,
           "best_window": (best3, best3 + 3, round(sum(hod[best3:best3 + 3]), 1)) if best3 is not None else None, "estimate": {"n": len(ratios), "mean_ratio": round(statistics.mean(ratios), 2) if ratios else None,
           "median_ratio": round(statistics.median(ratios), 2) if ratios else None, "worst": worst}, "weekly": weekly, "clients": cl, "long_days": long_days, "idle_projects": idle,
           "effective_rate": round(earned / tracked, 2) if tracked else 0.0, "nominal_rate": round(nominal, 2)}
    out["findings"] = findings(out)
    return out


def findings(o: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Plain-language conclusions, most important first. Each has a severity (warn / info / good) and the numbers it rests on."""
    f: List[Dict[str, Any]] = []
    add = lambda sev, key, text: f.append({"severity": sev, "key": key, "text": text})
    if o["tracked_h"] == 0:
        return [{"severity": "info", "key": "empty", "text": tr("در این بازه زمانی ثبت نشده؛ تایمر را روشن کن تا بینش‌ها ساخته شوند.", "Nothing tracked in this period — start the timer and insights will appear.")}]
    est = o["estimate"]
    if est["n"] >= 3 and est["mean_ratio"] and est["mean_ratio"] >= 1.25:
        pct = round((est["mean_ratio"] - 1) * 100)
        add("warn", "underestimate", tr(f"برآوردهایت به‌طور میانگین {pct}٪ کمتر از واقعیت است ({est['n']} تسک). در پیشنهاد قیمت و ددلاین {pct}٪ حاشیه‌ی اطمینان اضافه کن.", f"You underestimate by {pct}% on average ({est['n']} tasks). Add a {pct}% buffer to quotes and deadlines."))
    elif est["n"] >= 3 and est["mean_ratio"] and est["mean_ratio"] <= 0.75:
        add("info", "overestimate", tr(f"برآوردهایت حدود {round((1 - est['mean_ratio']) * 100)}٪ بیشتر از زمان واقعی است؛ می‌توانی دقیق‌تر قیمت بدهی.", f"Your estimates run about {round((1 - est['mean_ratio']) * 100)}% above the real time — you can quote tighter."))
    top = o["by_project"][0] if o["by_project"] else None
    if top and top["pct"] >= 50 and top["project_id"]:
        add("info", "focus", tr(f"{top['pct']:.0f}٪ از وقتت ({top['hours']} ساعت) صرف «{top['name']}» شد. اگر برنامه‌ی تو نبود، بقیه‌ی پروژه‌ها را بررسی کن.", f"{top['pct']:.0f}% of your time ({top['hours']} h) went to “{top['name']}”. If that was not the plan, check the other projects."))
    if o["clients"] and o["clients"][0]["pct"] >= 60 and len(o["clients"]) >= 1 and o["earned"]:
        add("warn", "concentration", tr(f"{o['clients'][0]['pct']:.0f}٪ درآمدت از یک کلاینت («{o['clients'][0]['name']}») می‌آید؛ اگر قطع شود، درآمد به‌شدت می‌افتد. دنبال یک کلاینت دوم باش.", f"{o['clients'][0]['pct']:.0f}% of your income comes from one client (“{o['clients'][0]['name']}”) — losing it would hurt. Look for a second one."))
    if o["effective_rate"] and o["nominal_rate"] and o["effective_rate"] < 0.7 * o["nominal_rate"] and o["billable_pct"] < 80:
        add("warn", "rate", tr(f"هر ساعت کارِ ثبت‌شده فقط {o['effective_rate']:,.0f} درآمد دارد (نرخ‌های تو ≈ {o['nominal_rate']:,.0f}): {o['tracked_h'] - o['billable_h']:.0f} ساعت غیرقابل‌صورتحساب بوده. جلسه‌ها و کار اداری را بررسی کن.",
                                          f"An hour tracked earns only {o['effective_rate']:,.0f} (your rates ≈ {o['nominal_rate']:,.0f}): {o['tracked_h'] - o['billable_h']:.0f} h were non-billable. Review meetings and admin work."))
    if o["on_time_rate"] is not None and o["on_time_rate"] < 70:
        add("warn", "ontime", tr(f"فقط {o['on_time_rate']:.0f}٪ از تسک‌ها تا موعدشان تمام شده‌اند. تعداد کارهای هر روز را کم کن یا موعدها را واقع‌بینانه‌تر بگذار.", f"Only {o['on_time_rate']:.0f}% of tasks finish by their due date. Plan fewer tasks per day or set more realistic dates."))
    if o["long_days"] >= 2:
        add("warn", "burnout", tr(f"{o['long_days']} روز بیش از ۱۰ ساعت کار کرده‌ای؛ این الگو خستگی و افت کیفیت می‌آورد.", f"{o['long_days']} days above 10 hours — that pattern leads to fatigue and mistakes."))
    fri = o["weekday_h"][6]
    if o["tracked_h"] and fri / o["tracked_h"] >= 0.15:
        add("info", "weekend", tr(f"{100 * fri / o['tracked_h']:.0f}٪ از ساعت‌هایت جمعه بوده؛ استراحت را هم برنامه‌ریزی کن.", f"{100 * fri / o['tracked_h']:.0f}% of your hours were on Friday — schedule rest too."))
    if o["best_window"]:
        a, b, h = o["best_window"]
        add("good", "rhythm", tr(f"بهترین بازه‌ی کاری تو ساعت {a:02d} تا {b:02d} است ({h} ساعت). کارهای سخت را همین‌جا بگذار و جلسه و کار اداری را به ساعت‌های دیگر ببر.", f"Your best window is {a:02d}:00–{b:02d}:00 ({h} h). Put the hard work there and move meetings and admin elsewhere."))
    if o["idle_projects"]:
        add("info", "idle", tr(f"روی این پروژه‌های فعال ۱۴ روز است کاری ثبت نشده: {'، '.join(o['idle_projects'][:3])}.", f"No work in 14 days on these active projects: {', '.join(o['idle_projects'][:3])}."))
    d = o["deltas"]["tracked"]
    if d is not None and d >= 15:
        add("good", "up", tr(f"زمان ثبت‌شده‌ات نسبت به دوره‌ی قبل {d:.0f}٪ بیشتر شده.", f"Tracked time is up {d:.0f}% on the previous period."))
    order = {"warn": 0, "good": 1, "info": 2}
    return sorted(f, key=lambda x: order[x["severity"]])[:7]
