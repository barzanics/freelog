import hashlib
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from worktracker.core.crm import Store
from worktracker.core.database import Database
from worktracker.core.models import Project, TimeEntry
from worktracker.core.persian import set_locale
from worktracker.services import attachments as at, lists as L


class Base(unittest.TestCase):
    def setUp(self):
        set_locale("en", "gregorian")
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name); self.db = Database(self.dir / "a.db")
        self.t = TimeEntry(title="Task", start_utc=__import__("datetime").datetime(2026, 5, 1, tzinfo=__import__("datetime").timezone.utc)); self.db.save(self.t)
        self.t2 = TimeEntry(title="Other", start_utc=self.t.start_utc); self.db.save(self.t2)

    def tearDown(self):
        set_locale("fa", "jalali"); self.db.close(); self.tmp.cleanup()

    def png(self, name="shot.png", size=(400, 300), color=(10, 120, 200)):
        p = self.dir / name; Image.new("RGB", size, color).save(p); return p


class StorageTests(Base):
    def test_many_attachments_on_one_task_of_any_kind(self):
        files = {"photo.jpg": b"\xff\xd8\xff" + b"j" * 100, "voice-note.wav": b"RIFF" + b"w" * 200, "spec.pdf": b"%PDF-1.4" + b"p" * 50, "notes.txt": b"hello", "clip.mp4": b"v" * 300, "data.bin": b"b" * 10}
        got = at.add_many(self.db, self.dir, self.t.id, [(d, n) for n, d in files.items()]); self.assertEqual((len(got["added"]), got["failed"]), (6, []))
        rows = at.for_owner(self.db, self.t.id); self.assertEqual({r["name"]: r["kind"] for r in rows}, {"photo.jpg": "image", "voice-note.wav": "audio", "spec.pdf": "document", "notes.txt": "document", "clip.mp4": "video", "data.bin": "other"})
        for r in rows:
            p = at.path_of(self.dir, r); self.assertEqual((p.read_bytes(), r["size"], r["sha256"]), (files[r["name"]], len(files[r["name"]]), hashlib.sha256(files[r["name"]]).hexdigest())); self.assertTrue(at.verify(self.db, self.dir, r))
        self.assertEqual(at.counts(self.db, [self.t.id, self.t2.id, "nope"]), {self.t.id: 6}); self.assertEqual(at.counts(self.db, []), {})

    def test_same_file_is_stored_once_and_deleted_with_its_last_reference(self):
        src = self.png(); a = at.add_file(self.db, self.dir, self.t.id, src); b = at.add_file(self.db, self.dir, self.t2.id, src); self.assertEqual(a["stored"], b["stored"])
        files = [f for f in at.root(self.dir).glob("*/*") if f.is_file()]; self.assertEqual(len(files), 1)
        self.assertTrue(at.remove(self.db, self.dir, a["id"])); self.assertTrue(at.path_of(self.dir, b).exists())                       # still used by the other task
        self.assertTrue(at.remove(self.db, self.dir, b["id"])); self.assertFalse(at.path_of(self.dir, b).exists()); self.assertFalse(at.remove(self.db, self.dir, b["id"]))

    def test_names_are_sanitised_and_stored_names_never_come_from_the_user(self):
        evil = ["../../etc/passwd", "..\\..\\Windows\\system32\\evil.dll", "con.txt", "NUL", "a\x00b\x1f.png", "   ...   ", "x" * 300 + ".pdf", "<>:\"|?*.txt", "گزارش نهایی ۱۴۰۵.pdf"]
        for n in evil:
            r = at.add_bytes(self.db, self.dir, self.t.id, b"data-" + n.encode("utf-8", "replace"), n); self.assertNotIn("/", r["name"]); self.assertNotIn("\\", r["name"]); self.assertNotIn("\x00", r["name"]); self.assertLessEqual(len(r["name"]), 120)
            p = at.path_of(self.dir, r); self.assertTrue(str(p).startswith(str(at.root(self.dir).resolve())))
        names = {r["name"] for r in at.for_owner(self.db, self.t.id)}; self.assertIn("passwd", names); self.assertIn("_con.txt", names); self.assertIn("گزارش نهایی ۱۴۰۵.pdf", names); self.assertIn("evil.dll", names)
        self.assertEqual(at.clean_name(""), "file"); self.assertEqual(at.clean_name(".."), "file")
        bad = {"id": "x", "stored": "../../../x", "sha256": "0"}
        with self.assertRaises(at.AttachmentError): at.path_of(self.dir, bad)
        with self.assertRaises(at.AttachmentError): at.path_of(self.dir, {**bad, "stored": "g" * 64})

    def test_risky_files_are_flagged_and_limits_are_enforced(self):
        for n, risky in (("setup.exe", 1), ("run.BAT", 1), ("x.ps1", 1), ("photo.png", 0), ("doc.pdf", 0), ("noext", 0)):
            self.assertEqual(at.add_bytes(self.db, self.dir, self.t.id, b"x" + n.encode(), n)["risky"], risky, n)
        with self.assertRaises(at.AttachmentError): at.add_bytes(self.db, self.dir, self.t.id, b"", "empty.txt")
        with self.assertRaises(at.AttachmentError): at.add_bytes(self.db, self.dir, "", b"x", "a.txt")
        self.db.set_setting("attach_max_mb", 0.001); big = self.dir / "big.bin"; big.write_bytes(b"z" * 5000)
        with self.assertRaises(at.AttachmentError): at.add_file(self.db, self.dir, self.t.id, big)
        with self.assertRaises(at.AttachmentError): at.add_bytes(self.db, self.dir, self.t.id, b"z" * 5000, "big.bin")
        with self.assertRaises(at.AttachmentError): at.add_file(self.db, self.dir, self.t.id, self.dir / "missing.txt")
        self.db.set_setting("attach_max_mb", 50)
        for i in range(at.MAX_PER_OWNER - 6): at.add_bytes(self.db, self.dir, self.t.id, f"n{i}".encode(), f"f{i}.txt")
        with self.assertRaises(at.AttachmentError): at.add_bytes(self.db, self.dir, self.t.id, b"one more", "last.txt")

    def test_one_bad_file_does_not_stop_the_others(self):
        r = at.add_many(self.db, self.dir, self.t.id, [self.png("ok1.png"), self.dir / "missing.pdf", (b"voice", "note.wav"), (b"", "empty.txt"), self.png("ok2.png", color=(1, 2, 3))])
        self.assertEqual(len(r["added"]), 3); self.assertEqual(sorted(n for n, _why in r["failed"]), ["empty.txt", "missing.pdf"])

    def test_corruption_is_detected_and_thumbnails_work(self):
        a = at.add_file(self.db, self.dir, self.t.id, self.png("big.png", (1200, 800))); th = at.thumbnail(self.dir, a); im = Image.open(th); self.assertEqual(max(im.size), 160); self.assertEqual(at.thumbnail(self.dir, a), th)
        self.assertIsNone(at.thumbnail(self.dir, at.add_bytes(self.db, self.dir, self.t.id, b"%PDF", "x.pdf"))); self.assertIsNone(at.thumbnail(self.dir, at.add_bytes(self.db, self.dir, self.t.id, b"<svg/>", "i.svg")))
        broken = at.add_bytes(self.db, self.dir, self.t.id, b"not really an image", "fake.png"); self.assertIsNone(at.thumbnail(self.dir, broken))                  # a corrupt image never breaks the dialog
        self.assertTrue(at.verify(self.db, self.dir, a)); at.path_of(self.dir, a).write_bytes(b"tampered"); self.assertFalse(at.verify(self.db, self.dir, a))

    def test_deleting_the_owner_and_housekeeping(self):
        a = at.add_bytes(self.db, self.dir, self.t.id, b"A" * 10, "a.txt"); at.add_bytes(self.db, self.dir, self.t.id, b"B" * 10, "b.txt"); keep = at.add_bytes(self.db, self.dir, self.t2.id, b"A" * 10, "same-as-a.txt")
        self.assertEqual(at.purge_owner(self.db, self.dir, self.t.id), 1); self.assertEqual(at.for_owner(self.db, self.t.id), []); self.assertTrue(at.path_of(self.dir, keep).exists())     # b's file freed; a's kept (shared)
        ghost = at.add_bytes(self.db, self.dir, "deleted-task-id", b"G" * 10, "ghost.txt"); stray = at.root(self.dir) / "zz"; stray.mkdir(); (stray / ("0" * 64)).write_bytes(b"orphan")
        r = at.purge_orphans(self.db, self.dir); self.assertEqual((r["rows"], r["files"]), (1, 1)); self.assertFalse(at.path_of(self.dir, ghost).exists()); self.assertTrue(at.path_of(self.dir, keep).exists())

    def test_export_copy_and_sizes(self):
        a = at.add_bytes(self.db, self.dir, self.t.id, b"hello world", "greeting.txt"); out = at.export_copy(self.db, self.dir, a["id"], self.dir); self.assertEqual((out.name, out.read_bytes()), ("greeting.txt", b"hello world"))
        self.assertEqual([at.human_size(n) for n in (5, 2048, 5 * 1048576)], ["5 B", "2.0 KB", "5.0 MB"])
        with self.assertRaises(KeyError): at.export_copy(self.db, self.dir, "nope", self.dir)


class OnChecklistItemsAndQuickSubmit(Base):
    def test_attachments_on_sub_tasks_and_list_items(self):
        lid = L.ensure_default(self.db)["id"]; parent = L.add_task(self.db, lid, "Buy materials"); child = L.add_task(self.db, lid, "Paint", parent_id=parent.id)
        at.add_bytes(self.db, self.dir, parent.id, b"receipt", "receipt.jpg", "task"); at.add_bytes(self.db, self.dir, child.id, b"swatch", "color.png", "checklist"); at.add_bytes(self.db, self.dir, child.id, b"memo", "memo.wav", "checklist")
        self.assertEqual(at.counts(self.db, [parent.id, child.id]), {parent.id: 1, child.id: 2}); self.assertEqual([r["owner_type"] for r in at.for_owner(self.db, child.id)], ["checklist", "checklist"])
        L.delete_task(self.db, child.id); at.purge_owner(self.db, self.dir, child.id); self.assertEqual(at.counts(self.db, [parent.id, child.id]), {parent.id: 1})

    def test_quick_submit_creates_the_task_with_every_attachment(self):
        p = Project(name="Northstar"); self.db.save(p)
        r = at.quick_task_with_attachments(self.db, self.dir, "Fix header bug #ui @Northstar 30m", [self.png("bug.png"), (b"RIFFvoice", "explain.wav"), (b"%PDF-spec", "spec.pdf")])
        e = r["entry"]; self.assertEqual((e.title, e.project_id, e.estimated_min, len(r["added"]), r["failed"]), ("Fix header bug", p.id, 30, 3, [])); self.assertEqual(sorted(a["kind"] for a in at.for_owner(self.db, e.id)), ["audio", "document", "image"])
        with self.assertRaises(ValueError): at.quick_task_with_attachments(self.db, self.dir, "   ", [self.png("x.png")])                                                   # no title: nothing is created
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM entries WHERE source='dash'").fetchone()[0], 1)

    def test_attachments_never_appear_in_client_reports(self):
        import datetime as dt, json
        from worktracker.core.models import Client
        from worktracker.reports import builders as b, render
        c = Client(name="Acme"); self.db.save(c); p = Project(name="Site", client_id=c.id); self.db.save(p)
        e = TimeEntry(title="Homepage", start_utc=dt.datetime(2026, 3, 10, 15, tzinfo=dt.timezone.utc), end_utc=dt.datetime(2026, 3, 10, 17, tzinfo=dt.timezone.utc), project_id=p.id, billable=True); self.db.save(e)
        at.add_bytes(self.db, self.dir, e.id, b"SECRET-CONTENT", "internal-secret-memo.wav")
        d = b.build(self.db, p.id, "weekly", now=dt.datetime(2026, 3, 12, 15, tzinfo=dt.timezone.utc)); blob = json.dumps(d, default=str) + render.render_all(d, with_charts=False)["html"]
        self.assertNotIn("internal-secret-memo", blob); self.assertNotIn("SECRET-CONTENT", blob)

    def test_backup_pack_keeps_the_attachment_rows(self):
        from worktracker.services import backup_pack as bp
        a = at.add_bytes(self.db, self.dir, self.t.id, b"keep me", "keep.txt"); pack = self.dir / "b.wtpack"; bp.export_package(self.db, pack)
        db2 = Database(self.dir / "r.db"); bp.restore_package(db2, pack, mode="replace", backup_dir=self.dir / "safety"); rows = Store(db2).rows("attachments"); self.assertEqual([(r["name"], r["sha256"]) for r in rows], [("keep.txt", a["sha256"])]); db2.close()


if __name__ == "__main__":
    unittest.main()


class MediaEditTests(unittest.TestCase):
    def png(self, size=(100, 80), color=(255, 255, 255)):
        import io
        b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); return b.getvalue()

    def wav(self, seconds=2.0, rate=8000, amp=0.5):
        import io, math, struct, wave
        b = io.BytesIO()
        with wave.open(b, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
            w.writeframes(b"".join(struct.pack("<h", int(32767 * amp * math.sin(i / 20.0))) for i in range(int(seconds * rate))))
        return b.getvalue()

    def test_pen_sizes_colours_highlighter_and_caps(self):
        from worktracker.services import media_edit as me
        out = me.render_strokes(self.png(), [{"pts": [(10, 40), (90, 40)], "color": "#FF0000", "width": 8}, {"pts": [(50, 10)], "color": "#0000FF", "width": 16}])
        im = Image.open(__import__("io").BytesIO(out)).convert("RGB"); self.assertEqual(im.getpixel((50, 40)), (255, 0, 0)); self.assertEqual(im.getpixel((50, 10)), (0, 0, 255)); self.assertEqual(im.getpixel((50, 70)), (255, 255, 255)); self.assertEqual(im.getpixel((10, 40)), (255, 0, 0))
        hl = me.render_strokes(self.png(), [{"pts": [(10, 40), (90, 40)], "color": "#FFD60A", "width": 20, "alpha": 110}]); p = Image.open(__import__("io").BytesIO(hl)).convert("RGB").getpixel((50, 40)); self.assertTrue(p[0] > 200 and p[2] < 255 and p != (255, 214, 10))   # translucent: the white shows through
        for w in me.PEN_SIZES: self.assertIsNotNone(me.render_strokes(self.png(), [{"pts": [(5, 5), (60, 60)], "color": "#000000", "width": w}]))
        self.assertEqual(me.render_strokes(self.png(), []), me.to_png(me.load(self.png())))
        for bad in (b"not an image", b""):
            with self.assertRaises(me.MediaError): me.render_strokes(bad, [])
        with self.assertRaises(me.MediaError): me.render_strokes(self.png(), [{"pts": [(1, 1)], "color": "red"}])

    def test_eraser_removes_whole_strokes_near_the_pointer(self):
        from worktracker.services import media_edit as me
        s = [{"pts": [(0, 0), (100, 0)], "width": 4}, {"pts": [(0, 50), (100, 50)], "width": 4}, {"pts": [(0, 90)], "width": 4}]
        self.assertEqual(len(me.erase_near(s, 50, 3, 5)), 2); self.assertEqual(len(me.erase_near(s, 50, 25, 5)), 3); self.assertEqual(len(me.erase_near(s, 0, 91, 3)), 2); self.assertEqual(me.erase_near([], 1, 1, 5), [])

    def test_rotate_flip_crop_and_resize(self):
        from worktracker.services import media_edit as me
        im = lambda b: Image.open(__import__("io").BytesIO(b))
        self.assertEqual(im(me.transform(self.png((100, 40)), rotate=90)).size, (40, 100)); self.assertEqual(im(me.transform(self.png((100, 40)), rotate=180)).size, (100, 40)); self.assertEqual(im(me.transform(self.png((100, 40)), crop=(0, 0, 0.5, 1))).size, (50, 40))
        self.assertEqual(max(im(me.transform(self.png((400, 200)), max_side=100)).size), 100)
        left_red = __import__("io").BytesIO(); a = Image.new("RGB", (2, 1)); a.putpixel((0, 0), (255, 0, 0)); a.putpixel((1, 0), (0, 0, 255)); a.save(left_red, "PNG"); f = im(me.transform(left_red.getvalue(), flip_h=True)).convert("RGB"); self.assertEqual(f.getpixel((0, 0)), (0, 0, 255))
        for bad in (dict(rotate=45), dict(crop=(0.5, 0, 0.2, 1)), dict(crop=(0, 0, 2, 1))):
            with self.assertRaises(me.MediaError): me.transform(self.png(), **bad)

    def test_wav_info_trim_and_waveform(self):
        from worktracker.services import media_edit as me
        w = self.wav(2.0); info = me.wav_info(w); self.assertEqual((info["channels"], info["rate"], round(info["seconds"], 2)), (1, 8000, 2.0))
        t = me.trim_wav(w, 0.5, 1.5); self.assertEqual(round(me.wav_info(t)["seconds"], 2), 1.0); self.assertLess(len(t), len(w))
        for bad in ((1.5, 0.5), (-1, 1), (0, 5)):
            with self.assertRaises(me.MediaError): me.trim_wav(w, *bad)
        wf = me.waveform(w, 40); self.assertEqual(len(wf), 40); self.assertTrue(0.3 < max(wf) <= 0.55); self.assertEqual(max(me.waveform(self.wav(1.0, amp=0.0), 10)), 0.0)
        with self.assertRaises(me.MediaError): me.wav_info(b"RIFFnotwav")

    def test_edited_copy_is_a_new_attachment_and_the_original_is_untouched(self):
        from worktracker.services import attachments as at, media_edit as me
        import tempfile
        from pathlib import Path
        from worktracker.core.database import Database
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); db = Database(d / "m.db"); e = TimeEntry(title="t", start_utc=__import__("datetime").datetime(2026, 5, 1, tzinfo=__import__("datetime").timezone.utc)); db.save(e)
            orig = at.add_bytes(db, d, e.id, self.png(), "diagram.png"); edited = me.render_strokes(at.path_of(d, orig).read_bytes(), [{"pts": [(10, 10), (80, 60)], "color": "#FF3B30", "width": 8}])
            new = at.add_bytes(db, d, e.id, edited, "diagram-edited.png"); self.assertNotEqual(orig["sha256"], new["sha256"]); self.assertTrue(at.verify(db, d, orig) and at.verify(db, d, new)); self.assertEqual(len(at.for_owner(db, e.id)), 2)
            self.assertEqual(at.checklist_owner("T1", " Paint "), at.checklist_owner("T1", "paint")); self.assertNotEqual(at.checklist_owner("T1", "a"), at.checklist_owner("T1", "b"))
            cl = at.add_bytes(db, d, at.checklist_owner(e.id, "Paint"), b"swatch", "c.png", "checklist"); self.assertEqual(at.purge_task_tree(db, d, e.id), 3); self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0], 0); db.close()
