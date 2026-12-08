import datetime as dt
import unittest

from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import TEHRAN, UTC, set_locale
from worktracker.services import calendar_events as ce, dash_data as dd


def T(h, m=0, day=17, month=11):
    return dt.datetime(2026, month, day, h, m, tzinfo=TEHRAN).astimezone(UTC)


NOW = T(15, 0)


class DashDataTests(unittest.TestCase):
    def setUp(self):
        set_locale("en", "gregorian"); self.db = Database(); self.c = Client(name="Acme", default_rate=100.0); self.db.save(self.c)
        self.p = Project(name="Northstar", client_id=self.c.id, rate_per_hour=150.0, budget=3500.0, start=T(9, 0, 1), deadline=T(9, 0, 30)); self.db.save(self.p)

    def tearDown(self):
        set_locale("fa", "jalali")

    def log(self, title, s, e, **kw):
        kw.setdefault("billable", True); self.db.save(TimeEntry(title=title, start_utc=s, end_utc=e, project_id=self.p.id, **kw))

    def test_tracked_billable_amount_and_change_vs_yesterday(self):
        self.log("a", T(9), T(11)); self.log("b", T(13), T(14), billable=False); self.log("y", T(10, 0, 16), T(11, 0, 16))
        s = dd.stats(self.db, NOW); self.assertEqual((s["tracked_min"], s["yesterday_min"], s["delta_pct"], s["billable_min"], s["amount"]), (180.0, 60.0, 200, 120.0, 300.0))        # 2 h at 150
        self.assertEqual((len(s["spark"]), s["spark"][9], s["bill_spark"][10]), (24, 60.0, 60.0)); self.assertIsNone(dd.stats(Database(), NOW)["delta_pct"])

    def test_tasks_of_today_and_the_focus_score(self):
        for i, done in enumerate((True, True, False, False)):
            e = TimeEntry(title=f"t{i}", start_utc=T(8), status=Status.PLANNED, due_utc=T(17)); 
            if done: e.column, e.status, e.completed_at = "done", Status.DONE, T(12)
            self.db.save(e)
        s = dd.stats(self.db, NOW); self.assertEqual((s["tasks_done"], s["tasks_total"], s["tasks_pct"]), (2, 4, 50))
        self.log("deep", T(9), T(11, 30)); self.log("s1", T(12), T(12, 10)); self.log("s2", T(13), T(13, 10))                                  # one 150-min block + two 10-min scraps
        s = dd.stats(self.db, NOW); self.assertEqual(s["focus"], round(100 * (0.7 * 150 / 170 + 0.3 * min(1, 170 / 240)))); self.assertEqual(dd.stats(Database(), NOW)["focus"], 0); self.assertEqual(len(s["focus_spark"]), 14)

    def test_activity_bars_legend_and_peak(self):
        self.log("meeting with client", T(10), T(11), category="meeting"); self.log("code", T(14), T(16)); self.log("inbox", T(12), T(12, 30), category="admin")
        a = dd.activity(self.db, "today", NOW); self.assertEqual(len(a["bars"]), 24); self.assertEqual((a["bars"][10]["cat"], a["bars"][12]["cat"]), ("meet", "admin")); self.assertEqual(a["bars"][14]["cat"], "peak")
        self.assertEqual((a["legend"]["meet"], a["legend"]["admin"], a["legend"]["focus"]), (60, 30, 120)); self.assertEqual(a["labels"][0], "12 AM")
        w = dd.activity(self.db, "7d", NOW); self.assertEqual((len(w["bars"]), w["bars"][-1]["value"]), (7, 210.0)); self.assertEqual(len(dd.activity(self.db, "30d", NOW)["bars"]), 30)
        self.assertEqual(len(dd.activity(self.db, "custom", NOW, dt.date(2026, 11, 10), dt.date(2026, 11, 12))["bars"]), 3)

    def test_task_filters_counts_and_kanban(self):
        mk = lambda t, due=None, col="backlog", **kw: self.db.save(TimeEntry(title=t, start_utc=T(8), status=Status.PLANNED, due_utc=due, column=col, project_id=self.p.id, **kw))
        mk("Overdue one", T(9, 0, 10)); mk("Today one", T(18), important=True); mk("Tomorrow one", T(18, 0, 18)); mk("No date"); mk("Doing", None, "in_progress")
        d = TimeEntry(title="Finished", start_utc=T(8), status=Status.DONE, column="done", completed_at=T(12), project_id=self.p.id); self.db.save(d)
        c = dd.task_counts(self.db, NOW); self.assertEqual(c, {"all": 5, "today": 1, "overdue": 1, "completed": 1})
        r = dd.task_rows(self.db, "all", NOW, 10); self.assertEqual([x["title"] for x in r][:3], ["Overdue one", "Today one", "Tomorrow one"]); self.assertEqual((r[0]["overdue"], r[1]["due"], r[1]["important"], r[2]["due"], r[0]["project"]), (True, "today", True, "tomorrow", "Northstar"))
        self.assertEqual([x["title"] for x in dd.task_rows(self.db, "completed", NOW)], ["Finished"])
        k = dd.kanban(self.db, NOW); self.assertEqual((k["todo"]["count"], k["doing"]["count"], k["done"]["count"], len(k["todo"]["cards"])), (4, 1, 1, 2))

    def test_project_card_and_upcoming_events(self):
        self.log("work", T(9, 0, 5), T(12, 0, 5)); ce.add_event(self.db, "Client Meeting", T(15, 0), T(16, 0), "meeting", link="https://meet.example/x"); ce.add_event(self.db, "Sprint Planning", T(10, 0, 18), T(11, 0, 18))
        from worktracker.core.crm import Store
        Store(self.db).add("milestones", project_id=self.p.id, name="Beta", due=T(9, 0, 21).isoformat(), completed=0)
        pc = dd.project_card(self.db, NOW); self.assertEqual((pc["name"], pc["amount_budget"], pc["amount_used"], pc["milestone"], pc["milestone_name"], len(pc["spark"])), ("Northstar", 3500.0, 450.0, dt.date(2026, 11, 21), "Beta", 8))
        u = dd.upcoming(self.db, NOW); self.assertEqual([(x["title"], x["kind"]) for x in u], [("Client Meeting", "video"), ("Sprint Planning", "event")]); self.assertEqual(dd.when_label(u[0]["start"], NOW), "Today • 3:00 PM"); self.assertEqual(dd.when_label(u[1]["start"], NOW), "Tomorrow • 10:00 AM")
        self.assertIsNone(dd.project_card(Database()))

    def test_month_grids_in_both_calendars(self):
        g = dd.month_grid(2026, 3, dt.date(2026, 3, 14), {dt.date(2026, 3, 20)}); self.assertEqual(g["title"], "March 2026"); self.assertEqual([c["day"] for c in g["rows"][0]], [1, 2, 3, 4, 5, 6, 7])          # Sunday March 1st
        flat = [c for r in g["rows"] for c in r]; self.assertEqual((len(g["rows"]), sum(c["today"] for c in flat), [c["day"] for c in flat if c["event"]]), (5, 1, [20])); self.assertEqual(g["rows"][-1][-1]["day"], 4)
        set_locale("fa", "jalali"); j = dd.month_grid(1405, 8, dt.date(2026, 11, 14)); flat = [c for r in j["rows"] for c in r]
        self.assertEqual(flat[0]["date"].weekday() in (5,), True); self.assertEqual(sum(1 for c in flat if c["in_month"]), 30); self.assertEqual([c["day"] for c in flat if c["in_month"]][:3], [1, 2, 3])


if __name__ == "__main__":
    unittest.main()


class QuickAddTests(unittest.TestCase):
    def test_add_task_line_creates_a_planned_task_due_today(self):
        db = Database(); p = Project(name="Northstar"); db.save(p)
        e = dd.quick_add_task(db, "Prepare sprint demo #product @Northstar 45m", NOW)
        self.assertEqual((e.title, e.tags, e.project_id, e.estimated_min, e.status, e.source), ("Prepare sprint demo", ["product"], p.id, 45, Status.PLANNED, "dash")); self.assertEqual(dd.task_counts(db, NOW)["today"], 1)
        with self.assertRaises(ValueError): dd.quick_add_task(db, "   ", NOW)
