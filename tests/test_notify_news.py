import datetime as dt
import http.server
import threading
import unittest

from worktracker.core.crm import Store
from worktracker.core.database import Database
from worktracker.core.models import Client, Project, Status, TimeEntry
from worktracker.core.persian import UTC, set_locale
from worktracker.services import day_analysis as da, news, notify_center as nc, nudges, project_health as ph

NOW = dt.datetime(2026, 3, 12, 8, tzinfo=UTC)                                  # 11:30 Tehran, a Thursday
at = lambda n, h=14: da.day_bounds(dt.date(2026, 3, 12) + dt.timedelta(days=n))[0] + dt.timedelta(hours=h)


class NotifyTests(unittest.TestCase):
    def setUp(self):
        set_locale("fa", "jalali"); self.db = Database(); self.p = Project(name="Site", deadline=at(20)); self.db.save(self.p)

    def task(self, title, due=None, **kw):
        e = TimeEntry(title=title, start_utc=at(-9), status=Status.PLANNED, project_id=self.p.id, due_utc=due, estimated_min=60, created_at=at(-9), **kw); self.db.save(e); return e

    def test_scan_finds_due_soon_overdue_client_wait_and_the_morning_digest(self):
        soon = self.task("deploy", NOW + dt.timedelta(minutes=40)); late = self.task("invoice", at(-4)); w = self.task("keys", at(5)); ph.set_blocked(self.db, w.id, "keys", "client", at(-5)); self.task("someday")
        keys = {c["key"]: c for c in nc.scan(self.db, NOW)}
        self.assertIn(f"due1h:{soon.id}", keys); self.assertEqual(keys[f"overdue:{late.id}"]["severity"], "high"); self.assertIn(f"clientwait:{w.id}", keys); self.assertTrue(any(k.startswith("today:") for k in keys))
        self.assertIn("پسر", keys[f"overdue:{late.id}"]["text"]); self.assertIn("invoice", keys[f"overdue:{late.id}"]["text"]); self.assertNotIn("someday", " ".join(c["text"] for c in keys.values()))
        nudges_tone = self.db.set_setting("notify_tone", "polite"); self.assertNotIn("پسر", {c["key"]: c for c in nc.scan(self.db, NOW)}[f"overdue:{late.id}"]["text"])
        set_locale("en", "gregorian"); self.assertIn("late", {c["key"]: c for c in nc.scan(self.db, NOW)}[f"overdue:{late.id}"]["text"])

    def test_each_alert_fires_once_then_repeats_with_patience_and_stops_when_read_or_dismissed(self):
        late = self.task("invoice", at(-4)); first = nc.deliver(self.db, NOW); self.assertEqual([r["key"] for r in first if r["kind"] == "overdue"], [f"overdue:{late.id}"])
        self.assertEqual([r for r in nc.deliver(self.db, NOW + dt.timedelta(hours=1)) if r["kind"] == "overdue"], [])
        rep = [r for r in nc.deliver(self.db, NOW + dt.timedelta(hours=24)) if r["kind"] == "overdue"]; self.assertEqual((len(rep), rep[0]["repeat_count"]), (1, 1))
        for h in (48, 72, 96, 120, 240): nc.deliver(self.db, NOW + dt.timedelta(hours=h))
        self.assertEqual(Store(self.db).rows("notifications", "key=?", (f"overdue:{late.id}",))[0]["repeat_count"], 4)                  # at most 4 repeats
        late2 = self.task("other", at(-6)); nc.deliver(self.db, NOW); row = Store(self.db).rows("notifications", "key=?", (f"overdue:{late2.id}",))[0]; nc.mark_read(self.db, row["id"], NOW)
        self.assertEqual([r for r in nc.deliver(self.db, NOW + dt.timedelta(hours=24)) if r["key"] == f"overdue:{late2.id}"], [])         # read: no more nagging

    def test_quiet_hours_and_mute_hold_back_popups_but_keep_the_inbox_and_critical_passes(self):
        self.task("late", at(-4)); self.p.budget = 100.0; self.p.rate_per_hour = 100.0; self.db.save(self.p)
        self.db.save(TimeEntry(title="work", start_utc=at(-2), end_utc=at(-2) + dt.timedelta(hours=2), duration_sec=7200, status=Status.DONE, project_id=self.p.id, billable=True))
        night = dt.datetime(2026, 3, 12, 20, tzinfo=UTC)                                           # 23:30 Tehran = quiet
        self.assertTrue(nc.in_quiet(self.db, night)); self.assertFalse(nc.in_quiet(self.db, NOW)); pops = nc.deliver(self.db, night)
        self.assertTrue(all(p["severity"] == "critical" for p in pops)); self.assertTrue(any(p["kind"] == "budget" for p in pops)); self.assertGreaterEqual(nc.unread_count(self.db), 2)      # held ones are still in the inbox
        nc.set_quiet(self.db, False); self.assertFalse(nc.in_quiet(self.db, night)); nc.set_quiet(self.db, True, "22:00", "07:00")
        with self.assertRaises(ValueError): nc.set_quiet(self.db, True, "25:00", "07:00")
        nudges.mute(self.db, 120, NOW); self.assertTrue(all(p["severity"] == "critical" for p in nc.deliver(self.db, NOW + dt.timedelta(minutes=1))))

    def test_snooze_dismiss_read_and_inbox_order(self):
        a = self.task("a", at(-4)); nc.deliver(self.db, NOW); rows = nc.inbox(self.db); self.assertTrue(rows); n0 = nc.unread_count(self.db); self.assertGreater(n0, 0)
        row = next(r for r in rows if r["key"] == f"overdue:{a.id}"); nc.snooze(self.db, row["id"], 30, NOW)
        self.assertEqual([r for r in nc.deliver(self.db, NOW + dt.timedelta(minutes=10)) if r["id"] == row["id"]], []); self.assertEqual([r["id"] for r in nc.deliver(self.db, NOW + dt.timedelta(minutes=31)) if r["id"] == row["id"]], [row["id"]])
        with self.assertRaises(ValueError): nc.snooze(self.db, row["id"], 0)
        nc.dismiss(self.db, row["id"], NOW); self.assertNotIn(row["id"], [r["id"] for r in nc.inbox(self.db)]); self.assertIn(row["id"], [r["id"] for r in nc.inbox(self.db, include_dismissed=True)])
        self.assertGreater(nc.mark_all_read(self.db, NOW), -1); self.assertEqual(nc.unread_count(self.db), 0)
        self.assertEqual([r for r in nc.deliver(self.db, NOW + dt.timedelta(days=1)) if r["key"] == f"overdue:{a.id}"], [])                   # a dismissed alert never comes back


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>
<item><title>Python 3.14 released</title><link>https://example.com/py</link><guid>g1</guid><pubDate>Thu, 12 Mar 2026 06:00:00 GMT</pubDate><description>&lt;p&gt;Faster &lt;b&gt;JIT&lt;/b&gt; and more.&lt;script&gt;x()&lt;/script&gt;&lt;/p&gt;</description></item>
<item><title>Rust tips</title><link>javascript:alert(1)</link><guid>g2</guid><pubDate>Wed, 11 Mar 2026 06:00:00 GMT</pubDate><description>safe</description></item></channel></rss>"""
ATOM_FEED = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom post</title><id>a1</id><link href="https://example.com/atom"/><updated>2026-03-12T05:00:00Z</updated><summary>hello</summary></entry></feed>"""


class NewsTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(); news.ensure_defaults(self.db); self.src = Store(self.db).rows("news_sources")[0]

    def test_rss_and_atom_parsing_html_stripping_and_link_validation(self):
        r = news.parse_feed(RSS); self.assertEqual([i["title"] for i in r], ["Python 3.14 released", "Rust tips"]); self.assertEqual(r[0]["summary"], "Faster JIT and more."); self.assertEqual(r[0]["link"], "https://example.com/py"); self.assertEqual(r[1]["link"], "")
        self.assertEqual(r[0]["published"], dt.datetime(2026, 3, 12, 6, tzinfo=UTC)); a = news.parse_feed(ATOM_FEED)[0]; self.assertEqual((a["title"], a["link"], a["published"].hour), ("Atom post", "https://example.com/atom", 5))
        for bad in (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title></item></channel></rss>', b"not xml at all", b"<rss><channel><item><title>x"):
            with self.assertRaises(news.NewsError): news.parse_feed(bad)
        for u in ("ftp://x.com/f", "javascript:1", "http://", "file:///etc/passwd", "x" * 600): 
            with self.assertRaises(news.NewsError): news.safe_url(u)

    def test_refresh_dedupes_isolates_failures_and_keeps_bookmarks(self):
        calls = []
        def fetcher(url):
            calls.append(url)
            if "dev.to" in url: raise OSError("offline")
            return RSS if "hnrss" in url else ATOM_FEED
        r = news.refresh(self.db, fetcher, NOW); self.assertEqual(len(r["errors"]), 1); self.assertIn("DEV Community", r["errors"]); self.assertGreaterEqual(r["new"], 2)
        again = news.refresh(self.db, fetcher, NOW); self.assertEqual(again["new"], 0)                                      # nothing is stored twice
        hn = news.items(self.db, source_id=self.src["id"]); self.assertEqual(len(hn), 2); self.assertEqual(hn[0]["title"], "Python 3.14 released"); self.assertEqual(news.unread_count(self.db), r["new"])
        news.set_flag(self.db, hn[0]["id"], read=1, bookmarked=1); self.assertEqual(len(news.items(self.db, unread=True)), r["new"] - 1); self.assertEqual([i["title"] for i in news.items(self.db, bookmarked=True)], ["Python 3.14 released"])
        self.assertEqual([i["title"] for i in news.items(self.db, query="rust")], ["Rust tips"]); self.assertEqual(len(news.digest(self.db, 5)), 5 if r["new"] >= 5 else r["new"] - 1)
        with self.assertRaises(news.NewsError): news.set_flag(self.db, hn[0]["id"], bogus=1)
        old = NOW + dt.timedelta(days=90); news.refresh(self.db, lambda u: b"<rss><channel></channel></rss>", old); self.assertEqual([i["title"] for i in news.items(self.db)], ["Python 3.14 released"])   # old items go, the bookmarked one stays
        self.assertEqual(news.mark_all_read(self.db), 0)

    def test_sources_and_refresh_schedule_and_a_real_http_server(self):
        with self.assertRaises(news.NewsError): news.add_source(self.db, "dup", self.src["url"])
        with self.assertRaises(news.NewsError): news.add_source(self.db, " ", "https://ok.example/feed")
        s = news.add_source(self.db, "Local", "http://127.0.0.1:1/feed", "fa"); self.assertEqual(s["lang"], "fa"); news.remove_source(self.db, s["id"]); self.assertEqual(Store(self.db).rows("news_sources", "name='Local'"), [])
        self.assertTrue(news.due_for_refresh(self.db, 3, NOW)); self.db.set_setting("news_last_refresh", NOW.isoformat()); self.assertFalse(news.due_for_refresh(self.db, 3, NOW + dt.timedelta(hours=1))); self.assertTrue(news.due_for_refresh(self.db, 3, NOW + dt.timedelta(hours=4)))
        self.db.set_setting("news_enabled", False); self.assertFalse(news.due_for_refresh(self.db, 3, NOW + dt.timedelta(days=2))); self.db.set_setting("news_enabled", True)

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self_):
                body = RSS if self_.path == "/rss" else b"x" * (news.MAX_BYTES + 10)
                self_.send_response(200); self_.send_header("Content-Length", str(len(body))); self_.end_headers(); self_.wfile.write(body)
            def log_message(self_, *a): pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]; self.assertEqual(len(news.parse_feed(news.http_fetch(f"http://127.0.0.1:{port}/rss"))), 2)
            with self.assertRaises(news.NewsError): news.http_fetch(f"http://127.0.0.1:{port}/huge")
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
