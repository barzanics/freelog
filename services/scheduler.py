"""Report schedule: per project, "every Friday 16:00 (client time) make the weekly report draft". It creates DRAFTS - nothing is e-mailed unless you turned ``auto_send`` on for that
project (and even then the report is approved by that explicit choice). Idempotent: one report per period."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..core.crm import Store
from ..core.database import Database
from ..core.models import Project
from ..core.persian import now_utc
from ..reports import locale_us as us, service

DEFAULTS = {"enabled": False, "cadence": "weekly", "weekday": 4, "day": 1, "time": "16:00", "kind": "weekly", "recipients": [], "auto_send": False, "skip_weekends": True, "last_key": ""}


class ScheduleError(ValueError):
    """Invalid schedule (message is user-facing)."""


def get(db: Database, pid: str) -> Dict[str, Any]:
    p = Store(db).get("projects", pid)
    if p is None:
        raise KeyError(pid)
    return {**DEFAULTS, **(p.get("report_settings") or {})}


def set_schedule(db: Database, pid: str, **kw: Any) -> Dict[str, Any]:
    cur = get(db, pid)
    bad = set(kw) - set(DEFAULTS)
    if bad:
        raise ScheduleError(f"Unknown setting: {sorted(bad)}")
    cur.update(kw)
    if cur["cadence"] not in ("daily", "weekly", "biweekly", "monthly"):
        raise ScheduleError("Cadence must be daily, weekly, biweekly or monthly")
    if cur["kind"] not in ("daily", "weekly", "snapshot", "invoice"):
        raise ScheduleError("Scheduled reports can be daily, weekly, snapshot or invoice")
    if not 0 <= int(cur["weekday"]) <= 6 or not 1 <= int(cur["day"]) <= 31:
        raise ScheduleError("Invalid weekday / day")
    try:
        hh, mm = (int(x) for x in str(cur["time"]).split(":")); assert 0 <= hh < 24 and 0 <= mm < 60
    except (ValueError, AssertionError) as exc:
        raise ScheduleError("Time must be HH:MM") from exc
    Store(db).update("projects", pid, report_settings=cur)
    return cur


def _tz(db: Database, pid: str) -> ZoneInfo:
    p = Store(db).get("projects", pid) or {}
    c = Store(db).get("clients", p["client_id"]) if p.get("client_id") else None
    try:
        return ZoneInfo((c or {}).get("timezone") or "America/New_York")
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def scheduled_moment(cfg: Dict[str, Any], now_local: dt.datetime) -> Optional[dt.datetime]:
    """The latest scheduled moment at or before ``now_local`` (None if the period's moment has not come or the day is skipped)."""
    hh, mm = (int(x) for x in str(cfg["time"]).split(":"))
    t = dt.time(hh, mm)
    today = now_local.date()
    if cfg["cadence"] == "daily":
        d = today
        if cfg["skip_weekends"]:
            while d.weekday() >= 5:
                d -= dt.timedelta(days=1)
    elif cfg["cadence"] in ("weekly", "biweekly"):
        d = today - dt.timedelta(days=(today.weekday() - int(cfg["weekday"])) % 7)
        if cfg["cadence"] == "biweekly" and (d.isocalendar()[1] % 2):
            d -= dt.timedelta(days=7)
    else:
        last = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
        d = today.replace(day=min(int(cfg["day"]), last.day))
        if dt.datetime.combine(d, t, tzinfo=now_local.tzinfo) > now_local:
            prev = today.replace(day=1) - dt.timedelta(days=1)
            d = prev.replace(day=min(int(cfg["day"]), prev.day))
    m = dt.datetime.combine(d, t, tzinfo=now_local.tzinfo)
    return m if m <= now_local else None


def due(db: Database, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    now = now or now_utc()
    out = []
    for p in db.all(Project):
        cfg = get(db, p.id)
        if not cfg["enabled"] or p.status.value in ("completed", "archived", "cancelled"):
            continue
        m = scheduled_moment(cfg, now.astimezone(_tz(db, p.id)))
        key = m.isoformat() if m else ""
        if m and key != cfg["last_key"]:
            out.append({"project_id": p.id, "key": key, "cfg": cfg, "moment": m})
    return out


def run(db: Database, data_dir: Path, now: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
    """Create the due drafts. Returns the new reports (each possibly marked ``auto_sent``)."""
    now = now or now_utc()
    made = []
    for d in due(db, now):
        cfg = d["cfg"]
        rep = service.generate(db, data_dir, d["project_id"], cfg["kind"], now=now)
        Store(db).update("projects", d["project_id"], report_settings={**cfg, "last_key": d["key"]})
        rep["auto_sent"] = False
        if cfg["auto_send"] and cfg["recipients"]:
            try:
                from . import mailer
                service.approve(db, rep["id"])
                rep["auto_sent"] = bool(mailer.send_report(db, data_dir, rep["id"], cfg["recipients"], now=now)["sent"])
            except Exception:  # noqa: BLE001 - the draft stays; you will see it and can send by hand
                import logging
                logging.getLogger("worktracker.scheduler").exception("auto-send failed")
        made.append(rep)
    return made
