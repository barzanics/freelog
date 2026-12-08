import datetime as dt
import http.client
import tempfile
import unittest
from pathlib import Path

from worktracker.core.crm import Store
from worktracker.core.database import Database
from worktracker.core.models import Client, Project, TimeEntry
from worktracker.core.persian import UTC
from worktracker.core.secrets_store import SecretStore
from worktracker.portal.server import PortalServer, Tokens
from worktracker.reports import service
from worktracker.services import client_ops as ops, mailer, scheduler as sch

NOW = dt.datetime(2026, 3, 12, 15, tzinfo=UTC)


def D(m, d, h=12):
    return dt.datetime(2026, m, d, h, tzinfo=UTC)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name)
        self.db = Database(self.dir / "t.db"); self.st = Store(self.db)
        self.c = Client(name="Acme", company="Acme Inc.", email="ann@acme.test", default_rate=100.0); self.db.save(self.c); self.st.update("clients", self.c.id, timezone="America/New_York")
        self.p = Project(name="Website", client_id=self.c.id, start=D(3, 1), deadline=D(3, 31), rate_per_hour=120.0); self.db.save(self.p)
        self.db.save(TimeEntry(title="Homepage", start_utc=D(3, 10, 15), end_utc=D(3, 10, 17), project_id=self.p.id, billable=True))
        self.db.set_setting("company_name", "barzanics")

    def tearDown(self):
        self.db.close(); self.tmp.cleanup()

    def report(self, approve=True):
        r = service.generate(self.db, self.dir, self.p.id, "weekly", now=NOW)
        return service.approve(self.db, r["id"]) if approve else r


class FakeSmtp:
    sent, fail_for = [], set()

    def __init__(self, cfg, pw):
        self.cfg, self.pw = cfg, pw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, msg, to_addrs=None):
        if msg["To"] in FakeSmtp.fail_for:
            raise OSError("mailbox full")
        FakeSmtp.sent.append((msg, to_addrs))


class SecretTests(Base):
    def test_secrets_are_encrypted_roundtrip_and_unreadable_without_the_key(self):
        s = SecretStore(self.db, self.dir, use_keyring=False); s.set("smtp_password", "p@ss w0rd"); self.assertEqual(s.get("smtp_password"), "p@ss w0rd")
        self.assertNotIn("p@ss", str(self.db.get_setting("secret:smtp_password"))); self.assertIsNone(s.get("nothing"))
        (self.dir / "secret.key").unlink(); self.assertIsNone(SecretStore(self.db, self.dir, use_keyring=False).get("smtp_password"))                      # a new key cannot decrypt old values
        s.delete("smtp_password"); self.assertIsNone(s.get("smtp_password"))


class MailerTests(Base):
    def setUp(self):
        super().setUp(); FakeSmtp.sent, FakeSmtp.fail_for = [], set()
        mailer.set_smtp(self.db, self.dir, "secret", host="smtp.example.com", port=587, user="me", from_name="Amirhossein", from_email="me@barzanics.test", bcc_self=True)

    def send(self, rid, to, **kw):
        return mailer.send_report(self.db, self.dir, rid, to, now=NOW, smtp_factory=FakeSmtp, **kw)

    def test_config_validation(self):
        for bad in (dict(from_name="x\r\nBcc: evil@x.com"), dict(port=0), dict(security="tls13"), dict(from_email="not-an-email"), dict(bogus=1)):
            with self.assertRaises(mailer.MailError): mailer.set_smtp(self.db, self.dir, **bad)
        self.assertEqual(mailer.smtp_config(self.db)["host"], "smtp.example.com")

    def test_nothing_is_sent_without_approval_config_or_valid_addresses(self):
        draft = self.report(approve=False)
        with self.assertRaises(mailer.MailError): self.send(draft["id"], ["ann@acme.test"])
        ok = self.report()
        for bad in ([], ["nope"], ["a@b.co", "x@y\r\nBcc: z@z.com"]):
            with self.assertRaises(mailer.MailError): self.send(ok["id"], bad)
        with self.assertRaises(mailer.MailError): self.send(ok["id"], ["ann@acme.test"], subject="Hi\nBcc: evil@x.com")
        self.assertEqual(FakeSmtp.sent, []); self.assertEqual(service.get(self.db, ok["id"])["status"], "approved")
        db2 = Database(self.dir / "empty.db")
        with self.assertRaises((mailer.MailError, KeyError)): mailer.send_report(db2, self.dir, ok["id"], ["a@b.co"], smtp_factory=FakeSmtp)

    def test_each_recipient_gets_a_message_with_pdf_html_text_and_a_copy_to_you(self):
        r = self.report(); out = self.send(r["id"], ["Ann@Acme.test", "bob@acme.test", "ann@acme.test"])                                        # duplicates (any case) collapse
        self.assertEqual((out["sent"], out["failed"]), (2, [])); msgs = [m for m, _t in FakeSmtp.sent]; self.assertEqual([m["To"] for m in msgs], ["ann@acme.test", "bob@acme.test"])
        m = msgs[0]; self.assertEqual((m["From"], m["Bcc"]), ("Amirhossein <me@barzanics.test>", "me@barzanics.test")); self.assertIn("Weekly Progress Report", m["Subject"])
        kinds = [p.get_content_type() for p in m.walk()]; self.assertIn("text/plain", kinds); self.assertIn("text/html", kinds); self.assertIn("application/pdf", kinds)
        pdf = next(p for p in m.walk() if p.get_content_type() == "application/pdf"); self.assertEqual(pdf.get_payload(decode=True)[:5], b"%PDF-"); self.assertTrue(pdf.get_filename().endswith(".pdf"))
        self.assertEqual(FakeSmtp.sent[0][1], ["ann@acme.test", "me@barzanics.test"])
        rows = mailer.history(self.db, r["id"]); self.assertEqual(sorted((x["to_addr"], x["ok"]) for x in rows), [("ann@acme.test", 1), ("bob@acme.test", 1)])
        g = service.get(self.db, r["id"]); self.assertEqual((g["status"], g["recipients"]), ("sent", ["ann@acme.test", "bob@acme.test"]))
        with self.assertRaises(service.ReportStateError): service.update_summary(self.db, self.dir, r["id"], "edit after sending")                        # a sent report is frozen

    def test_one_failing_recipient_does_not_stop_the_others(self):
        FakeSmtp.fail_for = {"bob@acme.test"}; r = self.report(); out = self.send(r["id"], ["ann@acme.test", "bob@acme.test"])
        self.assertEqual((out["sent"], len(out["failed"]), out["failed"][0][0]), (1, 1, "bob@acme.test")); bad = [x for x in mailer.history(self.db) if not x["ok"]]; self.assertEqual((len(bad), bad[0]["error"]), (1, "mailbox full"))
        FakeSmtp.fail_for = {"ann@acme.test"}; r2 = self.report(); self.assertEqual(self.send(r2["id"], ["ann@acme.test"])["sent"], 0); self.assertEqual(service.get(self.db, r2["id"])["status"], "approved")   # nothing delivered -> not "sent"

    def test_open_tracking(self):
        r = self.report(); self.send(r["id"], ["ann@acme.test"]); sid = mailer.history(self.db)[0]["id"]
        self.assertTrue(mailer.record_open(self.db, sid, D(3, 13))); mailer.record_open(self.db, sid, D(3, 14)); row = self.st.get("report_sends", sid)
        self.assertEqual((row["opened_count"], row["first_opened_at"][:10], row["last_opened_at"][:10]), (2, "2026-03-13", "2026-03-14")); self.assertFalse(mailer.record_open(self.db, "nope"))


class SchedulerTests(Base):
    def at(self, y, m, d, hh, mm=0):                                   # a New York wall-clock time as UTC
        from zoneinfo import ZoneInfo
        return dt.datetime(y, m, d, hh, mm, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)

    def test_weekly_schedule_makes_one_draft_per_period_in_the_clients_time_zone(self):
        sch.set_schedule(self.db, self.p.id, enabled=True, cadence="weekly", weekday=4, time="16:00")                                                         # Fridays 16:00 New York
        self.assertEqual(sch.due(self.db, self.at(2026, 3, 13, 15, 30)), []); d = sch.due(self.db, self.at(2026, 3, 13, 16, 1)); self.assertEqual(len(d), 1)
        made = sch.run(self.db, self.dir, self.at(2026, 3, 13, 16, 1)); self.assertEqual((len(made), made[0]["status"], made[0]["auto_sent"]), (1, "draft", False))
        self.assertEqual(sch.run(self.db, self.dir, self.at(2026, 3, 13, 20)), []); self.assertEqual(sch.run(self.db, self.dir, self.at(2026, 3, 14, 10)), [])         # same period: not again
        self.assertEqual(len(sch.run(self.db, self.dir, self.at(2026, 3, 20, 16, 5))), 1)                                                                     # next Friday

    def test_daily_monthly_biweekly_disabled_and_finished_projects(self):
        sch.set_schedule(self.db, self.p.id, enabled=True, cadence="daily", time="09:00"); self.assertEqual(len(sch.due(self.db, self.at(2026, 3, 11, 9, 5))), 1)
        sch.run(self.db, self.dir, self.at(2026, 3, 13, 9, 5)); self.assertEqual(sch.due(self.db, self.at(2026, 3, 14, 12)), [])                               # Saturday: still Friday's report
        sch.set_schedule(self.db, self.p.id, cadence="monthly", day=31, time="08:00", last_key=""); self.assertEqual(sch.scheduled_moment(sch.get(self.db, self.p.id), self.at(2026, 2, 28, 9).astimezone(__import__("zoneinfo").ZoneInfo("America/New_York"))).day, 28)    # clamps to month end
        sch.set_schedule(self.db, self.p.id, enabled=False); self.assertEqual(sch.due(self.db, self.at(2026, 3, 13, 17)), [])
        sch.set_schedule(self.db, self.p.id, enabled=True, cadence="weekly", weekday=4, time="16:00", last_key=""); self.st.update("projects", self.p.id, status="completed"); self.assertEqual(sch.due(self.db, self.at(2026, 3, 13, 17)), [])
        for bad in (dict(cadence="hourly"), dict(kind="milestone"), dict(time="25:00"), dict(weekday=9), dict(bogus=1)):
            with self.assertRaises(sch.ScheduleError): sch.set_schedule(self.db, self.p.id, **bad)

    def test_auto_send_is_opt_in_and_a_failure_leaves_the_draft(self):
        sch.set_schedule(self.db, self.p.id, enabled=True, cadence="weekly", weekday=4, time="16:00", recipients=["ann@acme.test"], auto_send=True)               # no SMTP configured
        made = sch.run(self.db, self.dir, self.at(2026, 3, 13, 16, 5)); self.assertEqual((len(made), made[0]["auto_sent"]), (1, False)); self.assertIn(service.get(self.db, made[0]["id"])["status"], ("draft", "approved"))


class PortalTests(Base):
    def setUp(self):
        super().setUp(); self.srv = PortalServer(str(self.dir / "t.db"), self.dir, port=0); self.srv.start(); self.addCleanup(self.srv.stop)
        self.rep = self.report(); self.st.update("client_reports", self.rep["id"], status="sent")
        self.token = self.srv.report_url(self.rep["id"]).rsplit("/", 1)[1]

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=10); c.request(method, path, body, headers or {}); r = c.getresponse(); data = r.read(); out = (r.status, dict(r.getheaders()), data); c.close(); return out

    def post(self, path, **fields):
        import urllib.parse
        return self.req("POST", path, urllib.parse.urlencode(fields), {"Content-Type": "application/x-www-form-urlencoded"})

    def test_tokens_are_signed_scoped_and_expire(self):
        t = Tokens(b"k" * 32); tok = t.make("report", "abc123def456", 1, now=1000.0)
        self.assertEqual(t.verify(tok, "report", now=1500.0), "abc123def456"); self.assertIsNone(t.verify(tok, "project", now=1500.0)); self.assertIsNone(t.verify(tok, "report", now=1000.0 + 86401))
        self.assertIsNone(t.verify(tok[:-2] + "xx", "report", now=1500.0)); self.assertIsNone(Tokens(b"z" * 32).verify(tok, "report", now=1500.0)); self.assertIsNone(t.verify("garbage", "report")); self.assertIsNone(t.verify("", "report"))
        with self.assertRaises(ValueError): t.make("rep.ort", "x")

    def test_report_page_pdf_headers_and_privacy_of_drafts_and_bad_links(self):
        s, h, b = self.req("GET", "/r/" + self.token); self.assertEqual(s, 200); self.assertIn(b"Weekly Progress Report", b); self.assertIn(b"How was this report?", b); self.assertNotIn(b"<script", b)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"]); self.assertEqual((h["X-Frame-Options"], h["X-Content-Type-Options"], h["Referrer-Policy"], h["Cache-Control"]), ("DENY", "nosniff", "no-referrer", "no-store"))
        s, h, b = self.req("GET", f"/r/{self.token}.pdf"); self.assertEqual((s, b[:5], h["Content-Type"]), (200, b"%PDF-", "application/pdf"))
        draft = self.report(approve=False); self.st.update("client_reports", draft["id"], status="draft"); dtok = self.srv.report_url(draft["id"]).rsplit("/", 1)[1]
        for path in ("/r/" + dtok, "/r/" + self.token[:-3] + "abc", "/r/not-a-token-at-all", "/nothing", "/p/" + self.token, "/px/zzzzzzzzzzzzzz.gif" if False else "/r/"):
            s, _h, b = self.req("GET", path); self.assertIn(s, (404,)); self.assertNotIn(b"Weekly", b)
        self.srv.rotate_secret(); self.assertEqual(self.req("GET", "/r/" + self.token)[0], 404)                                                              # rotating the secret kills every old link

    def test_feedback_is_validated_stored_and_acknowledges_the_report(self):
        s, h, _b = self.post(f"/r/{self.token}/feedback", rating="5", comment="Great work"); self.assertEqual((s, h["Location"]), (303, f"/r/{self.token}?thanks=1"))
        fb = self.st.rows("client_feedback"); self.assertEqual((fb[0]["rating"], fb[0]["comment"], self.st.get("client_reports", self.rep["id"])["status"]), (5, "Great work", "acknowledged"))
        self.assertIn(b"Thank you", self.req("GET", f"/r/{self.token}?thanks=1")[2])
        for bad in ({"rating": "9"}, {"rating": "x"}, {}): self.assertEqual(self.post(f"/r/{self.token}/feedback", **bad)[0], 400)
        self.assertEqual(len(self.st.rows("client_feedback")), 1)

    def test_project_page_approvals_comments_and_cross_project_protection(self):
        d = ops.add_deliverable(self.db, self.p.id, "Homepage <b>design</b>", "link", "https://figma.example/x", visible=True); hidden = ops.add_deliverable(self.db, self.p.id, "Internal", visible=False)
        other = Project(name="Other"); self.db.save(other); foreign = ops.add_deliverable(self.db, other.id, "Foreign", visible=True)
        ptoken = self.srv.project_url(self.p.id).rsplit("/", 1)[1]
        s, _h, b = self.req("GET", "/p/" + ptoken); self.assertEqual(s, 200); self.assertIn(b"Website", b); self.assertIn(b"Homepage &lt;b&gt;design&lt;/b&gt;", b); self.assertNotIn(b"Internal", b); self.assertIn(self.rep["number"].encode(), b)       # escaped, hidden item absent, sent report listed
        self.assertEqual(self.post(f"/p/{ptoken}/decide", did=d["id"], decision="approved", feedback="Looks great")[0], 303); self.assertEqual(self.st.get("deliverables", d["id"])["status"], "approved")
        self.assertIn("Approved: Homepage", ops.public_changes(self.db, self.p.id)[0]["text"])
        for bad in (dict(did=foreign["id"], decision="approved"), dict(did=hidden["id"], decision="approved"), dict(did=d["id"], decision="maybe"), dict(did="zz", decision="approved")): self.assertEqual(self.post(f"/p/{ptoken}/decide", **bad)[0], 400)
        self.assertEqual(self.st.get("deliverables", foreign["id"])["status"], "pending")
        self.assertEqual(self.post(f"/p/{ptoken}/comment", text="Can we meet Tuesday?", kind="meeting_request")[0], 303); c = self.st.rows("client_comments")[0]; self.assertEqual((c["kind"], c["author"], c["text"]), ("meeting_request", "client", "Can we meet Tuesday?"))
        self.assertEqual(self.post(f"/p/{ptoken}/comment", text="  ", kind="comment")[0], 400); self.assertEqual(self.post(f"/p/{ptoken}/comment", text="x", kind="hack")[0], 400)
        self.assertEqual(self.post(f"/r/{ptoken}/feedback", rating="5")[0], 404)                                                                                            # a project link cannot post report feedback

    def test_pixel_counts_opens_limits_and_rate_limit(self):
        mailer.set_smtp(self.db, self.dir, "pw", host="h", from_email="me@b.co"); FakeSmtp.sent = []; FakeSmtp.fail_for = set()
        self.st.update("client_reports", self.rep["id"], status="approved"); mailer.send_report(self.db, self.dir, self.rep["id"], ["ann@acme.test"], portal=self.srv, smtp_factory=FakeSmtp)
        html = next(m for m, _t in FakeSmtp.sent).get_body(("html",)).get_content(); self.assertIn("/px/", html); self.assertIn("View the full report", html)
        pix = html.split("/px/")[1].split('"')[0]; s, h, b = self.req("GET", "/px/" + pix); self.assertEqual((s, h["Content-Type"], b[:3]), (200, "image/gif", b"GIF")); self.req("GET", "/px/" + pix)
        self.assertEqual(mailer.history(self.db)[0]["opened_count"], 2); self.assertEqual(self.req("GET", "/px/forged-token-value.gif")[0], 200)                    # a forged pixel is served but counts nothing
        self.assertEqual(self.post(f"/r/{self.token}/feedback", rating="5", comment="x" * 9000)[0], 413)
        self.srv.ctx.rate = 5; codes = [self.req("GET", "/healthz")[0] for _ in range(10)]; self.assertIn(429, codes)

    def test_loopback_only_unless_explicitly_allowed(self):
        with self.assertRaises(ValueError): PortalServer(str(self.dir / "t.db"), self.dir, host="0.0.0.0")
        lan = PortalServer(str(self.dir / "t.db"), self.dir, host="0.0.0.0", port=0, allow_lan=True); self.assertEqual(lan.host, "0.0.0.0")


if __name__ == "__main__":
    unittest.main()
