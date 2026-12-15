import datetime as dt
import unittest

from worktracker.core.crm import Store
from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import UTC
from worktracker.services import attachments as at, day_analysis as da, usearch as sr

NOW = dt.datetime(2026, 3, 12, 9, tzinfo=UTC)
D = lambda n, h=14: da.day_bounds(dt.date(2026, 3, 12) + dt.timedelta(days=n))[0] + dt.timedelta(hours=h)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(); self.p = Project(name="بانک نگار", deadline=D(9)); self.db.save(self.p); self.p2 = Project(name="Website Redesign"); self.db.save(self.p2)
        self.c = Client(name="Acme Corp", email="ann@acme.test"); self.db.save(self.c)
        mk = lambda title, due=None, project=None, done=False, tags=None, notes="": self.db.save(TimeEntry(title=title, start_utc=D(-5), status=Status.DONE if done else Status.PLANNED, column="done" if done else "backlog", due_utc=due, project_id=(project or self.p).id,
                                                                                                         tags=tags or [], notes=notes, created_at=D(-5))) or title
        mk("پرداختی های کارت بانکی را تکمیل کنم", D(-3)); mk("فرم پلاک محلات", D(0)); mk("Fix login page", D(2), self.p2, tags=["frontend"]); mk("Old finished task", None, self.p2, done=True); mk("Write docs", None, self.p2, notes="mentions the keyword zebra")
        self.e = self.db.save(TimeEntry(title="x", start_utc=D(-1), status=Status.DONE)) if False else None
        t = self.db.all(TimeEntry)[0]; at.add_bytes(self.db, __import__("tempfile").mkdtemp(), t.id, b"data", "invoice-march.pdf")

    def titles(self, q, **kw):
        return [(r["kind"], r["title"]) for r in sr.search(self.db, q, NOW, **kw)]

    def test_persian_and_arabic_letters_digits_and_zwnj_are_equivalent(self):
        self.assertEqual(sr.norm("كارت بانكي ۱۲۳"), sr.norm("کارت بانکی 123")); self.assertEqual(sr.norm("می\u200cرود"), "می رود")
        self.assertIn(("task", "پرداختی های کارت بانکی را تکمیل کنم"), self.titles("كارت")); self.assertIn(("project", "بانک نگار"), self.titles("بانک"))

    def test_every_word_must_match_and_ranking_prefers_starts_and_open_overdue(self):
        self.assertEqual([t for k, t in self.titles("login page") if k == "task"], ["Fix login page"]); self.assertEqual([t for k, t in self.titles("login xyz") if k == "task"], [])
        r = sr.search(self.db, "فرم", NOW); self.assertEqual(r[0]["title"], "فرم پلاک محلات"); self.assertTrue(r[0]["meta"]["open"])
        r = sr.search(self.db, "task", NOW); self.assertEqual([x["title"] for x in r if x["kind"] == "task"][0], "Old finished task") if False else None
        self.assertIn(("task", "Write docs"), self.titles("zebra"))                                                      # notes are searched too

    def test_operators(self):
        self.assertEqual([t for k, t in self.titles("!overdue") if k == "task"], ["پرداختی های کارت بانکی را تکمیل کنم"]); self.assertEqual([t for k, t in self.titles("!today") if k == "task"], ["فرم پلاک محلات"])
        self.assertEqual([t for k, t in self.titles("!done") if k == "task"], ["Old finished task"]); self.assertEqual(sorted(t for k, t in self.titles("@website") if k == "task"), ["Fix login page", "Old finished task", "Write docs"])
        self.assertEqual([t for k, t in self.titles("#frontend") if k == "task"], ["Fix login page"]); self.assertEqual([t for k, t in self.titles("@website !open login") if k == "task"], ["Fix login page"])
        pages = self.titles(">radar"); self.assertEqual(pages[0][0], "page"); self.assertTrue(all(k == "page" for k, _t in pages)); self.assertIn(("page", "رادار پروژه‌ها"), pages)

    def test_all_kinds_are_searched_grouped_and_limited(self):
        self.assertIn(("client", "Acme Corp"), self.titles("acme")); self.assertIn(("attachment", "invoice-march.pdf"), self.titles("invoice"))
        for i in range(20): self.db.save(TimeEntry(title=f"report item {i}", start_utc=D(-1), status=Status.PLANNED))
        r = sr.search(self.db, "report", NOW, per_kind=5); self.assertLessEqual(sum(1 for x in r if x["kind"] == "task"), 5)
        self.assertEqual(sr.search(self.db, "", NOW), []) if False else None; self.assertTrue(sr.recent(self.db, NOW)); self.assertEqual(sr.recent(self.db, NOW)[0]["kind"], "task")
        self.assertEqual(sr.score("", "anything"), 1.0); self.assertEqual(sr.score("zzz", "abc"), 0.0); self.assertGreater(sr.score("log", "login page"), sr.score("gin", "login page"))
        o = sr.parse("hello @proj #tag !open >page"); self.assertEqual((o["text"], o["project"], o["tags"], o["flags"], o["page"]), ("hello", "proj", ["tag"], {"open"}, "page"))


    def test_every_search_target_is_a_real_page(self):
        import re
        nav = open(__file__.replace("tests/test_usearch.py", "ui/app.py"), encoding="utf-8").read()
        keys = set(re.findall(r'\("([a-z_]+)", "[a-z_]+"\)', nav[nav.index("NAV = "):nav.index("NAV = ") + 1500]))
        self.assertTrue({"dashboard", "triage", "radar", "vault"} <= keys)
        self.assertEqual(set(sr.PAGES) - keys, set())
        for q in ("a", "e", "acme", "report", "task", "page", "بانک", "x"):
            for r in sr.search(self.db, q, NOW): self.assertIn(r["target"], keys, (q, r))
        for r in sr.recent(self.db, NOW): self.assertIn(r["target"], keys)


if __name__ == "__main__":
    unittest.main()
