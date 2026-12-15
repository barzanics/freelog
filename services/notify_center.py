"""Notification centre: smart alerts built from your real state, a history you can act on, snooze, quiet hours, do-not-disturb, and escalation for things that stay undone.

``scan`` lists what deserves an alert right now (task due within the hour, overdue tasks - repeated with growing patience, clients you are waiting for, red projects, budget thresholds, overdue approvals, an
overbooked week, a morning digest, an evening wrap-up). ``deliver`` stores new ones (each key only once, repeats only when due) and returns the ones that may pop up now - quiet hours and mute hold
them back (they stay in the inbox), except ``critical``."""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import is_gregorian, now_utc, to_tehran
from . import deliverable_center as dc, nudges, radar, triage as tg

SEVERITY = ("info", "warn", "high", "critical")
QUIET_DEFAULT = {"enabled": True, "start": "22:00", "end": "07:00"}
MAX_INBOX = 300


def _t(fa_friendly: str, fa_polite: str, en: str, db: Database, **kw: Any) -> str:
    tone = db.get_setting("notify_tone", "friendly")
    addr = db.get_setting("notify_address", "پسر")
    if is_gregorian():
        return en.format(**kw)
    return (fa_polite if tone == "polite" else fa_friendly).format(addr=addr, **kw).replace("  ", " ").strip()


def quiet_settings(db: Database) -> Dict[str, Any]:
    return {**QUIET_DEFAULT, **db.get_setting("quiet_hours", {})}


def set_quiet(db: Database, enabled: bool, start: str = "22:00", end: str = "07:00") -> Dict[str, Any]:
    for v in (start, end):
        h, m = (int(x) for x in v.split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError("Time must be HH:MM")
    db.set_setting("quiet_hours", {"enabled": bool(enabled), "start": start, "end": end})
    return quiet_settings(db)


def in_quiet(db: Database, now: dt.datetime) -> bool:
    q = quiet_settings(db)
    if not q["enabled"]:
        return False
    t = to_tehran(now).time()
    a, b = (dt.time(*map(int, q[k].split(":"))) for k in ("start", "end"))
    return (a <= t or t < b) if a > b else (a <= t < b)


def scan(db: Database, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Every alert that currently applies: {'key','kind','severity','title','text','entry_id','project_id','action','repeat_hours','max_repeats'}."""
    now = now or now_utc()
    local = to_tehran(now); day = local.date().isoformat(); out: List[Dict[str, Any]] = []

    def add(key, kind, sev, title, text, entry_id=None, project_id=None, action="", repeat=0, max_rep=0):
        out.append({"key": key, "kind": kind, "severity": sev, "title": title, "text": text, "entry_id": entry_id, "project_id": project_id, "action": action, "repeat_hours": repeat, "max_repeats": max_rep})
    t = tg.triage(db, now)
    for b in ("today", "soon", "overdue"):
        for r in t["buckets"][b]:
            if r["due"] and now < r["due"] <= now + dt.timedelta(minutes=60):
                add(f"due1h:{r['id']}", "due_soon", "high", _t("⏰ یه ساعت مونده!", "⏰ یک ساعت تا موعد", "⏰ Due within the hour", db),
                    _t("{addr}، «{t}» تا یک ساعت دیگه موعدشه.", "موعد «{t}» تا یک ساعت دیگر است.", "“{t}” is due within the hour.", db, t=r["title"]), r["id"], r["project_id"], f"task:{r['id']}")
    for r in t["buckets"]["overdue"]:
        late = r["late_days"]
        add(f"overdue:{r['id']}", "overdue", "high" if late >= 3 else "warn", _t("⚠️ عقب افتاده", "⚠️ تسک عقب‌افتاده", "⚠️ Overdue", db),
            _t("«{t}» {n} روزه عقب افتاده، یه کاریش بکنیم {addr}؟ (انجام / جابه‌جایی)", "«{t}» {n} روز از موعدش گذشته است.", "“{t}” is {n} day(s) late — finish it or move it.", db, t=r["title"], n=late),
            r["id"], r["project_id"], f"task:{r['id']}", repeat=6 if late < 3 else 12, max_rep=4)
    for r in t["buckets"]["blocked"]:
        if r["late_days"] >= 3 and r["blocked_by"] == "client":
            add(f"clientwait:{r['id']}", "client_wait", "warn", _t("⏳ منتظر کلاینت", "⏳ انتظار برای کلاینت", "⏳ Waiting on the client", db),
                _t("«{t}» {n} روزه منتظر کلاینته. وقتشه یه پیام بدی {addr}.", "«{t}» {n} روز است در انتظار کلاینت است.", "“{t}” has waited {n} days for the client — send a nudge.", db, t=r["title"], n=r["late_days"]),
                r["id"], r["project_id"], f"project:{r['project_id']}", repeat=48, max_rep=3)
    if local.hour >= 8 and (t["counts"]["today"] + t["counts"]["overdue"]):
        add(f"today:{day}", "digest", "info", _t("☀️ برنامه‌ی امروز", "☀️ برنامه‌ی امروز", "☀️ Today", db),
            _t("امروز {a} تسک موعدش میرسه و {b} تا عقب‌افتاده داری. بزن بریم {addr}!", "امروز {a} تسک موعد دارد و {b} تسک عقب‌افتاده است.", "{a} due today, {b} overdue.", db, a=t["counts"]["today"], b=t["counts"]["overdue"]), action="page:triage")
    done_today = [r for r in t["done"] if r["completed_at"] and to_tehran(r["completed_at"]).date() == local.date()]
    if local.hour >= 18 and done_today:
        add(f"wrap:{day}", "wrap", "info", _t("🌙 جمع‌بندی امروز", "🌙 جمع‌بندی امروز", "🌙 Wrap-up", db),
            _t("امروز {n} تسک تموم کردی، دمت گرم {addr}! 👏", "امروز {n} تسک را به پایان رساندید.", "You finished {n} task(s) today. Well done!", db, n=len(done_today)), action="page:triage")
    for c in radar.cards(db, now):
        if c["status"] == "red":
            add(f"projred:{c['id']}:{day}", "project_red", "high", _t("🚨 پروژه در خطره", "🚨 پروژه در وضعیت بحرانی", "🚨 Project at risk", db),
                _t("«{p}» وضعیتش قرمزه ({s}/100): {why}", "وضعیت «{p}» بحرانی است ({s}/100): {why}", "“{p}” is critical ({s}/100): {why}", db, p=c["name"], s=c["score"], why=c["drivers"][0]["detail"] if c["drivers"] else ""), project_id=c["id"], action=f"project:{c['id']}")
        pct = c["budget_pct"]
        for thr in (75, 90, 100):
            if pct is not None and pct >= thr:
                add(f"budget:{c['id']}:{thr}", "budget", "critical" if thr >= 100 else "warn", _t("💰 هشدار بودجه", "💰 هشدار بودجه", "💰 Budget alert", db),
                    _t("از بودجه‌ی «{p}» {x}٪ مصرف شده.", "{x}٪ از بودجه‌ی «{p}» مصرف شده است.", "{x}% of the budget of “{p}” is used.", db, p=c["name"], x=thr), project_id=c["id"], action=f"project:{c['id']}")
    for d in dc.overdue_reviews(db, now):
        add(f"review:{d['id']}", "review", "warn", _t("📨 بازبینی معوق", "📨 بازبینی معوق", "📨 Review overdue", db),
            _t("کلاینت هنوز «{t}» رو بازبینی نکرده ({n} روز). یه یادآوری بفرست.", "بازبینی «{t}» {n} روز معوق است.", "“{t}” has been waiting for review {n} days.", db, t=d["title"], n=d["days_overdue"]), project_id=d["project_id"], action=f"project:{d['project_id']}", repeat=72, max_rep=3)
    cap = radar.capacity(db, now)
    if cap["weeks"] and cap["weeks"][0]["over"]:
        w0 = cap["weeks"][0]
        add(f"overbooked:{w0['week_start']}", "capacity", "warn", _t("📚 هفته‌ات پره", "📚 هفته‌ی پربار", "📚 Overbooked week", db),
            _t("این هفته {h} ساعت کار چیدی ولی ظرفیتت {c} ساعته. بعضی‌ها رو جابه‌جا کن.", "برنامه‌ی این هفته {h} ساعت است و ظرفیت {c} ساعت.", "This week holds {h} h of work for a {c} h capacity.", db, h=round(w0["hours"]), c=round(w0["capacity"])), action="page:radar")
    return out


def deliver(db: Database, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Store new / repeating alerts; return the ones allowed to pop up right now (quiet hours and mute hold them in the inbox, except 'critical')."""
    now = now or now_utc()
    st = Store(db)
    hold = in_quiet(db, now) or nudges.is_muted(db, now)
    popups: List[Dict[str, Any]] = []
    for c in scan(db, now):
        prev = st.rows("notifications", "key=?", (c["key"],), "created_at DESC", 1)
        fire = False
        if not prev:
            row = st.add("notifications", key=c["key"], kind=c["kind"], severity=c["severity"], title=c["title"], text=c["text"], project_id=c["project_id"], entry_id=c["entry_id"], action=c["action"], created_at=now.isoformat())
            fire = True
        else:
            row = prev[0]
            last = dt.datetime.fromisoformat(row["shown_at"] or row["created_at"])
            if not row["dismissed_at"] and not row["read_at"] and c["repeat_hours"] and row["repeat_count"] < c["max_repeats"] and now >= last + dt.timedelta(hours=c["repeat_hours"]):
                row = st.update("notifications", row["id"], repeat_count=row["repeat_count"] + 1, text=c["text"], severity=c["severity"]); fire = True
        if fire and (not hold or c["severity"] == "critical"):
            popups.append(st.update("notifications", row["id"], shown_at=now.isoformat()))
    for r in st.rows("notifications", "snoozed_until IS NOT NULL AND dismissed_at IS NULL"):
        if dt.datetime.fromisoformat(r["snoozed_until"]) <= now and not hold:
            popups.append(st.update("notifications", r["id"], snoozed_until=None, shown_at=now.isoformat(), read_at=None))
    keep = st.rows("notifications", "", (), "created_at DESC", MAX_INBOX + 50)
    for old in keep[MAX_INBOX:]:
        st.delete("notifications", old["id"])
    return popups


def inbox(db: Database, include_dismissed: bool = False, limit: int = 100) -> List[Dict[str, Any]]:
    rows = Store(db).rows("notifications", "" if include_dismissed else "dismissed_at IS NULL", (), "created_at DESC", limit)
    order = {s: i for i, s in enumerate(reversed(SEVERITY))}
    return sorted(rows, key=lambda r: (r["read_at"] is not None, order.get(r["severity"], 9), r["created_at"]), reverse=False)


def unread_count(db: Database) -> int:
    return db.conn.execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL AND dismissed_at IS NULL").fetchone()[0]


def mark_read(db: Database, nid: str, now: Optional[dt.datetime] = None) -> None:
    Store(db).update("notifications", nid, read_at=(now or now_utc()).isoformat())


def mark_all_read(db: Database, now: Optional[dt.datetime] = None) -> int:
    t = (now or now_utc()).isoformat()
    with db.transaction() as c:
        return c.execute("UPDATE notifications SET read_at=? WHERE read_at IS NULL AND dismissed_at IS NULL", (t,)).rowcount


def dismiss(db: Database, nid: str, now: Optional[dt.datetime] = None) -> None:
    Store(db).update("notifications", nid, dismissed_at=(now or now_utc()).isoformat(), read_at=(now or now_utc()).isoformat())


def snooze(db: Database, nid: str, minutes: int, now: Optional[dt.datetime] = None) -> None:
    if minutes <= 0:
        raise ValueError("Snooze needs a positive duration")
    now = now or now_utc()
    Store(db).update("notifications", nid, snoozed_until=(now + dt.timedelta(minutes=minutes)).isoformat(), read_at=now.isoformat())
