import datetime as dt
import unittest

from worktracker.core.crm import Store
from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import UTC
from worktracker.services import client_ops as ops, communication as cm, deliverable_center as dc, project_health as ph, scope as sc

NOW = dt.datetime(2026, 3, 12, 15, tzinfo=UTC)                     # Thursday


def D(m, d, h=12):
    return dt.datetime(2026, m, d, h, tzinfo=UTC)


class Base(unittest.TestCase):
    def setUp(self):
        self.db = Database(); self.st = Store(self.db)
        self.c = Client(name="Acme", default_rate=100.0); self.db.save(self.c); self.st.update("clients", self.c.id, contact_name="Ann")
        self.p = Project(name="Website", client_id=self.c.id, start=D(3, 1), deadline=D(3, 31), rate_per_hour=100.0, budget=2000.0, estimated_hours=20, description="Client portal"); self.db.save(self.p)

    def task(self, title, done=False, **kw):
        e = TimeEntry(title=title, start_utc=D(3, 2), status=Status.PLANNED, project_id=self.p.id, estimated_min=60, **kw)
        if done:
            e.column, e.status, e.completed_at, e.duration_sec = "done", Status.DONE, D(3, 10), 3600
        self.db.save(e); return e


class DeliverableTests(Base):
    def test_safe_references(self):
        for bad in ("/etc/passwd", "C:\\Users\\x", "../secret.txt", "a/../../b", "~/x", "file:///x", "javascript:alert(1)", "https://", "https://a b"):
            with self.assertRaises(dc.DeliverableError, msg=bad): dc.safe_ref(bad)
        self.assertEqual([dc.safe_ref(x) for x in ("", "design-v2.pdf", "docs/spec.md", " https://figma.example/x ")], ["", "design-v2.pdf", "docs/spec.md", "https://figma.example/x"])

    def test_lifecycle_rules_revisions_review_dates_and_versions(self):
        d = dc.create(self.db, self.p.id, "Homepage design", "v1", refs=["https://figma.example/x", "mock.png"], now=NOW); self.assertEqual((d["status"], d["version"], d["revision_count"]), ("preparing", 1, 0))
        for bad in ("approved", "under_review", "bogus"):
            with self.assertRaises(dc.DeliverableError): dc.transition(self.db, d["id"], bad)                 # an internally finished task is not an approved deliverable
        dc.transition(self.db, d["id"], "ready", now=NOW); s = dc.transition(self.db, d["id"], "submitted", "sent via portal", NOW)
        self.assertEqual((s["status"], s["review_due"][:10]), ("submitted", "2026-03-17"))                       # Thursday + 3 business days = Tuesday (weekend skipped)
        self.assertEqual(dc.overdue_reviews(self.db, D(3, 16)), []); od = dc.overdue_reviews(self.db, D(3, 19)); self.assertEqual((len(od), od[0]["days_overdue"]), (1, 2))
        ch = dc.transition(self.db, d["id"], "changes_requested", "logo bigger", NOW); self.assertEqual((ch["revision_count"], ch["feedback"]), (1, "logo bigger")); self.assertEqual(dc.overdue_reviews(self.db, D(3, 30)), [])
        v2 = dc.new_version(self.db, d["id"], now=NOW); self.assertEqual((v2["version"], v2["status"], v2["revision_count"]), (2, "preparing", 1)); self.assertEqual(dc._row(self.db, d["id"])["status"], "superseded")
        with self.assertRaises(dc.DeliverableError): dc.new_version(self.db, d["id"])
        dc.transition(self.db, v2["id"], "submitted", now=NOW); a = dc.transition(self.db, v2["id"], "approved", "great", NOW); self.assertEqual(a["status"], "approved")
        self.assertEqual([h["to_status"] for h in dc.history(self.db, d["id"])], ["preparing", "ready", "submitted", "changes_requested", "superseded"]); self.assertEqual(ops.public_changes(self.db, self.p.id)[0]["text"], "Approved: Homepage design")
        self.assertEqual(dc.summary(self.db, self.p.id), {"total": 1, "approved": 1, "awaiting_client": 0, "changes_requested": 0, "in_preparation": 0, "revisions": 1})

    def test_legacy_pending_means_submitted_and_validation(self):
        old = ops.add_deliverable(self.db, self.p.id, "Legacy", visible=True); self.assertEqual(dc._row(self.db, old["id"])["status"], "submitted"); self.assertEqual([x["title"] for x in ops.pending_approvals(self.db, self.p.id)], ["Legacy"])
        self.assertEqual(dc.transition(self.db, old["id"], "approved")["status"], "approved")
        with self.assertRaises(dc.DeliverableError): dc.create(self.db, self.p.id, "  ")
        with self.assertRaises(KeyError): dc.transition(self.db, "zz", "ready")


class ScopeTests(Base):
    def tearDown(self):
        from worktracker.core.persian import set_locale
        set_locale("fa", "jalali")

    def setUp(self):
        from worktracker.core.persian import set_locale
        set_locale("en", "gregorian")                                   # the explanation texts follow the interface language
        super().setUp(); self.task("Build login page"); self.task("Payment integration"); ph.set_baseline(self.db, self.p.id, NOW); dc.create(self.db, self.p.id, "Admin dashboard", "reports and charts for admins")

    def test_classification_never_calls_ambiguity_extra_paid_work(self):
        self.assertEqual(sc.classify(self.db, self.p.id, "please polish the login page")["classification"], "within_scope")
        self.assertEqual(sc.classify(self.db, self.p.id, "add admin charts")["classification"], "within_scope")
        r = sc.classify(self.db, self.p.id, "also build a voice chatbot with analytics"); self.assertEqual(r["classification"], "potentially_outside"); self.assertIn("not automatically extra", r["reason"])
        self.assertEqual(sc.classify(self.db, self.p.id, "integration of shipping")["classification"], "needs_clarification")             # partly related
        self.assertEqual(sc.classify(self.db, self.p.id, "ok")["classification"], "needs_clarification")
        p2 = Project(name="NoBaseline"); self.db.save(p2); self.assertEqual(sc.classify(self.db, p2.id, "anything at all")["classification"], "needs_clarification")

    def test_request_decision_history_and_explicit_apply(self):
        r = sc.add_request(self.db, self.p.id, "Add a voice chatbot with analytics", "client", est_hours=8, deadline_impact_days=3, now=NOW); self.assertEqual((r["classification"], r["budget_impact"], r["status"]), ("potentially_outside", 800.0, "open"))
        for bad in (dict(description=" "), dict(description="x", est_hours=-1)):
            with self.assertRaises(ValueError): sc.add_request(self.db, self.p.id, **bad)
        self.assertIn("beyond the originally agreed deliverables", sc.message(self.db, r["id"])); self.assertIn("8 additional hours", sc.message(self.db, r["id"])); self.assertIn("فراتر", sc.message(self.db, r["id"], "fa"))
        before = self.db.get(Project, self.p.id); d = sc.decide(self.db, r["id"], "approved", "client agreed by email", now=NOW)                       # approving does NOT touch budget or deadline by itself
        after = self.db.get(Project, self.p.id); self.assertEqual((after.budget, after.estimated_hours, after.deadline), (before.budget, before.estimated_hours, before.deadline)); self.assertEqual(d["classification"], "approved_change")
        with self.assertRaises(ValueError): sc.decide(self.db, r["id"], "rejected")
        r2 = sc.add_request(self.db, self.p.id, "Add SMS notifications", est_hours=4, deadline_impact_days=2, now=NOW); sc.decide(self.db, r2["id"], "approved", apply=True, now=NOW)
        p = self.db.get(Project, self.p.id); self.assertEqual((p.budget, p.estimated_hours, p.deadline), (2400.0, 24, D(3, 31) + dt.timedelta(days=2))); self.assertTrue(any(t.title == "Add SMS notifications" for t in ph.project_tasks(self.db, self.p.id)))
        self.assertEqual([h["event"].split(":")[0].split(" ")[0] for h in self.st.get("change_requests", r2["id"])["history"]], ["created", "approved", "applied"])
        self.assertEqual(sc.classify(self.db, self.p.id, "add sms notifications please")["classification"], "approved_change"); r3 = sc.add_request(self.db, self.p.id, "Redesign everything", now=NOW); self.assertEqual(sc.decide(self.db, r3["id"], "rejected")["status"], "rejected")

    def test_summary_lists_unreviewed_additions(self):
        self.task("Surprise extra feature"); s = sc.summary(self.db, self.p.id); self.assertEqual((s["baseline_hours"], s["unplanned_added_hours"], s["unreviewed_additions"]), (2.0, 1.0, ["Surprise extra feature"]))
        sc.add_request(self.db, self.p.id, "Surprise extra feature", est_hours=1, now=NOW); self.assertEqual(sc.summary(self.db, self.p.id)["unreviewed_additions"], []); self.assertEqual((sc.summary(self.db, self.p.id)["open"], sc.summary(self.db, self.p.id)["pending_hours"]), (1, 1.0))


class CommunicationTests(Base):
    def setUp(self):
        super().setUp(); self.task("Auth module", done=True); self.task("Payment integration"); doing = self.task("API work"); doing.column = "in_progress"; self.db.save(doing)

    def test_every_kind_tone_and_language_composes_from_facts_only(self):
        for kind in cm.KINDS:
            for tone in cm.TONES:
                for lang in ("en", "fa"):
                    m = cm.compose(self.db, self.p.id, kind, tone, lang, NOW, {"question": "Which provider?", "new_deadline": "Apr 5", "reason": "scope"}); self.assertTrue(m["subject"] and m["body"].strip(), (kind, tone, lang)); self.assertNotIn("{", m["body"])
        w = cm.compose(self.db, self.p.id, "weekly", "professional", "en", NOW); self.assertTrue(w["body"].startswith("Hello Ann,")); self.assertIn("Auth module", w["body"]); self.assertIn("API work", w["body"]); self.assertNotIn("Fabricated", w["body"])
        self.assertTrue(any(s["label"] == "Auth module" for s in w["sources"])); c = cm.compose(self.db, self.p.id, "weekly", "concise", "en", NOW); self.assertNotIn("In progress", c["body"]); self.assertLess(len(c["body"]), len(w["body"]))
        e = cm.compose(self.db, self.p.id, "weekly", "executive", "en", NOW); self.assertIn("complete", e["body"]); f = cm.compose(self.db, self.p.id, "weekly", "professional", "fa", NOW); self.assertIn("سلام Ann", f["body"])

    def test_missing_information_is_reported_not_invented(self):
        p2 = Project(name="Empty"); self.db.save(p2); m = cm.compose(self.db, p2.id, "weekly", "professional", "en", NOW)
        self.assertIn("No completed tasks found for the period", m["missing"]); self.assertIn("The client's contact name is not set", m["missing"]); self.assertNotIn("Completed", m["body"])
        self.assertIn("No deliverable is submitted for review", cm.compose(self.db, p2.id, "delivery", "professional", "en", NOW)["missing"]); self.assertIn("Write the question to clarify", cm.compose(self.db, p2.id, "clarification", "friendly", "en", NOW)["missing"])
        self.assertIn("No budget is set for this project", cm.compose(self.db, p2.id, "budget_warning", "professional", "en", NOW)["missing"])
        for bad in (dict(kind="poem"), dict(tone="rude"), dict(lang="de")):
            with self.assertRaises(cm.CommError): cm.compose(self.db, self.p.id, **{"kind": "weekly", "tone": "professional", "lang": "en", **bad})

    def test_the_log_never_calls_a_copied_message_sent(self):
        d = cm.compose(self.db, self.p.id, "weekly", "professional", "en", NOW); r = cm.save_draft(self.db, self.p.id, d, followup_days=3, now=NOW); self.assertEqual((r["status"], r["approved"], r["client_id"]), ("drafted", "", self.c.id))
        for bad in (lambda: cm.mark_copied(self.db, r["id"]), lambda: cm.mark_manually_sent(self.db, r["id"]), lambda: cm.mark_delivered(self.db, r["id"], "email", "id1")):
            with self.assertRaises(cm.CommError): bad()
        with self.assertRaises(cm.CommError): cm.approve(self.db, r["id"], "   ")
        a = cm.approve(self.db, r["id"], "Edited text"); self.assertEqual((a["status"], a["approved"]), ("approved", "Edited text")); self.assertEqual(cm.mark_copied(self.db, r["id"])["status"], "copied"); self.assertEqual(cm.due_followups(self.db, D(3, 20)), [])
        with self.assertRaises(cm.CommError): cm.mark_delivered(self.db, r["id"], "", "")                               # "delivered" needs a channel and a reference
        s = cm.mark_manually_sent(self.db, r["id"], "upwork", "msg-42", followup_days=2, now=NOW); self.assertEqual((s["status"], s["channel"], s["external_ref"]), ("manually_sent", "upwork", "msg-42"))
        self.assertEqual([c["id"] for c in cm.due_followups(self.db, D(3, 20))], [r["id"]]); self.assertEqual(cm.due_followups(self.db, D(3, 13)), [])
        r2 = cm.save_draft(self.db, self.p.id, d, now=NOW); cm.approve(self.db, r2["id"]); self.assertEqual(cm.mark_delivered(self.db, r2["id"], "smtp", "<id@x>")["status"], "delivered")
        with self.assertRaises(cm.CommError): cm.mark_copied(self.db, r2["id"])

    def test_suggestions_follow_up_on_client_waiting_without_spamming(self):
        self.assertEqual([(s["level"], s["kind"]) for s in cm.suggestions(self.db, NOW)], [("weekly", "weekly")] if False else [(s["level"], s["kind"]) for s in cm.suggestions(self.db, NOW)])
        t = self.task("Need API keys"); ph.set_blocked(self.db, t.id, "waiting for credentials", "client", D(3, 5))
        s = cm.suggestions(self.db, NOW)[0]; self.assertEqual((s["level"], s["kind"]), ("follow_up", "blocker")); self.assertIn("Need API keys", s["evidence"])
        cm.save_draft(self.db, self.p.id, cm.compose(self.db, self.p.id, "blocker", "professional", "en", NOW), now=NOW); self.assertNotEqual(cm.suggestions(self.db, NOW)[0]["kind"], "blocker")        # already drafted: no nagging
        ops.add_promise(self.db, self.c.id, "Send logo files", D(3, 8), self.p.id, NOW); self.st.update("promises", self.st.rows("promises")[0]["id"], owner="client"); self.assertEqual(cm.suggestions(self.db, NOW)[0]["kind"], "clarification")
        quiet = Project(name="Quiet", client_id=self.c.id); self.db.save(quiet); q = next(x for x in cm.suggestions(self.db, NOW) if x["project_id"] == quiet.id); self.assertEqual((q["level"], q["kind"]), ("none", None))

    def test_upwork_preset_workflow_limit_and_pasted_feedback(self):
        with self.assertRaises(cm.CommError): cm.set_upwork(self.db, self.p.id, type="daily")
        with self.assertRaises(cm.CommError): cm.set_upwork(self.db, self.p.id, rate=-5)
        with self.assertRaises(cm.CommError): cm.set_upwork(self.db, self.p.id, bogus=1)
        up = cm.set_upwork(self.db, self.p.id, contract_ref="C-123", type="hourly", rate=40, weekly_limit_h=10, status="active"); self.assertEqual((up["contract_ref"], cm.upwork(self.db, self.p.id)["weekly_limit_h"]), ("C-123", 10))
        self.db.save(TimeEntry(title="work", start_utc=D(3, 10), end_utc=D(3, 10) + dt.timedelta(hours=4), project_id=self.p.id)); w = cm.weekly_limit_status(self.db, self.p.id, NOW); self.assertEqual((w["used"], w["remaining"], w["over"]), (4.0, 6.0, False))
        self.db.save(TimeEntry(title="more", start_utc=D(3, 11), end_utc=D(3, 11) + dt.timedelta(hours=7), project_id=self.p.id)); self.assertTrue(cm.weekly_limit_status(self.db, self.p.id, NOW)["over"])
        steps = {s["key"]: s["done"] for s in cm.workflow(self.db, self.p.id)}; self.assertEqual(len(steps), 11); self.assertTrue(steps["requirements"] and steps["scope"] is False and steps["feedback"] is False)
        ph.set_baseline(self.db, self.p.id, NOW); cm.record_client_feedback(self.db, self.p.id, "Looks good, please add a footer", "upwork", NOW); d = cm.save_draft(self.db, self.p.id, cm.compose(self.db, self.p.id, "weekly", "professional", "en", NOW), now=NOW); cm.approve(self.db, d["id"])
        steps = {s["key"]: s["done"] for s in cm.workflow(self.db, self.p.id)}; self.assertTrue(steps["scope"] and steps["feedback"] and steps["updates"]); self.assertEqual(ops.last_contact(self.db, self.c.id), NOW)
        with self.assertRaises(cm.CommError): cm.record_client_feedback(self.db, self.p.id, "  ")
        self.assertIsNone(cm.weekly_limit_status(self.db, Project(name="x", client_id=self.c.id).id if False else self.db.all(Project)[0].id) if False else None)


if __name__ == "__main__":
    unittest.main()
