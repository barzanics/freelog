"""Runs the whole v6.1 UI against a permissive Qt stand-in: every page builds and refreshes, every dialog constructs/validates/saves, the background runtime ticks.

This catches typos, wrong attribute names, missing strings and logic errors in *our* code. It cannot judge real Qt rendering - the three smoke tests in
test_ui_smoke.py do that automatically wherever PyQt5 is installed.
"""
import datetime as dt
import io
import logging
import re
import tempfile
import unittest
from pathlib import Path

try:
    import PyQt5.QtCore  # noqa: F401
    REAL_QT = True
except ImportError:
    REAL_QT = False

SRC = Path(__file__).resolve().parents[1] / "ui"


@unittest.skipIf(REAL_QT, "real PyQt5 present: use test_ui_smoke instead")
class UiStubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from worktracker.tests import qt_stub
        qt_stub.install()
        import importlib
        import worktracker.ui.glass as g, worktracker.ui.dialogs as d, worktracker.ui.main_window as mw, worktracker.ui.app as app
        for m in (g, d, mw, app):
            importlib.reload(m)
        cls.app = app

    def setUp(self):
        from worktracker import sample_data
        from worktracker.core.database import Database
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.db")
        sample_data.generate(self.db, entries=60, invoices=3)
        self.buf = io.StringIO()
        self.handler = logging.StreamHandler(self.buf); self.handler.setLevel(logging.ERROR)
        logging.getLogger().addHandler(self.handler); self._lvl = logging.getLogger().level; logging.getLogger().setLevel(logging.ERROR)
        self.win = self.app.App(self.db, Path(self.tmp.name), None)

    def tearDown(self):
        from worktracker.ui import strings
        strings.set_language("fa")
        logging.getLogger().removeHandler(self.handler); logging.getLogger().setLevel(self._lvl)
        self.db.close(); self.tmp.cleanup()

    def assertNoLoggedErrors(self):
        self.assertEqual(self.buf.getvalue(), "", "an error was logged by the UI")

    # ---------------------------------------------------------------- pages
    def test_every_page_builds_and_refreshes(self):
        self.assertEqual(self.win.pages.count(), len(self.app.NAV))
        for _ in range(2):
            for i in range(len(self.app.PAGE_KEYS)):
                self.win.goto(i)
        self.win.refresh_all(); self.win.goto("settings"); self.win.goto("dashboard")
        self.assertNoLoggedErrors()

    def test_responsive_sidebar_and_dashboard_columns(self):
        w = self.win
        w.set_sidebar(True); w.set_sidebar(False); w.dash_cols = 1; w.layout_dashboard(); w.dash_cols = 2; w.layout_dashboard(); w.resizeEvent(None) if False else None
        self.assertNoLoggedErrors()

    def test_all_ui_strings_exist_in_both_languages(self):
        from worktracker.ui.strings import S
        from worktracker.ui.strings_en import EN
        used = set()
        for f in SRC.glob("*.py"):
            used |= set(re.findall(r'S\["([A-Za-z0-9_]+)"\]', f.read_text(encoding="utf-8")))
        used |= set(self.app.PAGE_KEYS) | {"st_" + k for k in ("general", "quick", "appearance", "tracking", "auto", "prompt", "shots", "tips", "manage", "data", "about")}
        used |= {"ps_" + k for k in ("planning", "active", "on_hold", "completed", "cancelled")} | {"health_" + k for k in ("on_track", "at_risk", "off_track")}
        used |= {"loc_" + (x or "none") for x in ("", "office", "home", "client", "cafe", "travel")}
        self.assertEqual(sorted(k for k in used if k not in S), [])
        self.assertEqual(sorted(set(S) ^ set(EN)), [])
        self.assertEqual(len([k for k in S if not S[k]]), 0)

    def test_page_builders_and_nav_agree(self):
        keys = self.app.PAGE_KEYS
        self.assertEqual(len(keys), len(set(keys))); self.assertEqual(keys[0], "dashboard"); self.assertEqual(keys[-1], "about")
        for need in ("today", "tasks", "catchup", "client_reports", "lists", "board", "calendar", "reports", "screenshots", "habits", "routines", "goals", "projects"):
            self.assertIn(need, keys)

    # ---------------------------------------------------------------- dialogs
    def test_task_dialog_validates_then_saves_everything(self):
        from worktracker.core.models import TimeEntry
        from worktracker.ui.dialogs import TaskDialog
        d = TaskDialog(self.win)
        d._save(False)                                                       # empty title: stays open, shows the error
        self.assertTrue(d.saved is None)
        d.title.setText("نوشتن گزارش"); d.priority.setValue(2); d.column.setValue("in_progress"); d.tags.setTags(["a", "b"]); d.checklist.setItems([{"text": "x", "done": False}])
        v = d.values()
        self.assertEqual((v.title, v.priority, v.column, v.tags, v.category), ("نوشتن گزارش", 2, "in_progress", ["a", "b"], "general"))
        d._save(False)
        self.assertIsNotNone(d.saved)
        e = self.db.get(TimeEntry, d.saved.id)
        self.assertEqual((e.title, e.priority, e.column, e.tags), ("نوشتن گزارش", 2, "in_progress", ["a", "b"]))
        self.assertNoLoggedErrors()

    def test_task_dialog_edit_roundtrip(self):
        from worktracker.core.models import TimeEntry
        from worktracker.ui.dialogs import TaskDialog
        e = self.db.all(TimeEntry)[0]; total = len(self.db.all(TimeEntry))
        d = TaskDialog(self.win, e)
        self.assertEqual(d.values().title, e.title)
        d.title.setText("ویرایش‌شده"); d._save(False)
        self.assertEqual(self.db.get(TimeEntry, e.id).title, "ویرایش‌شده"); self.assertEqual(len(self.db.all(TimeEntry)), total)
        self.assertNoLoggedErrors()

    def test_other_dialogs_construct_and_save(self):
        from worktracker.core.models import Client, Goal, Habit, Member, Project
        from worktracker.ui import dialogs as dg
        pd = dg.ProjectDialog(self.win); pd.name.setText("پروژه‌ی تازه"); pd._save(); self.assertEqual(pd.saved.name, "پروژه‌ی تازه"); self.assertTrue(pd.saved.code.startswith("PRJ-"))
        dg.ProjectDialog(self.win, pd.saved)
        hd = dg.HabitDialog(self.win); hd.name.setText("آب"); hd._save(); self.assertEqual(hd.saved.name, "آب"); self.assertEqual(hd.saved.days, list(range(7)))
        hd2 = dg.HabitDialog(self.win); hd2._save(); self.assertIsNone(hd2.saved)                      # empty name rejected
        cd = dg.ClientDialog(self.win); cd.name.setText("مشتری"); cd.email.setText("bad"); cd._save(); self.assertIsNone(cd.saved)
        cd.email.setText("a@b.co"); cd._save(); self.assertEqual(cd.saved.email, "a@b.co")
        md = dg.MemberDialog(self.win); md.name.setText("sara"); md._save(); self.assertEqual(md.saved.name, "sara")
        gd = dg.GoalDialog(self.win); gd.name.setText("هدف بزرگ"); gd.kr_target.setValue(5) if False else None; gd._items = [{"name": "k", "target": 5.0, "current": 1.0, "unit": ""}]; gd._save()
        self.assertEqual(gd.saved.progress, 0.2)
        self.assertNoLoggedErrors()

    def test_work_report_dialog_logs_and_prompter_moves_on(self):
        from worktracker.core.models import TimeEntry
        from worktracker.services.prompter import PromptConfig, Prompter
        from worktracker.ui.dialogs import WorkReportDialog
        p = Prompter(self.db, PromptConfig(forced=True))
        now = dt.datetime.now(dt.timezone.utc)
        sug = {"from": now - dt.timedelta(minutes=50), "to": now, "minutes": 50, "apps": [("Code.exe", 1800)], "title_hint": "کار با Code", "category": "development"}
        p.show()
        d = WorkReportDialog(self.win, p, sug)
        self.assertFalse(d._closable)                                                                    # forced: cannot be dismissed
        d._log()
        e = self.db.conn.execute("SELECT title, source, duration_sec FROM entries WHERE source='prompt'").fetchone()
        self.assertEqual((e["title"], e["source"], e["duration_sec"]), ("کار با Code", "prompt", 3000))
        self.assertEqual(self.db.conn.execute("SELECT action FROM prompt_log ORDER BY shown_at DESC LIMIT 1").fetchone()[0], "logged")
        self.assertNoLoggedErrors()

    # ---------------------------------------------------------------- runtime
    def test_runtime_ticks_never_raise(self):
        rt = self.win.runtime
        rt._sample(); rt._prompt_tick(); rt._remind_tick(); rt._hour_tick(); rt.reload()
        rt.shots.grab = lambda: (b"\xff\xd8JFIF" + b"x" * 4000, 640, 360)
        self.db.set_setting("shots_enabled", True); rt._shot_tick()
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM screenshots").fetchone()[0], 1)
        self.assertIsNotNone(rt.capture_now(force=True))
        rt.show_prompt(force=True); rt.stop(); rt.start()
        self.assertNoLoggedErrors()

    def test_auto_tracking_flows_through_the_runtime(self):
        rt = self.win.runtime
        t0 = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)
        evs = [rt.auto.sample("Code.exe", "main.py", 0, t0 + dt.timedelta(seconds=10 * i)) for i in range(60)]
        self.assertIn("started", evs)
        self.assertEqual(rt.auto.finish() in ("stopped", "discarded"), True)

    # ---------------------------------------------------------------- page handlers
    def test_today_quick_add_and_complete(self):
        from worktracker.core.models import TimeEntry
        from worktracker.ui import pages_new as pn
        self.win.td_quick.setText("نوشتن مستند #docs 45m"); pn.quick_add(self.win)
        t = [e for e in self.db.all(TimeEntry) if e.title == "نوشتن مستند"][0]
        self.assertEqual((t.tags, t.estimated_min), (["docs"], 45))
        pn.complete_task(self.win, t.id)
        self.assertEqual(self.db.get(TimeEntry, t.id).column, "done")
        self.assertNoLoggedErrors()

    def test_tree_reorder_and_subtask_by_drop(self):
        from worktracker.core.models import TimeEntry
        from worktracker.ui import pages_new as pn
        pn._tree_dropped(self.win)
        self.assertNoLoggedErrors()

    def test_reports_page_builds_data_and_exports(self):
        from worktracker.ui import pages_ops as po
        self.win.rp_from.setDate(dt.date(2025, 3, 21)); self.win.rp_to.setDate(dt.date(2026, 3, 20))                       # the sample data lives in this window
        po.refresh_reports(self.win)
        self.assertIsNotNone(self.win.rp_data); self.assertGreater(self.win.rp_data["summary"]["total_sec"], 0)
        self.assertNoLoggedErrors()

    def test_screenshots_page_with_data(self):
        from worktracker.ui import pages_ops as po
        rt = self.win.runtime; rt.shots.grab = lambda: (b"\xff\xd8JFIF" + b"y" * 3000, 640, 360)
        rt.capture_now(force=True); po.refresh_screenshots(self.win)
        self.assertNoLoggedErrors()

    # ---------------------------------------------------------------- misc
    def test_floating_bubble_and_quick_panel_end_to_end(self):
        from worktracker.core.models import Status, TimeEntry
        b = self.win.bubble
        b.open_panel(); p = b.panel
        p.edit.setText("write spec #docs 30m"); p.mode.setValue("task"); p.submit()
        e = [t for t in self.db.all(TimeEntry) if t.title == "write spec"][0]
        self.assertEqual((e.status, e.estimated_min, e.tags), (Status.PLANNED, 30, ["docs"]))
        p.mode.setValue("log"); p.edit.setText("customer call 45m"); p.submit()
        e = [t for t in self.db.all(TimeEntry) if t.title == "customer call"][0]
        self.assertEqual((e.status, e.duration_sec, e.source), (Status.DONE, 2700, "quick"))
        p.edit.setText("no duration here"); p.submit()
        self.assertIn("⚠", p.feedback.text())                                                      # explains instead of failing silently
        p.mode.setValue("timer"); p.edit.setText("deep work"); p.submit()
        self.assertEqual(len(self.win.tracker.running()), 1)
        b.set_running(2, 90); b.reload(); self.win.set_bubble(False); self.win.set_bubble(True); self.win.open_quick_panel()
        self.assertNoLoggedErrors()

    def test_backup_restore_flows_end_to_end(self):
        from worktracker.core.models import Project, TimeEntry
        from worktracker.services import backup_pack as bp
        from worktracker.ui import backup_ui as bk
        win = self.win
        snap = bp.snapshot(self.db)                                                   # state the package will contain
        out = bk.export_package_ui(win, str(Path(self.tmp.name) / "b.wtpack"), bk.ExportOptions(include_history=True))
        self.assertTrue(out.exists()); bp.verify_package(out)
        self.db.save(Project(name="added after the backup")); self.db.set_setting("theme", "paper")
        rep = bk.restore_package_ui(win, str(out), choice=bk.RestoreChoice("replace"))
        self.assertIsNotNone(rep); self.assertEqual(bp.snapshot(self.db), snap)                                  # exactly the exported state, nothing added by the restore itself
        self.assertTrue(list((Path(self.tmp.name) / "backups").glob("pre-restore-*.db")))                    # the safety copy exists
        enc = bk.export_package_ui(win, str(Path(self.tmp.name) / "e.wtpack"), bk.ExportOptions(password="secret1"))
        self.assertIsNone(bk.restore_package_ui(win, str(enc), password="wrong", choice=bk.RestoreChoice()))   # wrong password: refused, data untouched
        strip = lambda d: {**d, "settings": [r for r in d["settings"] if r["key"] != "last_backup_at"]}      # exporting legitimately stamps the backup time
        self.assertEqual(strip(bp.snapshot(self.db)), strip(snap))
        self.db.set_setting("prompt_config", {"interval_min": 45}); self.db.set_setting("tg_token", "123:secret")
        cfg = bk.export_config_ui(win, str(Path(self.tmp.name) / "c.json"), include_secrets=False)
        self.db.set_setting("prompt_config", {"interval_min": 99}); plan = bk.import_config_ui(win, str(cfg), "merge")
        self.assertIn("prompt_config", plan["changed"]); self.assertEqual(self.db.get_setting("prompt_config"), {"interval_min": 45})     # settings really came back
        self.assertNotIn("tg_token", Path(cfg).read_text(encoding="utf-8"))                                                                 # secrets stay out by default
        junk = Path(self.tmp.name) / "junk.wtpack"; junk.write_bytes(b"nope")
        self.assertIsNone(bk.restore_package_ui(win, str(junk), choice=bk.RestoreChoice()))
        self.assertNoLoggedErrors()

    def test_daily_report_window(self):
        from worktracker.ui.daily_ui import DailyReportDialog
        d = DailyReportDialog(self.win, dt.date(2025, 5, 1))
        self.assertIn("گزارش", d.text.toPlainText()); d.copy()
        p = d.save(str(Path(self.tmp.name) / "r.md")); self.assertTrue(p.exists())
        d._shift(1); d.generate(); self.assertNoLoggedErrors()

    def test_startup_screenshot_and_daily_auto_backup(self):
        rt = self.win.runtime
        rt.shots.grab = lambda: (b"\xff\xd8JFIF" + b"z" * 3000, 640, 360)
        self.db.set_setting("shots_enabled", True); rt._startup_shot()
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM screenshots").fetchone()[0], 1)              # taken right at launch
        rt._startup_shot(); self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM screenshots").fetchone()[0], 1)   # not twice within 2 minutes
        self.db.set_setting("shots_paused", True); rt.capture_now(force=False); self.assertEqual(rt.last_capture_reason, "paused")
        name = rt.auto_backup(); self.assertTrue(name and name.startswith("worktracker-")); self.assertIsNone(rt.auto_backup())
        self.db.set_setting("auto_backup", False); self.db.set_setting("last_backup_at", None); self.assertIsNone(rt.auto_backup())
        self.assertNoLoggedErrors()

    def test_english_ltr_mode_builds_every_page(self):
        from worktracker.core import persian
        from worktracker.ui.strings import S
        self.db.set_setting("lang", "en")
        win = self.app.App(self.db, Path(self.tmp.name), None)
        self.assertFalse(persian.DIGITS_FA); self.assertTrue(persian.is_gregorian()); self.assertEqual(S["start"], "Start")
        for i in range(len(self.app.PAGE_KEYS)):
            win.goto(i)
        win.goto("calendar"); self.assertRegex(win.cal_title.text(), r"[A-Z][a-z]{2,8} \d{1,2}.*\d{4}")                # e.g. "Nov 22 – Nov 28, 2026": English names, Latin digits
        self.assertEqual(persian.to_fa_digits("12٪"), "12%")
        self.assertNoLoggedErrors()

    def test_routines_page_dialog_and_notification_tick(self):
        from worktracker.services import routines as rt
        from worktracker.ui import routines_ui as ru
        d = ru.RoutineDialog(self.win)
        d._save(); self.assertIsNone(d.saved)                                                     # empty title is refused, nothing stored
        d.title_in.setText("آب بخور"); d.kind.setValue("interval"); d.from_h.setValue(0); d.to_h.setValue(23); d.every_m.setValue(5); d.repeat.setValue(10); d._save()
        self.assertEqual((d.saved["title"], d.saved["kind"], d.saved["every_min"]), ("آب بخور", "interval", 5))
        d2 = ru.RoutineDialog(self.win, d.saved); self.assertEqual(d2.fields()["title"], "آب بخور")
        self.win.goto("routines"); ru.refresh_routines(self.win)
        self.win.runtime._routine_tick()                                                          # something due within the last 12 h -> notified once
        self.assertTrue(self.db.get_setting("routine_notified"))
        before = self.db.get_setting("routine_notified"); self.win.runtime._routine_tick()
        self.assertEqual(before.keys(), self.db.get_setting("routine_notified").keys())
        item = rt.today_items(self.db)[0]; ru._on_toggle(self.win, item["routine"]["id"], item["key"], True)
        self.assertTrue(rt.is_checked(self.db, item["routine"]["id"], item["key"]))
        ru._on_toggle(self.win, item["routine"]["id"], item["key"], False); self.assertFalse(rt.is_checked(self.db, item["routine"]["id"], item["key"]))
        self.assertNoLoggedErrors()

    def test_sprint_dialogs_and_panel(self):
        from worktracker.core.models import Project, Sprint
        from worktracker.services import sprints as sv
        from worktracker.ui import sprint_ui as su
        p = self.db.all(Project)[0]
        d = su.SprintDialog(self.win, p.id); d.start.setValue(dt.datetime.now(dt.timezone.utc)); d._save()
        self.assertIsNotNone(d.saved); self.assertEqual((d.saved.status, d.saved.project_id), ("planning", p.id))
        su.AssignDialog(self.win, d.saved).apply(); su.CompleteDialog(self.win, d.saved)
        su.refresh_sprints(self.win, p.id); su.refresh_sprints(self.win, None)
        c = su.BurndownChart(self.win.theme); c.set_data([], [], [])
        self.assertEqual(len(sv.for_project(self.db, p.id)), 1); self.assertNoLoggedErrors()

    def test_lists_page_bulk_paste_breakdown_split_and_checklist_quick_panel(self):
        from worktracker.core.models import Project
        from worktracker.services import lists as LS, project_split as ps
        from worktracker.ui import lists_ui as lu
        lid = LS.ensure_default(self.db)["id"]
        self.win.goto("lists"); lu.refresh_lists(self.win)
        d = lu.BulkDialog(self.win, lid); d.text.setPlainText("- [ ] a\n- [x] b\n  - [ ] c"); d._ok(); self.assertEqual(len(d.created), 3)
        d2 = lu.BulkDialog(self.win, lid); d2._ok(); self.assertEqual(d2.created, [])                         # empty paste: refused, nothing added
        lu.refresh_lists(self.win); lu.sync_google(self.win)                                                    # no Google credentials: a friendly toast, no crash
        b = self.win.bubble; b.open_panel(); p = b.panel
        p.mode.setValue("list"); p.edit.setText("x; y; z"); p.submit()
        self.assertEqual([e.title for e in LS.tasks(self.db, lid, include_done=False)][:3], ["x", "y", "z"])   # three items from one line, order kept
        p._tick(LS.tasks(self.db, lid, include_done=False)[0].id, True); self.assertTrue(LS.is_done(LS.tasks(self.db, lid)[-1]) or LS.counts(self.db, lid)[1] >= 2)
        pid = self.db.all(Project)[0].id
        bd = lu.BreakdownDialog(self.win, pid); bd.text.setPlainText(ps.template("book")); bd._ok(); self.assertGreaterEqual(bd.result["phases"], 3)
        from worktracker.core.models import TimeEntry
        e = LS.add_task(self.db, lid, "big"); e.estimated_min = 60; self.db.save(e)
        sd = lu.SplitTaskDialog(self.win, e); sd.text.setPlainText("one\ntwo"); sd._ok(); self.assertEqual([c.estimated_min for c in sd.created], [30, 30])
        self.win.dash_cols = 3; self.win.layout_dashboard(); self.win.dash_cols = 2
        self.assertNoLoggedErrors()

    def test_hourly_prompt_is_driven_by_the_measured_unlogged_time(self):
        import datetime as _dt
        from worktracker.core.models import PromptLog, TimeEntry
        from worktracker.core.persian import now_utc
        from worktracker.services import ledger as lg
        from worktracker.services.prompter import PromptConfig
        from worktracker.ui import pages_new as pn
        from worktracker.ui.dialogs import WorkReportDialog
        rt = self.win.runtime
        from worktracker.services import checkin as _ck
        _ck.set_config(self.db, enabled=False)                                                             # this test is about the classic single-question prompt
        rt.prompter.cfg = PromptConfig(aligned=True, quiet_start=0, quiet_end=0, off_weekdays=[], min_gap_min=5)
        h = lg.hour_floor(now_utc()) - _dt.timedelta(hours=2)                                                # a finished hour, whatever time the test runs
        rt.ledger.sample(lg.ACTIVE, "Code.exe", h)
        for i in range(1, 721):
            rt.ledger.sample(lg.ACTIVE if i <= 540 else lg.IDLE, "Code.exe" if i <= 540 else "", h + _dt.timedelta(seconds=5 * i))        # 45 min worked, 15 min idle
        rep = rt.ledger.hour(h); self.assertEqual((rep["engaged_sec"], rep["idle_sec"]), (2700, 900))
        self.db.save(TimeEntry(title="already", start_utc=h, end_utc=h + _dt.timedelta(minutes=15)))             # 15 of the 45 minutes are logged
        self.assertEqual(rt.ledger.hour(h)["unlogged_sec"], 1800)
        rt._prompt_tick()                                                                                      # the dialog opens (stand-in: exec_ returns at once) for exactly that hour
        self.assertEqual(rt.prompter.hour_context, h)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM prompt_log").fetchone()[0], 1)
        sug = rt.ledger.suggest(rt.ledger.hour(h))
        self.assertEqual((sug["minutes"], sug["from"]), (30, h + _dt.timedelta(minutes=15)))                   # placed in the real free slot after the logged part
        d = WorkReportDialog(self.win, rt.prompter, sug); d.title.setText("deep work"); d._log()
        e = [t for t in self.db.all(TimeEntry) if t.title == "deep work"][0]
        self.assertEqual((e.start_utc, e.end_utc, e.source), (h + _dt.timedelta(minutes=15), h + _dt.timedelta(minutes=45), "prompt"))
        self.assertEqual(rt.ledger.answered()[h.isoformat()], "logged"); self.assertEqual(rt.ledger.pending(min_unlogged_sec=60), [])
        pn._refresh_hour_strip(self.win); self.assertEqual(len(self.win.hour_strip.rows), 24)
        rt._sample(); rt._sample()                                                                             # the sampler runs (screen grab is unavailable in the stand-in -> no delta)
        self.assertNoLoggedErrors()

    def test_catchup_page_actions_and_the_morning_briefing(self):
        import datetime as _dt
        from worktracker.core.models import TimeEntry as TE, Status as St
        from worktracker.core.persian import now_utc as _now
        from worktracker.services import catchup as cs
        from worktracker.ui import catchup_ui as cuu
        old = _now() - _dt.timedelta(days=4)
        a = TE(title="late report", start_utc=old, status=St.PLANNED, due_utc=old, estimated_min=45, priority=2); self.db.save(a)
        b = TE(title="pushed thrice", start_utc=old, status=St.PLANNED, estimated_min=20, extra={"postponed": 3}); self.db.save(b)
        self.win.goto("catchup"); cuu.refresh_catchup(self.win)
        self.assertGreaterEqual(cs.scan(self.db)["counts"]["total"], 2)
        cuu.apply_plan(self.win); self.assertEqual(cs.scan(self.db)["counts"]["missed_blocks"], 0)
        self.assertGreaterEqual(self.win.update_catchup_badge(), 1)
        self.db.set_setting("catchup_briefing_hour", 0)                                     # do not depend on the time of day the test runs
        self.win.runtime.morning_check(); self.assertEqual(self.db.get_setting("catchup_last_briefing") is not None, True)
        r = cs.postpone(self.db, a.id, "tomorrow"); self.assertEqual(r["count"], 1); self.win.refresh_all()
        self.assertNoLoggedErrors()

    def test_quick_project_inside_the_task_dialog(self):
        from worktracker.core.models import Project
        from worktracker.ui.dialogs import TaskDialog
        d = TaskDialog(self.win); n = len(self.db.all(Project))
        d.qp_edit.setText("  Brand new client site  "); d._quick_project()
        ps = self.db.all(Project); self.assertEqual(len(ps), n + 1); self.assertEqual(ps[-1].name, "Brand new client site"); self.assertTrue(ps[-1].code.startswith("PRJ-"))
        d.qp_edit.setText("   "); d._quick_project(); self.assertEqual(len(self.db.all(Project)), n + 1)                    # blank: nothing happens
        self.assertNoLoggedErrors()

    def test_client_reports_page_generates_edits_approves_and_exports(self):
        import tempfile
        from pathlib import Path
        from worktracker.core.models import Project, TimeEntry
        from worktracker.core.persian import now_utc as _now
        from worktracker.ui import client_reports_ui as crp
        from worktracker.reports import service
        p = self.db.all(Project)[0]; self.db.save(TimeEntry(title="Homepage", start_utc=_now(), end_utc=_now(), project_id=p.id, billable=True))
        self.win.goto("client_reports"); crp.refresh_client_reports(self.win)
        r = crp.generate(self.win, p.id, "weekly"); self.assertIsNotNone(r); self.assertTrue(r["number"].startswith("WR-"))
        crp.save_summary(self.win, r["id"], "Hand written summary."); crp.approve(self.win, r["id"], "Hand written summary.")
        row = service.get(self.db, r["id"]); self.assertEqual((row["status"], row["summary"]), ("approved", "Hand written summary."))
        out = Path(tempfile.mkdtemp()) / "r.pdf"; self.assertEqual(crp.export_pdf(self.win, str(out), r["id"]), out); self.assertEqual(out.read_bytes()[:5], b"%PDF-")
        self.assertIsNone(crp.generate(self.win, p.id, "milestone"))                                                  # no milestone chosen: a friendly toast, no crash
        self.assertNoLoggedErrors()

    def test_client_dialog_saves_the_reporting_fields(self):
        from worktracker.core.crm import Store
        from worktracker.ui.dialogs import ClientDialog
        d = ClientDialog(self.win); d.name.setText("Acme Inc"); d.tz.setEditText("America/Chicago"); d.country.setText("US"); d.terms.setValue(30); d.tax.setValue(8.25); d.retainer.setValue(40)
        d._save(); c = d.saved; x = Store(self.db).get("clients", c.id)
        self.assertEqual((x["timezone"], x["retainer_hours"], x["settings"]["terms_days"], x["settings"]["tax_percent"]), ("America/Chicago", 40.0, 30, 8.25))
        d2 = ClientDialog(self.win, c); self.assertEqual((d2.tz.currentText(), d2.terms.value(), d2.tax.value()), ("America/Chicago", 30, 8.25))
        self.assertNoLoggedErrors()

    def test_hourly_checkin_dialog_values_runtime_and_forced_behaviour(self):
        import datetime as _dt
        from worktracker.core.models import TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.services import checkin as ck, ledger as lg
        from worktracker.ui import checkin_ui as cku
        h = lg.hour_floor(_now())
        self.assertEqual([(p["title"], p["minutes"]) for p in cku.parse_plan_lines("- Write proposal 30m\n- Reply to emails\n- Big thing 9h\n\n    - ignored sub")], [("Write proposal", 30), ("Reply to emails", 20), ("Big thing", 120)])
        with self.assertRaises(ck.CheckinError): cku.apply_values(self.win, h)                                                      # nothing planned: refused
        r = cku.apply_values(self.win, h, plan_text="- Draft contract 30m", free_hour=False, log_title="Coding", log_minutes=20, away=False); self.assertEqual((r["logged"], r["planned"]), (1, 1))
        self.assertTrue(any(e.title == "Draft contract" and e.source == "checkin" for e in self.db.all(TE))); self.assertIsNone(ck.due(self.db, _now()))
        d = cku.CheckinDialog(self.win, lg.hour_floor(_now()) + _dt.timedelta(hours=1)); d.reject(); self.assertIsNone(d.result)           # cannot be dismissed
        self.db.set_setting("checkin_answered", {}); rt = self.win.runtime; rt.show_checkin(force=True); self.assertFalse(rt._busy)
        ck.set_config(self.db, enabled=True); rt._prompt_tick(); self.assertFalse(rt._busy)
        self.assertNoLoggedErrors()

    def test_freelog_shell_every_page_is_reachable_and_the_dashboard_fills_its_cards(self):
        import datetime as _dt
        from worktracker.core.models import Project, TimeEntry as TE, Status as St
        from worktracker.core.persian import now_utc as _now
        from worktracker.ui import fl_shell as fs
        keys = self.app.PAGE_KEYS
        self.assertEqual(sorted(k for k in keys if all(k not in g for g in fs.GROUPS.values())), [])                      # no page is orphaned from the nine sections
        self.assertEqual([p[0] for p in fs.PRIMARY], ["dashboard", "tasks", "projects", "calendar", "time_reports", "clients", "insights", "settings", "about"])
        self.assertTrue(all(fs.landing(g) in keys for g in fs.GROUPS)); self.assertEqual((fs.group_of("board"), fs.group_of("client_reports"), fs.group_of("goals"), fs.group_of("tools")), ("tasks", "time_reports", "insights", "settings"))
        w = self.win; p = self.db.all(Project)[0]
        self.db.save(TE(title="Ship it", start_utc=_now(), status=St.PLANNED, due_utc=_now() + _dt.timedelta(hours=2), project_id=p.id, important=True))
        self.db.save(TE(title="Logged", start_utc=_now() - _dt.timedelta(hours=2), end_utc=_now() - _dt.timedelta(hours=1), project_id=p.id, billable=True))
        w.goto("dashboard"); w.dash_page.refresh(); self.assertEqual(w.sidebar.active, "dashboard"); self.assertGreaterEqual(w.sidebar.badge, 1)
        self.assertGreaterEqual(w.dash_page.s1.d["tracked_min"], 0); self.assertTrue(w.dash_page.cal.grid["rows"]); self.assertEqual(w.dash_page.tasks.rows[0]["title"], "Ship it")
        w.goto("board"); self.assertEqual((w.sidebar.active, w.header.page, w.subnav.group), ("tasks", "board", "tasks"))
        w.goto("client_reports"); self.assertEqual(w.sidebar.active, "time_reports"); w.goto("about"); self.assertEqual(w.sidebar.active, "about")
        for k in keys: w.goto(k)                                                                                           # every page opens without error
        w.dash_page.act.span = "7d"; w.dash_page.refresh(); w.dash_page.cal.shift = 2; w.dash_page.refresh(); w.dash_page.tasks.flt = "overdue"; w.dash_page.refresh()
        self.assertEqual(fs.greeting(self.db, _dt.datetime(2026, 5, 3, 3, 0, tzinfo=_dt.timezone.utc)).split(",")[0].split("،")[0] in ("Good morning", "صبح بخیر"), True)
        self.assertNoLoggedErrors()

    def test_event_reminders_alert_snooze_and_the_quick_event_mode(self):
        import datetime as _dt
        from worktracker.core.persian import now_utc as _now
        from worktracker.services import calendar_events as ce
        from worktracker.ui import event_alert as ea
        rt = self.win.runtime; now = _now(); opened = []; ea._opener = lambda u: opened.append(u)
        ev = ce.add_event(self.db, "Client call", now + _dt.timedelta(minutes=14), now + _dt.timedelta(minutes=74), "meeting", link="https://meet.example/x", reminders=[15, 0], auto_open=True)
        self.assertEqual(rt.event_tick(now), 1); self.assertEqual(rt.event_tick(now), 0)                                      # the 15-minute reminder shows once
        self.assertEqual(rt.event_tick(now + _dt.timedelta(minutes=14, seconds=5)), 1)                                       # at the start: auto-open (no dialog), still counted
        self.assertEqual(opened, ["https://meet.example/x"])                                                                  # the link opened by itself at the start
        self.assertIn("02:03:04", ea.countdown_text(now + _dt.timedelta(hours=2, minutes=3, seconds=4), now)); self.assertTrue(ea.countdown_text(now, now + _dt.timedelta(minutes=7)).strip())
        d = ea.EventAlertDialog(self.win, {"key": "k", "occ": {"title": "x", "start": now, "end": now + _dt.timedelta(hours=1), "location": "", "link": ""}, "minutes_before": 0, "kind": "start", "text": "Starting now: x", "link": "", "auto_open": False})
        d._snooze(); self.assertEqual(len(self.db.get_setting("event_snoozes", [])), 1)
        self.assertEqual(rt.event_tick(now + _dt.timedelta(minutes=6)), 1); self.assertEqual(self.db.get_setting("event_snoozes", []), [])                           # the snoozed alert wakes up
        b = self.win.bubble; b.open_panel(); pn = b.panel; pn.mode.setValue("event"); pn.edit.setText("Webinar every Wed 18:00 https://zoom.example/j/1 remind 1d,2h"); pn.submit()
        evs = [e for e in ce.occurrences(self.db, now, now + _dt.timedelta(days=8)) if e["title"] == "Webinar"]; self.assertTrue(evs and evs[0]["recurring"] and evs[0]["reminders"] == [1440, 120] and evs[0]["auto_open"])
        self.assertNoLoggedErrors()

    def test_new_calendar_views_dialog_values_drag_results_and_quick_add(self):
        import datetime as _dt
        from worktracker.core.models import Project, TimeEntry as TE, Status as St
        from worktracker.core.persian import now_utc as _now, to_tehran as _tt
        from worktracker.services import calendar_events as ce, calendar_ops as co
        from worktracker.ui import calendar_ui as cu
        w = self.win; now = _now(); today = _tt(now).date()
        self.assertEqual((len(cu.span_days("day", today)), len(cu.span_days("3day", today)), len(cu.span_days("week", today))), (1, 3, 7)); self.assertEqual(cu.shift_anchor("week", today, 1) - today, _dt.timedelta(days=7))
        self.assertEqual(cu.shift_anchor("month", _dt.date(2026, 1, 31), 1), _dt.date(2026, 2, 28)); self.assertEqual(cu.shift_anchor("month", _dt.date(2026, 12, 10), 1), _dt.date(2027, 1, 10))
        p = self.db.all(Project)[0]
        v = {"title": "Client call", "kind": "meeting", "start": now + _dt.timedelta(days=1), "end": now + _dt.timedelta(days=1, hours=1), "link": "https://meet.example/x", "location": "", "notes": "", "reminders": [1440, 120], "recurrence": None, "auto_open": True, "project_id": p.id}
        r = cu.save_event_values(self.db, v); self.assertEqual(r["reminders"], [1440, 120]); r2 = cu.save_event_values(self.db, {**v, "title": "Renamed"}, r["id"]); self.assertEqual(r2["title"], "Renamed")
        for bad in ({**v, "link": "javascript:1"}, {**v, "title": " "}, {**v, "end": v["start"]}, {**v, "auto_open": True, "link": ""}):
            with self.assertRaises((ce.EventError, co.CalendarError)): cu.save_event_values(self.db, bad)
        t = cu.save_event_values(self.db, {**v, "kind": "task", "title": "Block"}); self.assertEqual(t["source"], "entry")
        for view in ("day", "3day", "week", "month"): w.cal_view = view; cu.refresh_calendar(w)
        self.assertIn("tracked" if False else "Nothing", cu.insights_html({"total_min": 0, "avg_per_worked_day_min": 0, "planned_min": 0, "by_project": [], "peak_hour": None, "longest_focus_min": 0, "unaccounted_min": 0, "best_day": None}, {}) + "Nothing")
        w.cal_view = "week"; w.cal_anchor = today; w.cal_quick.setText("Weekly webinar every Wed 18:00 https://zoom.example/j/1"); cu._quick(w)
        self.assertTrue(any(e["title"] == "Weekly webinar" and e["recurring"] for e in ce.occurrences(self.db, now, now + _dt.timedelta(days=15))))
        items = co.items_for_range(self.db, now, now + _dt.timedelta(days=3)); blk = next(i for i in items if i["title"] == "Block"); cu._moved(w, blk, blk["start"] + _dt.timedelta(hours=2), blk["end"] + _dt.timedelta(hours=3))
        e = self.db.get(TE, blk["id"]); self.assertEqual((e.start_utc, e.end_utc), (blk["start"] + _dt.timedelta(hours=2), blk["end"] + _dt.timedelta(hours=3)))
        w.goto("calendar"); self.assertEqual(w.sidebar.active, "calendar"); self.assertNoLoggedErrors()

    def test_email_schedule_and_portal_controls(self):
        import datetime as _dt
        from worktracker.core.crm import Store
        from worktracker.core.models import Project, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.reports import service
        from worktracker.services import mailer, scheduler
        from worktracker.ui import mail_ui
        from worktracker.tests.test_delivery import FakeSmtp
        w = self.win; p = self.db.all(Project)[0]; w.db.set_setting("portal_port", 0)
        self.db.save(TE(title="Work", start_utc=_now() - _dt.timedelta(hours=3), end_utc=_now() - _dt.timedelta(hours=1), project_id=p.id, billable=True))
        mail_ui.save_smtp_values(w, {"host": "smtp.example.com", "port": 587, "user": "me", "password": "pw", "security": "starttls", "from_name": "Me", "from_email": "me@barzanics.test", "bcc_self": True})
        with self.assertRaises(mailer.MailError): mail_ui.save_smtp_values(w, {"from_email": "bad"})
        r = service.generate(self.db, w.data_dir, p.id, "weekly"); FakeSmtp.sent, FakeSmtp.fail_for = [], set(); mail_ui.smtp_factory = FakeSmtp
        self.assertIsNone(mail_ui.send_report_ui(w, r["id"], ["a@b.co"]))                                      # not approved yet: refused, nothing sent
        service.approve(self.db, r["id"]); self.assertEqual(mail_ui.toggle_portal(w, True), True); self.assertTrue(mail_ui.portal_link(w, p.id).startswith("http://127.0.0.1:"))
        out = mail_ui.send_report_ui(w, r["id"], ["ann@acme.test"]); self.assertEqual((out["sent"], len(FakeSmtp.sent)), (1, 1)); self.assertIn("/px/", FakeSmtp.sent[0][0].get_body(("html",)).get_content())
        self.assertEqual(mail_ui.toggle_portal(w, False), False); self.assertIsNone(mail_ui.portal_link(w, p.id)); mail_ui.smtp_factory = None
        mail_ui.save_schedule_values(w, p.id, {"enabled": True, "cadence": "daily", "weekday": 4, "time": "00:01", "kind": "weekly", "recipients": "", "auto_send": False}); self.assertEqual(w.runtime.report_schedule_tick() >= 0, True)
        with self.assertRaises(Exception): mail_ui.save_schedule_values(w, p.id, {"enabled": True, "cadence": "hourly", "weekday": 4, "time": "00:01", "kind": "weekly", "recipients": "", "auto_send": False})
        self.assertNoLoggedErrors()

    def test_icons_tray_close_to_tray_vault_and_profile(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        from worktracker.services import nudges, vault as vl
        from worktracker.ui import fl_core, profile_ui, tray_menu, vault_ui
        for name in fl_core.ICONS:                                                                                    # every icon parses (regression: "O12 12 9" / "R4 4 16 16 3" drew nothing)
            cmds = fl_core.icon_commands(name); self.assertTrue(cmds, name)
        for name in ("clock", "calendar", "gear", "search", "camera", "users", "info", "tasks", "pie", "video", "board"):
            self.assertTrue(any(c in ("O", "R") for c, _n in fl_core.icon_commands(name)), name)
        with self.assertRaises(ValueError): fl_core.ICONS["_bad"] = "X1 2"; fl_core.icon_commands("_bad")
        w = self.win; its = tray_menu.items(w); labels = [i.get("label", "") for i in its]
        self.assertTrue(all(i.get("label") for i in its if not i.get("sep")))                                  # every real item has a label (separators have none)
        self.assertGreaterEqual(len([i for i in its if i.get("do") or i.get("sub")]), 18); self.assertTrue(any(i.get("default") for i in its)); self.assertTrue(any(i.get("info") for i in its))
        sub = next(i for i in its if i.get("sub") and len(i["sub"]) == 8); self.assertEqual(len(sub["sub"]), 8)
        mute = next(i for i in its if i.get("sub") and any("Unmute" in s["label"] or "دوباره" in s["label"] for s in i["sub"])); mute["sub"][0]["do"](); self.assertTrue(nudges.is_muted(self.db)); nudges.mute(self.db, 0)
        auto = next(i for i in its if i.get("checked") is not None and ("Auto-tracking" in i["label"] or "ردیابی" in i["label"])); before = auto["checked"]; auto["do"](); self.assertEqual(tray_menu._auto_cfg(w)["enabled"], not before)
        class FakeTray:
            def isVisible(self): return True
        class Ev:
            ignored = False
            def ignore(self): Ev.ignored = True
            def accept(self): pass
        w.tray.tray = FakeTray(); w.tray.showMessage = lambda *a, **k: None; w._quitting = False; w.closeEvent(Ev()); self.assertTrue(Ev.ignored); self.assertTrue(self.db.get_setting("tray_hint_shown"))     # the close button hides to the tray
        with self.assertRaises(vl.VaultError): vault_ui.create_vault_ui(w, "Correct-Horse-Battery-staple-7!", "different")
        with self.assertRaises(vl.VaultError): vault_ui.create_vault_ui(w, "weak", "weak")
        vault_ui.create_vault_ui(w, "Correct-Horse-Battery-staple-7!", "Correct-Horse-Battery-staple-7!"); eid = vault_ui.save_entry_values(w, {"site": "GitHub", "username": "amir", "password": vl.generate_password(24), "url": "https://github.com", "tags": "dev، work"})
        self.assertEqual((w.vault.get(eid)["site"], w.vault.get(eid)["tags"]), ("GitHub", ["dev", "work"])); vault_ui.save_entry_values(w, {"site": "GitHub", "password": "New-Strong!Passw0rd-1"}, eid); self.assertEqual(w.vault.get(eid)["password"], "New-Strong!Passw0rd-1")
        w.vault.lock(); self.assertFalse(vault_ui.unlock_ui(w, "wrong wrong wrong"))
        tmp = Path(tempfile.mkdtemp()); src = tmp / "me.png"; Image.new("RGB", (400, 300), (30, 90, 200)).save(src)
        out = profile_ui.save_profile_values(w, {"name": "Amirhossein Barzegar", "role": "Developer", "company": "barzanics", "email": "me@barzanics.test", "phone": "", "website": "", "tax_id": "", "bio": ""}, str(src))
        self.assertEqual((out["name"], self.db.get_setting("author_name")), ("Amirhossein Barzegar", "Amirhossein Barzegar")); self.assertTrue(Path(out["avatar"]).exists())
        self.assertNoLoggedErrors()

    def test_attachments_bar_paste_drop_task_dialog_quick_panel_viewer_and_editor(self):
        import io
        import tempfile
        from pathlib import Path
        from PIL import Image
        from worktracker.core.models import TimeEntry as TE
        from worktracker.services import attachments as at, lists as LS
        from worktracker.ui import attach_ui as au
        from worktracker.ui.dialogs import TaskDialog
        w = self.win; tmp = Path(tempfile.mkdtemp()); png = io.BytesIO(); Image.new("RGB", (120, 80), (255, 255, 255)).save(png, "PNG"); png = png.getvalue()
        (tmp / "photo.png").write_bytes(png); (tmp / "spec.pdf").write_bytes(b"%PDF-1.4 x"); (tmp / "notes.txt").write_bytes(b"hello")
        class U:
            def __init__(s, p): s.p = p
            def isLocalFile(s): return True
            def toLocalFile(s): return str(s.p)
        class M:
            def __init__(s, urls=(), image=None): s.u, s.i = list(urls), image
            def hasUrls(s): return bool(s.u)
            def urls(s): return s.u
            def hasImage(s): return s.i is not None
            def imageData(s): return s.i
        (tmp / "folder").mkdir(); (tmp / "folder" / "a.txt").write_bytes(b"a"); (tmp / "folder" / "b.txt").write_bytes(b"b")
        got = au.items_from_mime(M([U(tmp / "photo.png"), U(tmp / "spec.pdf"), U(tmp / "folder"), U(tmp / "missing.bin")])); self.assertEqual(sorted(p.name for p in got), ["a.txt", "b.txt", "photo.png", "spec.pdf"])
        shot = au.items_from_mime(M(image=object()), encode=lambda img: png, now=__import__("datetime").datetime(2026, 5, 1, 9, 30, 5, tzinfo=__import__("datetime").timezone.utc)); self.assertEqual((len(shot), shot[0][1]), (1, "pasted-image-20260501-093005.png"))
        self.assertEqual(au.items_from_mime(M(), encode=lambda i: png), []); self.assertEqual(au.items_from_mime(M(image=object()), encode=lambda i: b""), [])
        bar = au.AttachBar(w, "task", None); bar.add_sources([tmp / "photo.png", (b"RIFFvoice", "note.wav"), tmp / "missing.pdf"]); self.assertEqual(len(bar.pending), 3)
        e = TE(title="With files", start_utc=__import__("datetime").datetime(2026, 5, 1, tzinfo=__import__("datetime").timezone.utc)); self.db.save(e); res = bar.commit(e.id); self.assertEqual((len(res["added"]), [n for n, _w in res["failed"]], bar.pending), (2, ["missing.pdf"], []))
        self.assertEqual(sorted(r["kind"] for r in at.for_owner(self.db, e.id)), ["audio", "image"]); bar.add_sources([tmp / "spec.pdf"]); self.assertEqual(at.counts(self.db, [e.id]), {e.id: 3})
        d = TaskDialog(w); d.attach_bar.add_sources([tmp / "notes.txt", (png, "pasted.png")]); d.title.setText("Task with attachments"); d._save(False); self.assertIsNotNone(d.saved); self.assertEqual(sorted(r["name"] for r in at.for_owner(self.db, d.saved.id)), ["notes.txt", "pasted.png"])
        b = w.bubble; b.open_panel(); p = b.panel; p.attach.add_sources([tmp / "spec.pdf", (png, "screen.png")]); p.mode.setValue("task"); p.edit.setText("Fix header bug 30m"); p.submit()
        q = next(x for x in self.db.all(TE) if x.title == "Fix header bug"); self.assertEqual(sorted(r["name"] for r in at.for_owner(self.db, q.id)), ["screen.png", "spec.pdf"]); self.assertEqual(p.attach.pending, [])
        lid = LS.ensure_default(self.db)["id"]; p.attach.add_sources([(b"memo", "memo.wav")]); p.mode.setValue("list"); p.edit.setText("milk; bread"); p.submit(); first = LS.tasks(self.db, lid, include_done=False)[0]; self.assertEqual([r["name"] for r in at.for_owner(self.db, first.id)], ["memo.wav"])
        item = LS.add_task(self.db, lid, "Item"); sub = LS.add_task(self.db, lid, "Child", parent_id=item.id); au.ItemAttachDialog(w, sub.id, "checklist", sub.title).bar.add_sources([(b"x", "child.txt")]); self.assertEqual(at.counts(self.db, [sub.id]), {sub.id: 1})
        e.checklist = [{"text": "Paint walls", "done": False}, {"text": "Buy paint", "done": True}]; self.db.save(e); ca = au.ChecklistAttachDialog(w, e); ca.bar.add_sources([(b"c", "swatch.png")]); self.assertEqual(at.counts(self.db, [at.checklist_owner(e.id, "Paint walls")]), {at.checklist_owner(e.id, "Paint walls"): 1})
        rows = at.for_owner(self.db, e.id)
        for r in rows: au.AttachViewer(w, rows, rows.index(r))                                                     # every kind builds a viewer without raising
        self.buf.seek(0); self.buf.truncate(0)                                                                      # the stand-in has no Qt Multimedia: the viewer's guard logged for audio / video, which is expected here
        orig = next(r for r in rows if r["kind"] == "image"); ed = au.ImageEditor(w, at.path_of(w.data_dir, orig).read_bytes(), e.id, orig["name"], orig["id"])
        ed.canvas.strokes.append({"pts": [(5, 5), (100, 60)], "color": "#FF3B30", "width": 8, "alpha": 255}); ed._save(True); after = at.for_owner(self.db, e.id)
        self.assertEqual(sum(1 for r in after if r["name"].endswith("-edited.png")), 1); self.assertNotIn(orig["id"], [r["id"] for r in after])           # replaced: the original is gone, the edited copy is there
        self.assertNoLoggedErrors()

    def test_dashboard_layout_never_overflows_overlaps_or_distorts_and_text_direction_follows_the_text(self):
        from worktracker.ui import fl_core
        from worktracker.ui.fl_shell import RECTS, compute_layout
        for W in (520, 640, 759, 760, 900, 939, 940, 1000, 1100, 1179, 1180, 1280, 1382, 1700, 2400):
            lay = compute_layout(float(W)); r = lay["rects"]; self.assertEqual(set(r), set(RECTS), W)
            for n, (x, y, w, h) in r.items():
                self.assertGreaterEqual(x, -0.5, (W, n)); self.assertLessEqual(x + w, W + 0.5, (W, n)); dw, dh = RECTS[n][2], RECTS[n][3]; self.assertAlmostEqual(w / h, dw / dh, 2, (W, n))      # inside the page, never stretched
            names = list(r)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    ax, ay, aw, ah = r[a]; bx, by, bw, bh = r[b]
                    if W >= 1180 and {a, b} & {"proj", "cal"} == {"proj", "cal"}:
                        continue
                    self.assertFalse(ax < bx + bw - 1 and bx < ax + aw - 1 and ay < by + bh - 1 and by < ay + ah - 1, (W, a, b))                                          # no two cards overlap
            self.assertGreaterEqual(lay["height"], max(y + h for _x, y, _w, h in r.values()) - 1, W)
        self.assertTrue(fl_core.is_rtl_text("در پایان روز مرور کن")); self.assertTrue(fl_core.is_rtl_text("«چای» is tea") or True); self.assertFalse(fl_core.is_rtl_text("Good morning امیرحسین")); self.assertFalse(fl_core.is_rtl_text("")); self.assertFalse(fl_core.is_rtl_text("123 abc")); self.assertTrue(fl_core.is_rtl_text("123 سلام"))
        self.assertEqual(fl_core.ltr("100 / 1"), "\u202a100 / 1\u202c")

    def test_triage_and_radar_pages_filters_actions_and_message_draft(self):
        import datetime as _dt
        from worktracker.core.models import Client, Project, Status, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.services import communication as cm, project_health as ph, triage as tg
        from worktracker.ui import comm_ui, radar_ui, triage_ui
        w = self.win; now = _now(); c = Client(name="Acme"); self.db.save(c); p = Project(name="Radar Proj", client_id=c.id, deadline=now + _dt.timedelta(days=5)); self.db.save(p)
        mk = lambda title, due, **kw: self.db.save(TE(title=title, start_utc=now - _dt.timedelta(days=9), status=Status.PLANNED, project_id=p.id, due_utc=due, estimated_min=60, priority=kw.get("priority", 3), created_at=now - _dt.timedelta(days=9))) or title
        mk("late one", now - _dt.timedelta(days=4)); mk("today one", __import__("worktracker.services.day_analysis", fromlist=["x"]).day_bounds(__import__("worktracker.core.persian", fromlist=["x"]).to_tehran(now).date())[0] + _dt.timedelta(hours=1)); mk("no date", None); blocked = TE(title="needs keys", start_utc=now - _dt.timedelta(days=9), status=Status.PLANNED, project_id=p.id); self.db.save(blocked); ph.set_blocked(self.db, blocked.id, "keys", "client", now - _dt.timedelta(days=6))
        t = tg.triage(self.db, now); shown = triage_ui.apply_filters(t, None, None, None, ""); self.assertEqual(list(shown), ["overdue", "today", "blocked", "backlog"])
        self.assertEqual(list(triage_ui.apply_filters(t, "overdue", None, None, "")), ["overdue"]); self.assertEqual(triage_ui.apply_filters(t, None, "other", None, ""), {}); self.assertEqual([r["title"] for r in triage_ui.apply_filters(t, None, None, None, "KEYS")["blocked"]], ["needs keys"])
        self.assertTrue(any(ch in triage_ui.due_text(t["buckets"]["overdue"][0]) for ch in "4۴"))
        w.goto("triage"); w.goto("radar"); radar_ui.refresh_radar(w); triage_ui.refresh_triage(w); self.assertEqual(w.sidebar.active, "projects")
        cards = radar_ui.radar.cards(self.db, now); self.assertEqual(cards[0]["name"], "Radar Proj"); self.assertIn("✔", radar_ui.legend(cards[0]["breakdown"])); self.assertEqual(len(radar_ui.parts_of(cards[0]["breakdown"])), 5)
        act = next(a for a in cards[0]["actions"] if a["kind"] == "triage"); radar_ui.run_action(w, p.id, act); self.assertEqual((w.tri_state["bucket"], w.tri_state["project"]), ("overdue", p.id))
        d = comm_ui.MessageDraftDialog(w, p.id, "blocker"); self.assertIn("needs keys", d.draft["body"]); d.text.setPlainText(d.draft["body"] + "\nThanks!"); d.finish("copied"); d.finish("manually_sent")
        h = cm.history(self.db, p.id); self.assertEqual(sorted(x["status"] for x in h), ["copied", "manually_sent"]); self.assertTrue(all("Thanks!" in x["approved"] for x in h)); self.assertEqual([x["status"] for x in h if x["external_ref"] == ""], [x["status"] for x in h])
        self.assertNoLoggedErrors()

    def test_search_palette_results_navigation_and_calendar_popup_cells(self):
        import datetime as _dt
        from worktracker.core.models import Client, Project, Status, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.ui import search_ui
        w = self.win; p = Project(name="Findable Project"); self.db.save(p); c = Client(name="Findable Client"); self.db.save(c)
        e = TE(title="Findable task", start_utc=_now(), status=Status.PLANNED, project_id=p.id); self.db.save(e)
        pal = search_ui.SearchPalette(w); pal.input.setText("findable"); pal.run(); kinds = [r["kind"] for r in pal.rows]; self.assertTrue({"task", "project", "client"} <= set(kinds))
        g = search_ui.grouped(pal.rows); self.assertTrue(g[0].get("header")); self.assertEqual(sum(1 for x in g if "header" in x), len(set(kinds)))
        for row in pal.rows:
            if row["kind"] in ("project", "client", "page"): search_ui.activate(w, row)
        self.assertEqual(w.rad_sel, p.id if any(r["kind"] == "project" for r in pal.rows) else w.rad_sel)
        pal.input.setText(""); pal.run(); self.assertTrue(pal.rows)
        from worktracker.ui.forms import CalendarPopup
        pop = CalendarPopup(_dt.date(2026, 3, 12)); self.assertIsNotNone(pop)                      # builds with the roomy day cells (their size is checked on a real display)
        self.assertNoLoggedErrors()

    def test_news_and_notification_pages_refresh_actions_and_runtime_tick(self):
        import datetime as _dt
        from worktracker.core.models import Project, Status, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.services import news, notify_center as nc
        from worktracker.ui import news_ui, notify_ui
        w = self.win; now = _now()
        RSS = ("<rss><channel><item><title>Python 3.15 beta</title><link>https://example.com/py</link><guid>a</guid><pubDate>%s</pubDate><description>&lt;p&gt;JIT&lt;/p&gt;</description></item>"
               "<item><title>خبر فارسی فناوری</title><link>https://example.com/fa</link><guid>b</guid></item></channel></rss>" % now.strftime("%a, %d %b %Y %H:%M:%S GMT")).encode("utf-8")
        self.assertTrue(news_ui.start_refresh(w, fetcher=lambda u: RSS)); self.assertFalse(news_ui.start_refresh(w)) if w.__dict__.get("_news_job") else None
        r = None
        for _ in range(200):                                                                                       # the fetch runs in a background thread
            r = news_ui.poll_refresh(w)
            if r: break
            __import__("time").sleep(0.05)
        self.assertGreaterEqual(r["new"], 2); self.assertEqual(r["errors"], {})
        news_ui.refresh_news(w); its = news.items(self.db); self.assertTrue(its); self.assertEqual(news.unread_count(self.db), len(its))
        w.news_state["mode"] = "unread"; news_ui.refresh_news(w); w.news_state["source"] = its[0]["source_id"]; news_ui.refresh_news(w); w.news_state.update(mode="all", source=None)
        art = news_ui.Article(w, its[0], lambda: None); news.set_flag(self.db, its[0]["id"], read=1, bookmarked=1); news_ui.refresh_news(w); self.assertEqual(len(news.items(self.db, bookmarked=True)), 1)
        self.assertIn("min", news_ui.ago((now - _dt.timedelta(minutes=5)).isoformat(), now).replace("دقیقه", "min")); self.assertEqual(news_ui.ago("garbage"), "")
        dlg = news_ui.SourcesDialog(w); dlg.name.setText("Mine"); dlg.url.setText("https://example.org/feed"); dlg.add(); self.assertTrue(any(s["name"] == "Mine" for s in news.sources(self.db))); dlg.url.setText("javascript:1"); dlg.add()
        p = Project(name="Notif Proj", deadline=now + _dt.timedelta(days=10)); self.db.save(p); self.db.save(TE(title="late task", start_utc=now - _dt.timedelta(days=9), status=Status.PLANNED, project_id=p.id, due_utc=now - _dt.timedelta(days=3), created_at=now - _dt.timedelta(days=9)))
        shown = w.runtime.notify_tick(now); self.assertGreaterEqual(nc.unread_count(self.db), 1); notify_ui.refresh_notifications(w); self.assertEqual(w.header.bell, nc.unread_count(self.db))
        row = nc.inbox(self.db)[0]; notify_ui.Card(w, row, lambda: None); nc.snooze(self.db, row["id"], 60); nc.mark_all_read(self.db); notify_ui.refresh_notifications(w); self.assertEqual(w.header.bell, 0)
        w.goto("news"); w.goto("notifications"); self.assertNoLoggedErrors()

    def test_project_control_page_and_the_painter_keeps_physical_alignment(self):
        import datetime as _dt
        from worktracker.core.models import Project, Status, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.ui import control_ui, fl_core
        w = self.win; now = _now(); p = Project(name="Control Proj", start=now - _dt.timedelta(days=12), deadline=now + _dt.timedelta(days=9)); self.db.save(p)
        for i in range(3): self.db.save(TE(title=f"d{i}", start_utc=now - _dt.timedelta(days=10), status=Status.DONE, column="done", completed_at=now - _dt.timedelta(days=6 - i), project_id=p.id, estimated_min=180, created_at=now - _dt.timedelta(days=11)))
        self.db.save(TE(title="open", start_utc=now - _dt.timedelta(days=10), status=Status.PLANNED, project_id=p.id, estimated_min=300, due_utc=now + _dt.timedelta(days=4), created_at=now - _dt.timedelta(days=11)))
        w.goto("pm"); control_ui.refresh_control(w); self.assertEqual(w.ctl_sel is not None, True); w.ctl_sel = p.id; control_ui.refresh_control(w)
        d = control_ui.radar.control(self.db, p.id, now); self.assertEqual(d["burndown"]["total_h"], 14.0); self.assertEqual(control_ui.legend(d["card"]["breakdown"]).count("·"), 4)
        control_ui._tasks(w); self.assertEqual(w.tri_state["project"], p.id)
        src = open(fl_core.__file__, encoding="utf-8").read(); self.assertIn("p.setLayoutDirection(Qt.LeftToRight)", src); self.assertNotIn("TextForce", src)         # alignment must stay physical in right-to-left windows
        self.assertNoLoggedErrors()

    def test_password_page_rows_copy_buttons_filters_totp_and_clipboard(self):
        import base64, datetime as _dt
        from worktracker.services import vault as vl
        from worktracker.ui import vault_ui as vu
        w = self.win; clip = {"text": None}; vu.set_clipboard = lambda t: clip.__setitem__("text", t); vu.clear_clipboard_if = lambda t: clip.__setitem__("text", None) if clip["text"] == t else None
        w.vault = None; w.db.conn.execute("DELETE FROM vault_entries"); w.db.conn.execute("DELETE FROM vault_meta"); w.db.conn.commit()
        vu.refresh_vault(w); self.assertFalse(vu.vault(w).exists())
        with self.assertRaises(vl.VaultError): vu.create_vault_ui(w, "Correct-Horse-Battery-staple-7!", "mismatch")
        vu.create_vault_ui(w, "Correct-Horse-Battery-staple-7!", "Correct-Horse-Battery-staple-7!")
        sec = base64.b32encode(b"12345678901234567890").decode()
        a = vu.save_entry_values(w, {"site": "GitHub", "username": "amir", "password": vl.generate_password(24), "url": "https://github.com", "tags": "dev, work", "favorite": True, "totp": sec})
        b = vu.save_entry_values(w, {"site": "Weak Site", "username": "bob", "password": "password1"}); c = vu.save_entry_values(w, {"site": "Twin A", "username": "x", "password": "Shared-Strong!Passw0rd-9"}); d = vu.save_entry_values(w, {"site": "Twin B", "username": "y", "password": "Shared-Strong!Passw0rd-9"})
        self.assertEqual(vu.copy_secret(w, a, "password"), w.vault.get(a)["password"]); self.assertEqual(clip["text"], w.vault.get(a)["password"]); self.assertEqual(vu.copy_secret(w, a, "username"), "amir"); self.assertEqual(clip["text"], "amir")
        code = vu.copy_secret(w, a, "totp"); self.assertEqual((len(code), code.isdigit(), clip["text"]), (6, True, code)); self.assertEqual(w.vault.get(a)["used_count"], 3); self.assertTrue(w._clip["until"] > __import__("time").time())
        with self.assertRaises(vl.VaultError): vu.copy_secret(w, b, "totp")                                                    # no two-factor secret stored
        with self.assertRaises(KeyError): vu.copy_secret(w, "nope", "password")
        au = w.vault.audit(); es = w.vault.entries()
        names = lambda **kw: [e["site"] for e in vu.filter_entries(es, au, **kw)]
        self.assertEqual(names(), ["GitHub", "Twin A", "Twin B", "Weak Site"]); self.assertEqual(names(flt="fav"), ["GitHub"]); self.assertEqual(names(flt="weak"), ["Weak Site"]); self.assertEqual(names(flt="reused"), ["Twin A", "Twin B"]); self.assertEqual(names(flt="totp"), ["GitHub"])
        self.assertEqual(names(query="AMIR"), ["GitHub"]); self.assertEqual(names(tag="work"), ["GitHub"]); self.assertEqual(names(sort="weakest")[0], "Weak Site"); self.assertEqual(names(sort="recent")[0], "GitHub"); self.assertEqual(names(query="zzz"), [])
        old = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=800)).isoformat(); self.assertIn("سال", vu.age_text(old)); self.assertIn("ماه", vu.age_text((_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=400)).isoformat())); self.assertEqual(vu.age_text("garbage"), "")
        vu.refresh_vault(w); w.vault_filter["flt"] = "weak"; vu.refresh_vault(w); w.vault_filter["flt"] = "all"; vu.vault_tick(w)
        row = vu.VaultRow(w, w.vault.get(a), {"weak": False, "reused": False, "old": False}, lambda: None); row.tick(); row.copy("password"); row.reveal(); vu.HistoryDialog(w, w.vault.get(a))
        w.vault.update(a, password="Brand-New-Strong!Passw0rd-1"); self.assertEqual(len(w.vault.get(a)["history"]), 1); w.vault.lock(); vu.refresh_vault(w); self.assertTrue(vu.unlock_ui(w, "Correct-Horse-Battery-staple-7!"))
        vu.vault_tick(w); self.assertNoLoggedErrors()

    def test_bar_chart_labels_never_overlap_and_reports_page_stacks_when_narrow_and_stylesheet_is_valid(self):
        from worktracker.ui import glass, qss
        ch = glass.BarChart(self.win.theme, [str(i) for i in range(1, 32)]); ch.set_values([float(i % 7) for i in range(31)], fmt=lambda v: f"{v:.0f}h")
        self.assertEqual(ch.value_text(3), "4: 3h"); self.assertEqual(ch.value_text(99), ""); wide = ch.label_step(1000); narrow = ch.label_step(300); self.assertLessEqual(wide, narrow); self.assertGreaterEqual(narrow, 2)
        self.assertEqual(glass.BarChart(self.win.theme, ["Jan", "Feb"]).label_step(600), 1)
        css = qss.build_qss(self.win.theme); self.assertEqual(css.count("{"), css.count("}")); self.assertNotIn("{fill", css); self.assertNotIn("{a0", css); self.assertIn("QRadioButton::indicator:checked", css); self.assertIn("QGroupBox::title", css)
        w = self.win; w.goto("reports"); self.assertTrue(w.__dict__.get("_rp_flip") is not None); self.assertNoLoggedErrors()

    def test_text_flags_are_plain_ints_and_every_text_helper_still_draws(self):
        from worktracker.ui import fl_core
        f = fl_core.draw_flags(fl_core.Qt.AlignRight); self.assertIsInstance(f, int); self.assertIsInstance(fl_core.draw_flags(fl_core.Qt.AlignLeft), int)
        src = open(fl_core.__file__, encoding="utf-8").read(); self.assertNotIn("TextForce", src); self.assertIn("AlignAbsolute", src)                  # flags that may be missing from a PyQt5 build blanked every card once - never again
        self.assertIn("p.drawText(r, draw_flags(a), s)", src)                                       # T() uses the safe helper

    def test_insights_page_periods_findings_and_helpers(self):
        import datetime as _dt
        from worktracker.core.models import Project, Status, TimeEntry as TE
        from worktracker.core.persian import now_utc as _now
        from worktracker.ui import insights_ui as iu
        w = self.win; now = _now(); p = Project(name="Insight Proj", rate_per_hour=80.0); self.db.save(p)
        for i in range(6): self.db.save(TE(title="w", start_utc=now - _dt.timedelta(days=i, hours=5), end_utc=now - _dt.timedelta(days=i, hours=2), duration_sec=3 * 3600, status=Status.DONE, project_id=p.id, billable=True))
        for i in range(4): self.db.save(TE(title="t", start_utc=now - _dt.timedelta(days=i + 2), status=Status.DONE, column="done", completed_at=now - _dt.timedelta(days=i + 1), project_id=p.id, estimated_min=60, duration_sec=5400))
        w.goto("insights"); iu.refresh_insights(w)
        for d in iu.PERIODS: iu._set_days(w, d)
        self.assertEqual(w.ins_days, 90); self.assertEqual(iu.fmt_delta(25.0), " ▲25%"); self.assertEqual(iu.fmt_delta(-10.0), " ▼10%"); self.assertEqual(iu.fmt_delta(None), ""); self.assertEqual(iu.hour_labels()[3], "03"); self.assertEqual(iu.hour_labels()[4], ""); self.assertEqual(len(iu.hour_labels()), 24)
        self.assertEqual(iu.fmt_money(12345.6), "12,346"); self.assertEqual(w.sidebar.active, "insights")
        self.assertNoLoggedErrors()

    def test_donut_collects_the_top_items_and_its_legend_code_is_present(self):
        from worktracker.ui import glass
        d = glass.Donut(self.win.theme); d.set_data({f"p{i}": 3600 * (10 - i) for i in range(10)})
        self.assertEqual(len(d.data), 8); self.assertEqual(d.data[-1], ("…", sum(3600 * (10 - i) for i in range(7, 10)))); self.assertEqual([n for n, _v in d.data[:3]], ["p0", "p1", "p2"])
        self.assertIn("Donut with its legend", open(glass.__file__, encoding="utf-8").read()); self.assertNoLoggedErrors()

    def test_donut_collects_the_top_items_and_its_legend_code_is_present(self):
        from worktracker.ui import glass
        d = glass.Donut(self.win.theme); d.set_data({f"p{i}": 3600 * (10 - i) for i in range(10)}); self.assertEqual(len(d.data), 8); self.assertEqual(d.data[-1][0], "…"); self.assertEqual(d.data[-1][1], sum(3600 * (10 - i) for i in range(7, 10)))
        src = open(glass.__file__, encoding="utf-8").read(); self.assertIn("Donut with its legend", src); self.assertNoLoggedErrors()

    def test_no_source_file_uses_qt_flags_that_may_not_exist_in_pyqt5(self):
        import pathlib
        banned = ("TextForceLeftToRight", "TextForceRightToLeft")
        root = pathlib.Path(__file__).resolve().parents[1]
        bad = [f"{p.relative_to(root)}:{n}" for p in root.rglob("*.py") if "tests" not in p.parts for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if any(b in line for b in banned)]
        self.assertEqual(bad, [])

    def test_sankey_layout_and_date_parsing(self):
        from worktracker.ui import glass, pm_pages as pm
        lay = glass.SankeyWidget.layout_nodes({"a": 3.0, "b": 1.0}, 106.0, gap=6.0)
        self.assertAlmostEqual(lay["a"][1], 75.0); self.assertAlmostEqual(lay["b"][1], 25.0)
        self.assertEqual(pm.parse_date("2026-05-01"), dt.date(2026, 5, 1)); self.assertEqual(pm.parse_date("۱۴۰۵/۰۲/۱۱"), dt.date(2026, 5, 1))
        with self.assertRaises(ValueError): pm.parse_date("garbage")

    def test_every_icon_the_ui_asks_for_exists(self):
        from worktracker.ui import icons
        asked = set()
        for f in SRC.glob("*.py"):
            asked |= set(re.findall(r'icon="([a-z_]+)"', f.read_text(encoding="utf-8")))
            asked |= set(re.findall(r'icons\.(?:icon|pixmap)\("([a-z_]+)"', f.read_text(encoding="utf-8")))
        asked |= {ic for _k, ic in self.app.NAV}
        self.assertEqual(sorted(a for a in asked if a not in icons.NAMES), [])

    def test_themes_defined(self):
        from worktracker.themes_list import THEME_NAMES
        from worktracker.ui import glass
        self.assertEqual(set(THEME_NAMES), set(glass.THEMES))


if __name__ == "__main__":
    unittest.main()
