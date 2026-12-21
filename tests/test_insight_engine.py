import datetime as dt
import unittest

from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import UTC, set_locale
from worktracker.services import day_analysis as da, insight_engine as ie

NOW = dt.datetime(2026, 3, 12, 12, tzinfo=UTC)                          # Thursday
TODAY = dt.date(2026, 3, 12)
at = lambda days, hour: da.day_bounds(TODAY + dt.timedelta(days=days))[0] + dt.timedelta(hours=hour)


class Base(unittest.TestCase):
    def setUp(self):
        set_locale("en", "gregorian"); self.db = Database()
        self.c1, self.c2 = Client(name="Acme"), Client(name="Beta"); self.db.save(self.c1); self.db.save(self.c2)
        self.a = Project(name="Alpha", client_id=self.c1.id, rate_per_hour=100.0); self.b = Project(name="Beta app", client_id=self.c2.id, rate_per_hour=50.0); self.idle = Project(name="Sleepy"); [self.db.save(x) for x in (self.a, self.b, self.idle)]

    def tearDown(self):
        set_locale("fa", "jalali")

    def log(self, project, day, hour, hours, billable=True):
        s = at(day, hour); self.db.save(TimeEntry(title="w", start_utc=s, end_utc=s + dt.timedelta(hours=hours), duration_sec=int(hours * 3600), status=Status.DONE, project_id=project.id if project else None, billable=billable))

    def task(self, project, done_day, est_min, actual_min, due_day=None):
        self.db.save(TimeEntry(title="t", start_utc=at(done_day - 1, 9), status=Status.DONE, column="done", completed_at=at(done_day, 10), project_id=project.id, estimated_min=est_min, duration_sec=actual_min * 60, due_utc=at(due_day, 17) if due_day is not None else None))


class InsightTests(Base):
    def test_totals_money_by_project_and_the_previous_period_comparison(self):
        for d in range(0, -5, -1): self.log(self.a, d, 9, 4)                         # 20 h on Alpha at 100
        self.log(self.b, -2, 14, 5); self.log(None, -3, 15, 3, billable=False)       # 5 h on Beta at 50, 3 h unassigned and non-billable
        for d in range(-40, -35): self.log(self.a, d, 9, 2)                            # 10 h in the PREVIOUS 30 days
        o = ie.overview(self.db, 30, NOW)
        self.assertEqual((o["tracked_h"], o["billable_h"], o["earned"], o["worked_days"]), (28.0, 25.0, 2250.0, 5)); self.assertEqual(o["billable_pct"], 89.3); self.assertEqual(o["avg_per_worked_day"], 5.6)
        self.assertEqual([(p["name"], p["hours"], p["earned"]) for p in o["by_project"]], [("Alpha", 20.0, 2000.0), ("Beta app", 5.0, 250.0), ("No project", 3.0, 0.0)]); self.assertEqual(o["by_project"][0]["pct"], 71.4)
        self.assertEqual(o["deltas"]["tracked"], 180.0); self.assertEqual(o["effective_rate"], 80.36); self.assertEqual([(c["name"], c["pct"]) for c in o["clients"]], [("Acme", 88.9), ("Beta", 11.1)])
        self.assertEqual(len(ie.overview(self.db, 7, NOW)["by_project"]), 3); self.assertEqual(ie.overview(self.db, 90, NOW)["tracked_h"], 38.0)

    def test_rhythm_weekdays_hours_and_best_window(self):
        for d in range(0, -14, -1): self.log(self.a, d, 9, 3)                         # every day 09-12 Tehran-time-ish start hour in UTC
        o = ie.overview(self.db, 30, NOW); self.assertEqual(len(o["weekday_h"]), 7); self.assertAlmostEqual(sum(o["weekday_h"]), 42.0, 1); self.assertEqual(len(o["hour_h"]), 24); self.assertAlmostEqual(sum(o["hour_h"]), 42.0, 1)
        a, b, h = o["best_window"]; self.assertEqual(b - a, 3); self.assertAlmostEqual(h, 42.0, 1)                           # the three hours it worked every day
        self.assertEqual(o["long_days"], 0); f = {x["key"]: x for x in o["findings"]}; self.assertIn("rhythm", f); self.assertEqual(f["rhythm"]["severity"], "good")

    def test_estimate_accuracy_and_the_advice_it_triggers(self):
        for i in range(4): self.task(self.a, -i - 1, 60, 90, due_day=-i)            # 50% over every time, finished before the due date
        self.task(self.b, -1, 120, 120, due_day=-5)                                   # exact, but finished after its due date
        self.log(self.a, -1, 9, 1)
        o = ie.overview(self.db, 30, NOW); e = o["estimate"]; self.assertEqual((e["n"], e["mean_ratio"], e["median_ratio"]), (5, 1.4, 1.5)); self.assertEqual(e["worst"][0]["name"], "Alpha"); self.assertEqual(o["tasks_done"], 5); self.assertEqual(o["on_time_rate"], 80.0)
        f = {x["key"]: x for x in o["findings"]}; self.assertEqual(f["underestimate"]["severity"], "warn"); self.assertIn("40%", f["underestimate"]["text"]); self.assertNotIn("ontime", f)

    def test_findings_for_concentration_idle_burnout_rates_and_the_empty_period(self):
        for d in range(0, -4, -1): self.log(self.a, d, 6, 11)                          # four 11-hour days, all one client
        self.log(self.a, -6, 6, 5, billable=False)
        o = ie.overview(self.db, 30, NOW); f = {x["key"]: x for x in o["findings"]}
        for k in ("concentration", "burnout", "idle", "focus"): self.assertIn(k, f, k)
        self.assertIn("Sleepy", f["idle"]["text"]); self.assertEqual(f["burnout"]["severity"], "warn"); self.assertEqual(o["findings"][0]["severity"], "warn"); self.assertLessEqual(len(o["findings"]), 7)
        e = ie.overview(self.db, 30, NOW - dt.timedelta(days=400)); self.assertEqual((e["tracked_h"], e["findings"][0]["key"]), (0.0, "empty")); self.assertEqual(e["best_window"], None)

    def test_weekly_trend_has_eight_weeks_oldest_first(self):
        self.task(self.a, -1, 60, 60); self.log(self.a, -1, 9, 2); self.log(self.a, -9, 9, 3)
        w = ie.overview(self.db, 30, NOW)["weekly"]; self.assertEqual(len(w), 8); self.assertTrue(all(w[i]["week_start"] < w[i + 1]["week_start"] for i in range(7))); self.assertEqual((w[-1]["done"], w[-1]["hours"]), (1, 3.0))                                        # the finished task's own hour counts as tracked time too; self.assertEqual(w[-2]["hours"], 3.0)


if __name__ == "__main__":
    unittest.main()
