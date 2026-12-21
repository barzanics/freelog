import base64
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from worktracker.core.database import Database
from worktracker.core.persian import set_locale
from worktracker.services import autostart, nudges, profile, vault as vl

FAST = {"n": 2 ** 10}                                            # cheap scrypt for the tests; production uses 2^15
MASTER = "Correct-Horse-Battery-staple-7!"


class Clock:
    def __init__(self):
        self.t = dt.datetime(2026, 5, 1, 12, tzinfo=dt.timezone.utc)

    def __call__(self):
        return self.t

    def adv(self, s):
        self.t += dt.timedelta(seconds=s)


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name); self.db = Database(self.dir / "v.db"); self.clock = Clock()
        self.v = vl.Vault(self.db, FAST, 300, self.clock)

    def tearDown(self):
        self.db.close(); self.tmp.cleanup()

    def test_strength_meter_and_generator(self):
        s = [vl.strength(x)["score"] for x in ("", "password1", "Tr0ub4dor&3", MASTER, "aaaaaaaaaaaaaaaa", "qwertyuiop123")]; self.assertEqual(s[0], 0); self.assertLess(s[1], 2); self.assertGreaterEqual(s[3], 3); self.assertLess(s[4], 2); self.assertLess(s[5], 2)
        self.assertIn("Use at least 12 characters", vl.strength("Ab1!")["feedback"]); self.assertIn("Contains a very common password", vl.strength("MyPassword2024!!")["feedback"])
        for _ in range(50):
            p = vl.generate_password(20); self.assertEqual(len(p), 20); self.assertTrue(any(c.isupper() for c in p) and any(c.islower() for c in p) and any(c.isdigit() for c in p) and any(not c.isalnum() for c in p)); self.assertFalse(set(p) & vl.AMBIGUOUS)
        self.assertGreaterEqual(vl.strength(vl.generate_password(24))["score"], 3); self.assertEqual(len({vl.generate_password(24) for _ in range(30)}), 30)
        self.assertTrue(vl.generate_password(12, symbols=False).isalnum())
        for bad in (dict(length=4), dict(length=500), dict(upper=False, lower=False, digits=False, symbols=False)):
            with self.assertRaises(vl.VaultError): vl.generate_password(**bad)

    def test_setup_requires_a_strong_master_and_nothing_secret_is_stored_in_clear(self):
        for weak in ("short", "password1234", "aaaaaaaaaaaaaaaa"):
            with self.assertRaises(vl.VaultError): self.v.setup(weak)
        self.v.setup(MASTER); self.assertTrue(self.v.exists() and self.v.unlocked())
        with self.assertRaises(vl.VaultError): self.v.setup(MASTER)
        eid = self.v.add("GitHub", "amir", "S3cret-Passw0rd!xyz", "https://github.com", "recovery codes in the safe", ["dev"])
        raw = " ".join(str(tuple(r)) for r in self.db.conn.execute("SELECT * FROM vault_entries")) + " ".join(str(tuple(r)) for r in self.db.conn.execute("SELECT * FROM vault_meta"))
        for secret in ("GitHub", "amir", "S3cret", "recovery", MASTER): self.assertNotIn(secret, raw)
        self.assertNotIn(MASTER, json.dumps(self.db.get_setting("anything", "")))

    def test_lock_unlock_idle_timeout_and_throttling(self):
        self.v.setup(MASTER); eid = self.v.add("Site", "u", "pw-Pass1234!word"); self.v.lock()
        with self.assertRaises(vl.VaultError): self.v.get(eid)
        self.assertFalse(self.v.unlock("wrong password here")); self.assertFalse(self.v.unlock("wrong again please")); self.assertFalse(self.v.unlock("third wrong try!!"))
        with self.assertRaises(vl.VaultError) as e: self.v.unlock(MASTER)                                     # throttled even with the right password
        self.assertIn("Too many attempts", str(e.exception)); self.clock.adv(10); self.assertTrue(self.v.unlock(MASTER)); self.assertEqual(self.v.get(eid)["password"], "pw-Pass1234!word")
        self.clock.adv(301); self.assertFalse(self.v.unlocked())                                              # idle timeout locks it
        with self.assertRaises(vl.VaultError): self.v.entries()
        v2 = vl.Vault(self.db, FAST, 300, self.clock); self.assertTrue(v2.unlock(MASTER)); self.assertEqual([x["site"] for x in v2.entries()], ["Site"])      # a new session (app restart) works

    def test_crud_search_validation_and_tamper_detection(self):
        self.v.setup(MASTER); a = self.v.add("GitHub", "amir", "pw-1-Strong!Passw0rd", "https://github.com", tags=["dev"]); b = self.v.add("Gmail", "amir@x.com", "pw-2-Strong!Passw0rd")
        self.assertEqual([e["site"] for e in self.v.entries()], ["GitHub", "Gmail"]); self.assertEqual([e["site"] for e in self.v.entries("dev")], ["GitHub"]); self.assertEqual([e["site"] for e in self.v.entries("AMIR@")], ["Gmail"])
        u = self.v.update(a, password="new-Strong!Passw0rd-3", notes="rotated"); self.assertEqual((u["password"], u["notes"], u["site"]), ("new-Strong!Passw0rd-3", "rotated", "GitHub"))
        for bad in (lambda: self.v.add(" ", "u", "p"), lambda: self.v.add("S", "u", ""), lambda: self.v.add("S", "u", "p", url="javascript:alert(1)"), lambda: self.v.update(a, bogus=1)):
            with self.assertRaises(vl.VaultError): bad()
        blob_a = self.db.conn.execute("SELECT blob FROM vault_entries WHERE id=?", (a,)).fetchone()[0]
        self.db.conn.execute("UPDATE vault_entries SET blob=? WHERE id=?", (blob_a, b)); self.db.conn.commit()                                       # swapping blobs between entries is detected (id is bound as AAD)
        with self.assertRaises(vl.VaultError): self.v.get(b)
        raw = bytearray(base64.b64decode(blob_a)); raw[-1] ^= 1; self.db.conn.execute("UPDATE vault_entries SET blob=? WHERE id=?", (base64.b64encode(bytes(raw)).decode(), a)); self.db.conn.commit()
        with self.assertRaises(vl.VaultError): self.v.get(a)
        self.assertTrue(self.v.delete(b)); self.assertFalse(self.v.delete("nope")); 

    def test_audit_finds_weak_reused_and_old(self):
        self.v.setup(MASTER); self.v.add("A", "u", "Same-Strong!Passw0rd-1"); self.v.add("B", "u", "Same-Strong!Passw0rd-1"); w = self.v.add("C", "u", "password1"); self.clock.adv(400 * 86400); self.assertTrue(self.v.unlock(MASTER)); n = self.v.add("D", "u", "Brand-New!Strong-Passw0rd9")
        a = self.v.audit(); self.assertEqual((a["total"], a["weak"], len(a["reused"]), len(a["old"])), (4, [w], 1, 3)); self.assertNotIn(n, a["old"])

    def test_change_master_reencrypts_everything_atomically(self):
        self.v.setup(MASTER); eid = self.v.add("S", "u", "Pw-Strong!Passw0rd-1"); new = "Another-Long-Phrase-2026?!"
        with self.assertRaises(vl.VaultError): self.v.change_master("wrong old password", new)
        with self.assertRaises(vl.VaultError): self.v.change_master(MASTER, "weak")
        self.v.change_master(MASTER, new); self.v.lock(); self.assertFalse(self.v.unlock(MASTER)); self.clock.adv(400); self.assertTrue(self.v.unlock(new)); self.assertEqual(self.v.get(eid)["password"], "Pw-Strong!Passw0rd-1")

    def test_export_import_roundtrip_wrong_password_and_garbage(self):
        self.v.setup(MASTER); self.v.add("A", "u1", "Pw-Strong!Passw0rd-1", "https://a.example"); self.v.add("B", "u2", "Pw-Strong!Passw0rd-2", notes="n"); f = self.dir / "x.wtvault"
        with self.assertRaises(vl.VaultError): self.v.export_file(f, "weak")
        self.assertEqual(self.v.export_file(f, "Export-Pass-Phrase-99!"), 2); self.assertNotIn("Pw-Strong", f.read_text()); self.assertNotIn("a.example", f.read_text())
        db2 = Database(self.dir / "v2.db"); v2 = vl.Vault(db2, FAST, 300, self.clock); v2.setup("Second-Vault-Master-Phrase-5!"); v2.add("A", "u1", "different-Passw0rd-!!1")
        with self.assertRaises(vl.VaultError): v2.import_file(f, "wrong export password!!")
        r = v2.import_file(f, "Export-Pass-Phrase-99!"); self.assertEqual(r, {"added": 1, "skipped": 1}); self.assertEqual(sorted(e["site"] for e in v2.entries()), ["A", "B"]); self.assertEqual(next(e for e in v2.entries() if e["site"] == "A")["password"], "different-Passw0rd-!!1")
        g = self.dir / "g.txt"; g.write_text("not json"); 
        with self.assertRaises(vl.VaultError): v2.import_file(g, "x" * 14)
        g.write_text(json.dumps({"format": "other", "v": 1}))
        with self.assertRaises(vl.VaultError): v2.import_file(g, "x" * 14)
        db2.close()

    def test_vault_survives_a_wtpack_backup_and_restore_still_encrypted(self):
        from worktracker.services import backup_pack as bp
        self.v.setup(MASTER); eid = self.v.add("Kept", "amir", "Pw-Strong!Passw0rd-1"); pack = self.dir / "b.wtpack"
        bp.export_package(self.db, pack)
        with __import__("zipfile").ZipFile(pack) as z:
            blob = b" ".join(z.read(n) for n in z.namelist())
        for secret in (b"Pw-Strong", b"amir", b"Kept"): self.assertNotIn(secret, blob)                         # the backup carries only ciphertext
        db2 = Database(self.dir / "restored.db"); bp.restore_package(db2, pack, mode="replace", backup_dir=self.dir / "safety")
        v2 = vl.Vault(db2, FAST, 300, self.clock); self.assertTrue(v2.unlock(MASTER)); self.assertEqual((v2.get(eid)["site"], v2.get(eid)["password"]), ("Kept", "Pw-Strong!Passw0rd-1")); db2.close()


    def test_two_factor_codes_follow_rfc6238(self):
        secret = base64.b32encode(b"12345678901234567890").decode()                                   # the RFC 6238 test secret
        for ts, code in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")):
            self.assertEqual(vl.totp_code(secret, dt.datetime.fromtimestamp(ts, dt.timezone.utc))["code"], code)
        self.assertEqual(vl.totp_code(secret, dt.datetime.fromtimestamp(59, dt.timezone.utc))["remaining"], 1); self.assertEqual(vl.totp_code(secret, dt.datetime.fromtimestamp(60, dt.timezone.utc))["remaining"], 30)
        self.assertEqual(vl.normalize_totp(" jbsw y3dp-ehpk 3pxp "), "JBSWY3DPEHPK3PXP"); self.assertEqual(vl.normalize_totp("otpauth://totp/x?secret=jbswy3dpehpk3pxp&issuer=a"), "JBSWY3DPEHPK3PXP"); self.assertEqual(vl.normalize_totp(""), "")
        for bad in ("short", "not base32 !!!!!!!!", "otpauth://totp/x?issuer=a"):
            with self.assertRaises(vl.VaultError): vl.normalize_totp(bad)

    def test_favorites_totp_history_last_use_and_age(self):
        self.v.setup(MASTER); eid = self.v.add("GitHub", "amir", "First-Strong!Passw0rd-1", favorite=True, totp="JBSW Y3DP EHPK 3PXP"); e = self.v.get(eid); self.assertEqual((e["favorite"], e["totp"], e["history"], e["used_count"]), (True, "JBSWY3DPEHPK3PXP", [], 0))
        self.clock.adv(60); self.v.touch_used(eid); u = self.v.get(eid); self.assertEqual((u["used_count"], u["updated_at"]), (1, e["updated_at"])); self.assertTrue(u["used_at"])      # using it is not an edit
        self.clock.adv(60); n = self.v.update(eid, password="Second-Strong!Passw0rd-2"); self.assertEqual([h["password"] for h in n["history"]], ["First-Strong!Passw0rd-1"]); self.assertGreater(n["pw_changed_at"], e["pw_changed_at"])
        same = self.v.update(eid, notes="only a note changed"); self.assertEqual(same["pw_changed_at"], n["pw_changed_at"]); self.assertEqual(len(same["history"]), 1)
        for i in range(8): self.clock.adv(1); self.v.update(eid, password=f"Rotated-Strong!Passw0rd-{i}-x")
        self.assertEqual(len(self.v.get(eid)["history"]), 5); self.assertTrue(self.v.update(eid, favorite=False)["favorite"] is False)
        with self.assertRaises(vl.VaultError): self.v.update(eid, totp="bad")
        with self.assertRaises(vl.VaultError): self.v.update(eid, password="")
        self.clock.adv(400 * 86400); self.assertTrue(self.v.unlock(MASTER)); self.v.update(eid, notes="edited a year later, password untouched"); self.assertIn(eid, self.v.audit()["old"])            # age counts from the password change

    def test_old_entries_without_the_new_fields_still_load(self):
        self.v.setup(MASTER); eid = new_id = "legacy-entry-1"; key = self.v._key
        blob = self.v._seal(key, json.dumps({"site": "Legacy", "url": "", "username": "u", "password": "Legacy-Strong!Passw0rd", "notes": "", "tags": []}).encode(), eid.encode())
        self.db.conn.execute("INSERT INTO vault_entries (id, blob, created_at, updated_at) VALUES (?,?,?,?)", (eid, blob, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00")); self.db.conn.commit()
        e = self.v.get(eid); self.assertEqual((e["favorite"], e["totp"], e["history"], e["used_count"], e["pw_changed_at"]), (False, "", [], 0, "2026-01-01T00:00:00+00:00")); self.assertEqual(self.v.update(eid, favorite=True)["favorite"], True)

    def test_csv_import_from_browsers_and_managers(self):
        self.v.setup(MASTER); self.v.add("example.com", "me", "Existing-Strong!Passw0rd-1")
        f = self.dir / "chrome.csv"; f.write_text("name,url,username,password,note\nexample.com,https://example.com,me,Dup-Strong!Passw0rd-9,dup\ngithub.com,https://github.com/login,amir,Gh-Strong!Passw0rd-2,2fa on\n,https://nopassword.com,x,,\n,https://fromurl.org/a/b,bob,Url-Strong!Passw0rd-3,\nbad-url,javascript:alert(1),eve,Eve-Strong!Passw0rd-4,\n", encoding="utf-8")
        r = self.v.import_csv(f); self.assertEqual(r, {"added": 3, "skipped": 1, "invalid": 1}); es = {e["site"]: e for e in self.v.entries()}; self.assertEqual(es["github.com"]["notes"], "2fa on"); self.assertIn("fromurl.org", es); self.assertEqual(es["bad-url"]["url"], "")
        bw = self.dir / "bitwarden.csv"; bw.write_text("folder,favorite,type,name,notes,login_uri,login_username,login_password\n,1,login,Gitlab,,https://gitlab.com,amir,Gl-Strong!Passw0rd-5\n", encoding="utf-8"); self.assertEqual(self.v.import_csv(bw)["added"], 1)
        junk = self.dir / "junk.csv"; junk.write_bytes(b"\xff\xfe\x00garbage"); 
        with self.assertRaises(vl.VaultError): self.v.import_csv(junk)


class NudgeTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(); set_locale("fa", "jalali")

    def test_persian_friendly_break_messages_use_the_address_word_and_never_repeat_back_to_back(self):
        seen = []
        for _ in range(12):
            t, x = nudges.pomodoro(self.db, "short_break", 5); self.assertTrue(t and x); self.assertNotIn("{", t + x); seen.append(x)
        self.assertTrue(any("پسر" in x for x in seen)); self.assertTrue(any("قهوه" in x for x in seen)); self.assertTrue(all(a != b for a, b in zip(seen, seen[1:])))
        self.db.set_setting("notify_address", "داداش"); self.assertTrue(any("داداش" in nudges.pomodoro(self.db, "short_break", 5)[1] for _ in range(20))); self.db.set_setting("notify_address", ""); self.assertNotIn("  ", nudges.pomodoro(self.db, "long_break", 15)[1])

    def test_tone_off_mute_polite_and_english(self):
        self.db.set_setting("notify_tone", "polite"); self.assertIn("لطفاً", nudges.pomodoro(self.db, "short_break", 5)[1]); self.assertNotIn("پسر", nudges.pomodoro(self.db, "short_break", 5)[1])
        self.db.set_setting("notify_tone", "friendly"); now = dt.datetime(2026, 5, 1, 12, tzinfo=dt.timezone.utc); until = nudges.mute(self.db, 60, now); self.assertTrue(nudges.is_muted(self.db, now)); self.assertIsNone(nudges.pick(self.db, "water", now))
        self.assertFalse(nudges.is_muted(self.db, now + dt.timedelta(minutes=61))); nudges.mute(self.db, 0); self.assertIsNotNone(nudges.pick(self.db, "water"))
        self.db.set_setting("notify_tone", "off"); self.assertIsNone(nudges.pomodoro(self.db, "work", 25))
        self.db.set_setting("notify_tone", "friendly"); set_locale("en", "gregorian"); t, x = nudges.pomodoro(self.db, "short_break", 5); self.assertIn("coffee", x.lower() + t.lower()); set_locale("fa", "jalali")
        self.assertIsNone(nudges.pomodoro(self.db, "unknown_phase")); self.assertTrue(all(nudges.pick(self.db, k) for k in ("eyes", "posture", "water", "checkin", "idle_stopped")))


class ProfileAutostartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name); self.db = Database()

    def tearDown(self):
        self.tmp.cleanup()

    def test_profile_validation_and_signature_follows_the_name(self):
        r = profile.set_profile(self.db, name="  Amirhossein Barzegar ", role="Developer", company="barzanics", email="me@barzanics.test", website="https://barzanics.test", phone="+98 912 000 0000")
        self.assertEqual((r["name"], r["company"]), ("Amirhossein Barzegar", "barzanics")); self.assertEqual(self.db.get_setting("author_name"), "Amirhossein Barzegar"); self.assertEqual(self.db.get_setting("company_name"), "barzanics")
        for bad in (dict(name=" "), dict(email="x"), dict(website="javascript:1"), dict(phone="abc"), dict(name="x" * 80), dict(bogus="1")):
            with self.assertRaises(profile.ProfileError): profile.set_profile(self.db, **bad)
        self.assertEqual(profile.set_profile(self.db, name="A\x00B\x07")["name"], "AB")

    def test_avatar_is_cropped_to_a_256_square_and_bad_files_are_refused(self):
        src = self.dir / "me.jpg"; Image.new("RGB", (600, 300), (10, 120, 200)).save(src)
        out = profile.set_avatar(self.db, self.dir, src); im = Image.open(out); self.assertEqual((im.size, im.mode), ((256, 256), "RGBA")); self.assertEqual(profile.get(self.db, self.dir)["avatar"], str(out))
        bad = self.dir / "x.png"; bad.write_text("not an image")
        for p in (bad, self.dir / "missing.png"):
            with self.assertRaises(profile.ProfileError): profile.set_avatar(self.db, self.dir, p)
        profile.remove_avatar(self.db, self.dir); self.assertEqual(profile.get(self.db, self.dir)["avatar"], "")

    def test_autostart_files_registry_and_state(self):
        home, root = self.dir, Path("/opt/FreeLog")
        self.assertFalse(autostart.is_on("linux", home)); self.assertTrue(autostart.set_enabled(True, root, "/usr/bin/python3", "linux", home)); self.assertTrue(autostart.is_on("linux", home))
        t = (home / ".config/autostart/freelog.desktop").read_text(); self.assertIn("--background", t); self.assertIn("FreeLog.pyw", t); self.assertFalse(autostart.set_enabled(False, root, None, "linux", home)); self.assertFalse(autostart.is_on("linux", home))
        self.assertTrue(autostart.set_enabled(True, root, "/usr/bin/python3", "darwin", home)); self.assertIn("RunAtLoad", (home / "Library/LaunchAgents/com.barzanics.freelog.plist").read_text())

        class Reg:
            HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ, data = 1, 2, 3, {}

            class _K:
                def __init__(s, outer): s.o = outer
                def __enter__(s): return s
                def __exit__(s, *a): return False

            def OpenKey(self, *a): return Reg._K(self)
            def SetValueEx(self, k, n, _r, _t, v): Reg.data[n] = v
            def DeleteValue(self, k, n): Reg.data.pop(n)
            def QueryValueEx(self, k, n):
                if n not in Reg.data: raise OSError
                return Reg.data[n], 1
        reg = Reg(); self.assertTrue(autostart.set_enabled(True, root, "C:/Python/python.exe", "win32", home, reg)); self.assertIn("--background", Reg.data["FreeLog"]); self.assertTrue(autostart.is_on("win32", home, reg))
        autostart.set_enabled(False, root, None, "win32", home, reg); self.assertFalse(autostart.is_on("win32", home, reg))


if __name__ == "__main__":
    unittest.main()
