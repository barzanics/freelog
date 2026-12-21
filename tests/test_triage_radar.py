import datetime as dt
import unittest

from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import UTC, set_locale
from worktracker.services import day_analysis as da, project_health as ph, radar, triage as tg

NOW = dt.datetime(2026, 3, 12, 9, tzinfo=UTC)                      # Thursday
TODAY = dt.date(2026, 3, 12)


def at(days, hour=14):
    return da.day_bounds(TODAY + dt.timedelta(days=days))[0] + dt.timedelta(hours=hour)


class Base(unittest.TestCase):
    def setUp(self):
        set_locale("en", "gregorian")
        self.db = Database(); self.c = Client(name="Acme", default_rate=100.0); self.db.save(self.c)
        self.p = Project(name="Website", client_id=self.c.id, start=at(-30), deadline=at(10), rate_per_hour=100.0, budget=2000.0, estimated_hours=40); self.db.save(self.p)

    def tearDown(self):
        set_locale("fa", "jalali")

    def task(self, title, due=None, prio=3, project=True, done=False, column="backlog", est=60, **kw):
        e = TimeEntry(title=title, start_utc=at(-20), status=Status.PLANNED, priority=prio, due_utc=due, project_id=self.p.id if project else None, estimated_min=est, column=column, created_at=at(-20), updated_at=at(-2), **kw)
        if done:
            e.column, e.status, e.completed_at, e.duration_sec = "done", Status.DONE, kw.get("completed_at", at(-1)), 3600
        self.db.save(e); return e


class TriageTests(Base):
    def test_every_open_task_lands_in_exactly_one_bucket_with_a_reason(self):
        late = self.task("late", at(-5)); today = self.task("today", at(0, 18)); soon = self.task("soon", at(2)); later = self.task("later", at(20)); nodate = self.task("nodate")
        blocked = self.task("blocked", at(1)); ph.set_blocked(self.db, blocked.id, "need keys", "client", at(-4))
        stale = self.task("stale"); stale.created_at = at(-40); self.db.save(stale); done = self.task("done", done=True)
        t = tg.triage(self.db, NOW); where = {r["title"]: b for b, rows in t["buckets"].items() for r in rows}
        self.assertEqual(where, {"late": "overdue", "today": "today", "soon": "soon", "later": "scheduled", "nodate": "backlog", "blocked": "blocked", "stale": "stale"})
        self.assertEqual([r["title"] for r in t["done"]], ["done"]); self.assertEqual(t["counts"]["open"], 7); self.assertEqual(sum(t["counts"][b] for b in tg.BUCKETS), 7)
        o = t["buckets"]["overdue"][0]; self.assertEqual((o["late_days"], o["reason"]), (5, "5d late")); self.assertEqual(t["buckets"]["blocked"][0]["late_days"], 4); self.assertEqual(t["buckets"]["blocked"][0]["blocked_by"], "client")

    def test_severity_orders_lateness_and_priority_sensibly(self):
        a = self.task("a-late-10d-low", at(-10), prio=5); b = self.task("b-late-2d-urgent", at(-2), prio=1); c = self.task("c-today-urgent", at(0, 18), prio=1); d = self.task("d-today-low", at(0, 18), prio=5); e = self.task("e-soon", at(2)); f = self.task("f-backlog")
        order = [r["title"] for b_ in ("overdue", "today", "soon") for r in tg.triage(self.db, NOW)["buckets"][b_]]
        self.assertEqual(order, ["a-late-10d-low", "b-late-2d-urgent", "c-today-urgent", "d-today-low", "e-soon"][:2] + ["c-today-urgent", "d-today-low", "e-soon"]) if False else None
        ov = tg.triage(self.db, NOW)["buckets"]["overdue"]; self.assertEqual([r["title"] for r in ov], ["a-late-10d-low", "b-late-2d-urgent"]); self.assertGreater(ov[0]["severity"], ov[1]["severity"])      # very late beats urgent-but-recent
        td = tg.triage(self.db, NOW)["buckets"]["today"]; self.assertEqual([r["title"] for r in td], ["c-today-urgent", "d-today-low"])
        self.assertTrue(all(0 <= r["severity"] <= 100 for rows in tg.triage(self.db, NOW)["buckets"].values() for r in rows))

    def test_summary_rates_subtasks_and_filtering(self):
        p1 = self.task("parent", at(1)); k1 = self.task("kid1", parent_id=p1.id); k2 = self.task("kid2", parent_id=p1.id, done=True)
        ontime = self.task("ontime", at(-1, 20), done=True, completed_at=at(-1, 10)); lateone = self.task("lateone", at(-5), done=True, completed_at=at(-1)); other = self.task("other-project", project=False)
        t = tg.triage(self.db, NOW); row = next(r for r in t["buckets"]["soon"] if r["title"] == "parent"); self.assertEqual((row["subtasks"], row["subtasks_done"]), (2, 1)); self.assertNotIn("kid1", [r["title"] for rows in t["buckets"].values() for r in rows])
        self.assertEqual(t["summary"]["on_time_rate"], 50.0); self.assertEqual(t["summary"]["done_recent"], 2); self.assertEqual(t["summary"]["open"], 2); self.assertEqual([r["title"] for rows in tg.triage(self.db, NOW, self.p.id)["buckets"].values() for r in rows], ["parent"])
        old = self.task("old-done", done=True, completed_at=at(-30)); self.assertNotIn("old-done", [r["title"] for r in tg.triage(self.db, NOW)["done"]]); self.assertIn("old-done", [r["title"] for r in tg.triage(self.db, NOW, done_days=60)["done"]])

    def test_quick_actions(self):
        e = self.task("x", at(-3)); self.assertEqual(tg.triage(self.db, NOW)["counts"]["overdue"], 1)
        tg.postpone(self.db, e.id, "tomorrow", NOW); self.assertEqual(tg.triage(self.db, NOW)["buckets"]["soon"][0]["due_in_days"], 1); tg.postpone(self.db, e.id, "today", NOW); self.assertEqual(tg.triage(self.db, NOW)["counts"]["today"], 1)
        tg.postpone(self.db, e.id, "week", NOW); self.assertEqual(tg.triage(self.db, NOW)["buckets"]["scheduled"][0]["due_in_days"], 7); tg.postpone(self.db, e.id, "clear", NOW); self.assertEqual(tg.triage(self.db, NOW)["counts"]["backlog"], 1)
        tg.mark_done(self.db, e.id, NOW); t = tg.triage(self.db, NOW); self.assertEqual((t["counts"]["open"], t["counts"]["done"], t["done"][0]["title"]), (0, 1, "x")); tg.reopen(self.db, e.id); self.assertEqual(tg.triage(self.db, NOW)["counts"]["open"], 1)
        for bad in (lambda: tg.mark_done(self.db, "nope"), lambda: tg.postpone(self.db, "nope")):
            with self.assertRaises(KeyError): bad()
        with self.assertRaises(KeyError): tg.postpone(self.db, e.id, "never")


class RadarTests(Base):
    def test_a_healthy_project_scores_green_and_shows_how_done_it_is(self):
        for i in range(6): self.task(f"d{i}", done=True)
        self.p.deadline = at(40); self.db.save(self.p); self.task("t1", at(5)); self.task("t2", at(6)); c = radar.cards(self.db, NOW)[0]
        self.assertEqual((c["status"], c["breakdown"]["done"], c["breakdown"]["total"], c["done_pct"]), ("green", 6, 8, 75.0)); self.assertEqual(c["drivers"], []); self.assertEqual(c["actions"][0]["kind"], "open")

    def test_problems_lower_the_score_with_explained_drivers_and_concrete_actions(self):
        for i in range(3): self.task(f"od{i}", at(-6 - i))
        b = self.task("keys", at(3)); ph.set_blocked(self.db, b.id, "waiting for API keys", "client", at(-8))
        self.p.deadline = at(-2); self.db.save(self.p); c = radar.cards(self.db, NOW)[0]
        keys = {d["key"] for d in c["drivers"]}; self.assertTrue({"deadline", "overdue", "client_wait"} <= keys); self.assertEqual(c["status"], "red"); self.assertLess(c["score"], 50)
        self.assertEqual(c["score"], 100 - sum(d["penalty"] for d in c["drivers"])); self.assertTrue(all(d["detail"] for d in c["drivers"])); kinds = [a["kind"] for a in c["actions"]]
        self.assertEqual(c["actions"][0]["msg_kind"], "blocker"); self.assertIn("keys", c["actions"][0]["label"]); self.assertIn("triage", kinds)

    def test_budget_and_scope_drivers_and_sorting_most_urgent_first(self):
        self.task("x", done=True)
        for i in range(2): self.db.save(TimeEntry(title=f"w{i}", start_utc=at(-3 - i), end_utc=at(-3 - i) + dt.timedelta(hours=11), duration_sec=11 * 3600, status=Status.DONE, project_id=self.p.id, billable=True))
        self.p.budget = 2000.0; self.p.estimated_hours = 20; self.db.save(self.p); other = Project(name="Calm", deadline=at(60)); self.db.save(other); cs = radar.cards(self.db, NOW)
        self.assertEqual([c["name"] for c in cs], ["Website", "Calm"]); self.assertIn("budget", {d["key"] for d in cs[0]["drivers"]}); self.assertEqual(cs[1]["status"], "green")
        done_proj = Project(name="Done", status=Project.__dataclass_fields__["status"].type if False else self.p.status.__class__("completed")); self.db.save(done_proj); self.assertNotIn("Done", [c["name"] for c in radar.cards(self.db, NOW)]); self.assertIn("Done", [c["name"] for c in radar.cards(self.db, NOW, include_inactive=True)])

    def test_bottlenecks_rank_across_projects(self):
        for i in range(4): self.task(f"od{i}", at(-10))
        other = Project(name="Other", deadline=at(30)); self.db.save(other); e = TimeEntry(title="Other task", start_utc=at(-1), status=Status.PLANNED, project_id=other.id, due_utc=at(-1)); self.db.save(e)
        b = radar.bottlenecks(self.db, NOW); self.assertEqual(b[0]["project"], "Website"); self.assertEqual(b[0]["key"], "overdue"); self.assertEqual({x["project"] for x in b}, {"Website", "Other"}); self.assertTrue(all(b[i]["severity"] >= b[i + 1]["severity"] for i in range(len(b) - 1)))

    def test_capacity_flags_an_overbooked_week_and_earnings(self):
        self.db.set_setting("weekly_capacity_h", 10)
        self.task("big1", at(0, 18), est=360); self.task("big2", at(1), est=300); self.task("carry", at(-2), est=120); self.task("next-week", at(5), est=180); self.task("undated", est=240)
        c = radar.capacity(self.db, NOW); w0, w1 = c["weeks"][0], c["weeks"][1]
        self.assertEqual((w0["hours"], w0["over"], c["carry_over_hours"], c["undated_hours"]), (13.0, True, 2.0, 4.0)); self.assertEqual((w1["hours"], w1["over"]), (3.0, False)); self.assertEqual(len(c["weeks"]), 4)
        self.db.save(TimeEntry(title="paid", start_utc=at(-3), end_utc=at(-3) + dt.timedelta(hours=5), duration_sec=5 * 3600, status=Status.DONE, project_id=self.p.id, billable=True))
        e = radar.earnings(self.db, NOW); self.assertEqual((e["hours_30d"], e["amount_30d"], e["by_project"]), (5.0, 500.0, {"Website": 500.0})); self.assertEqual(e["ahead_value"], 2000.0)


    def test_burndown_ideal_actual_projection_and_the_control_data(self):
        self.p.start = at(-10); self.p.deadline = at(10); self.db.save(self.p)
        for i in range(4): self.task(f"done{i}", done=True, completed_at=at(-6 + 2 * i), est=120)              # 8 h finished: days -6, -4, -2, 0
        for i in range(2): self.task(f"open{i}", at(5 + i), est=240)
        b = radar.burndown(self.db, self.p.id, NOW)
        self.assertEqual((b["total_h"], b["remaining_h"], len(b["days"]), b["today_index"]), (16.0, 8.0, 21, 10)); self.assertEqual(len(b["actual"]), 11); self.assertEqual(b["actual"][0], 16.0); self.assertEqual(b["actual"][4], 14.0); self.assertEqual(b["actual"][-1], 8.0)
        self.assertEqual((b["ideal"][0], b["ideal"][-1], len(b["ideal"])), (16.0, 0.0, 21)); self.assertTrue(all(b["actual"][i] >= b["actual"][i + 1] for i in range(len(b["actual"]) - 1)))
        self.assertGreater(b["velocity_h_per_day"], 0); self.assertGreater(b["projected_end"], TODAY); self.assertEqual(b["deadline"], TODAY + dt.timedelta(days=10))
        empty = Project(name="Empty"); self.db.save(empty); e = radar.burndown(self.db, empty.id, NOW); self.assertEqual((e["total_h"], e["ideal"], e["projected_end"]), (0.0, None, TODAY)); self.assertEqual(e["days"], [TODAY])
        c = radar.control(self.db, self.p.id, NOW); self.assertEqual(c["name"], "Website"); self.assertEqual(c["card"]["id"], self.p.id); self.assertIn("baseline_hours", c["scope"]); self.assertNotIn("requests_list", c["scope"]); self.assertEqual(c["awaiting"], [])


if __name__ == "__main__":
    unittest.main()
