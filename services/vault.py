"""The password vault. Strong, boring, standard cryptography:

* master password -> 256-bit key with **scrypt** (n=2^15, r=8, p=1, random 16-byte salt, parameters stored so they can be raised later);
* every entry (site, URL, user name, password, notes, tags) is one **AES-256-GCM** blob with its own random nonce, bound to its id as associated data (a blob cannot be swapped between entries);
* the key lives only in memory while unlocked, locks itself after an idle timeout, and unlocking is throttled after repeated failures;
* the vault is part of the normal database, so ``.wtpack`` backups carry it (still encrypted); an independent encrypted export / import file is provided too.
Nothing secret is ever written to a log or to settings. A weak master password is refused."""
from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import string
import struct
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from ..core.database import Database
from ..core.models import new_id
from ..core.persian import now_utc

KDF = {"name": "scrypt", "n": 2 ** 15, "r": 8, "p": 1, "len": 32}
VERIFY_TEXT = b"freelog-vault-v1"
COMMON = ("password", "passw0rd", "123456", "qwerty", "letmein", "admin", "welcome", "iloveyou", "football", "monkey", "dragon", "abc123", "111111", "master", "login", "freelog")
SEQ = ("abcdefghijklmnopqrstuvwxyz", "0123456789", "qwertyuiop", "asdfghjkl", "zxcvbnm")
AMBIGUOUS = set("Il1O0o")
MAX_IMPORT_BYTES = 5_000_000


class VaultError(ValueError):
    """Vault operation refused (message is user-facing)."""


def strength(pw: str) -> Dict[str, Any]:
    """Entropy-style estimate (bits) with penalties for repeats, keyboard / alphabet runs and common passwords. score 0-4."""
    if not pw:
        return {"score": 0, "bits": 0.0, "label": "empty", "feedback": ["Enter a password"]}
    pool = (26 if re.search(r"[a-z]", pw) else 0) + (26 if re.search(r"[A-Z]", pw) else 0) + (10 if re.search(r"\d", pw) else 0) + (33 if re.search(r"[^A-Za-z0-9]", pw) else 0)
    bits = len(pw) * math.log2(max(2, pool)) * (len(set(pw)) / len(pw)) ** 0.7
    fb: List[str] = []
    low = pw.lower()
    if any(c in low for c in COMMON):
        bits -= 25; fb.append("Contains a very common password")
    for run in SEQ:
        for i in range(len(run) - 3):
            if run[i:i + 4] in low or run[i:i + 4][::-1] in low:
                bits -= 12; fb.append("Contains a keyboard or alphabet sequence"); break
    if re.search(r"(.)\1{2,}", pw):
        bits -= 8; fb.append("Repeats the same character")
    if len(pw) < 12:
        fb.append("Use at least 12 characters")
    bits = max(0.0, bits)
    score = 0 if bits < 28 else 1 if bits < 40 else 2 if bits < 60 else 3 if bits < 80 else 4
    return {"score": score, "bits": round(bits, 1), "label": ("very weak", "weak", "fair", "strong", "excellent")[score], "feedback": fb}


def generate_password(length: int = 20, upper: bool = True, lower: bool = True, digits: bool = True, symbols: bool = True, avoid_ambiguous: bool = True) -> str:
    """Cryptographically random (``secrets``), with at least one character of every enabled class."""
    if not 8 <= length <= 128:
        raise VaultError("Length must be between 8 and 128")
    classes = [c for on, c in ((upper, string.ascii_uppercase), (lower, string.ascii_lowercase), (digits, string.digits), (symbols, "!@#$%^&*()-_=+[]{};:,.?/~")) if on]
    if not classes:
        raise VaultError("Choose at least one character type")
    if avoid_ambiguous:
        classes = ["".join(ch for ch in c if ch not in AMBIGUOUS) for c in classes]
    pool = "".join(classes)
    while True:
        pw = [secrets.choice(c) for c in classes] + [secrets.choice(pool) for _ in range(length - len(classes))]
        secrets.SystemRandom().shuffle(pw)
        out = "".join(pw)
        if not re.search(r"(.)\1{2,}", out):
            return out


def normalize_totp(secret: str) -> str:
    """A base32 two-factor secret ("JBSW Y3DP ...") cleaned and validated; '' for none. Also accepts an otpauth:// link."""
    s = (secret or "").strip()
    if not s:
        return ""
    if s.lower().startswith("otpauth://"):
        m = re.search(r"[?&]secret=([A-Za-z2-7=]+)", s)
        if not m:
            raise VaultError("This otpauth link has no secret")
        s = m.group(1)
    s = re.sub(r"[\s-]", "", s).upper().rstrip("=")
    if not re.fullmatch(r"[A-Z2-7]{8,128}", s):
        raise VaultError("The two-factor secret must be base32 letters and digits 2-7")
    return s


def totp_code(secret: str, now: Optional[dt.datetime] = None, digits: int = 6, period: int = 30) -> Dict[str, Any]:
    """RFC 6238 time-based one-time password (the 6-digit code of Google Authenticator & co.) and the seconds left until it changes."""
    clean = normalize_totp(secret)
    if not clean:
        raise VaultError("No two-factor secret is stored for this entry")
    key = base64.b32decode(clean + "=" * (-len(clean) % 8))
    t = int((now or dt.datetime.now(dt.timezone.utc)).timestamp())
    mac = hmac.new(key, struct.pack(">Q", t // period), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return {"code": str(code).zfill(digits), "remaining": period - t % period}


class Vault:
    def __init__(self, db: Database, kdf: Optional[Dict[str, Any]] = None, idle_timeout: int = 300, clock: Callable[[], dt.datetime] = now_utc) -> None:
        self.db, self.kdf, self.idle, self.clock = db, {**KDF, **(kdf or {})}, idle_timeout, clock
        self._key: Optional[bytes] = None
        self._last = self.clock()

    # ---- crypto helpers
    @staticmethod
    def _derive(master: str, salt: bytes, kdf: Dict[str, Any]) -> bytes:
        return Scrypt(salt=salt, length=kdf["len"], n=kdf["n"], r=kdf["r"], p=kdf["p"]).derive(master.encode("utf-8"))

    @staticmethod
    def _seal(key: bytes, plain: bytes, aad: bytes) -> str:
        nonce = os.urandom(12)
        return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plain, aad)).decode()

    @staticmethod
    def _open(key: bytes, blob: str, aad: bytes) -> bytes:
        raw = base64.b64decode(blob)
        return AESGCM(key).decrypt(raw[:12], raw[12:], aad)

    # ---- state
    def exists(self) -> bool:
        return self.db.conn.execute("SELECT 1 FROM vault_meta WHERE id=1").fetchone() is not None

    def unlocked(self) -> bool:
        if self._key is not None and (self.clock() - self._last).total_seconds() > self.idle:
            self.lock()
        return self._key is not None

    def lock(self) -> None:
        self._key = None

    def _need(self) -> bytes:
        if not self.unlocked():
            raise VaultError("The vault is locked")
        self._last = self.clock()
        return self._key  # type: ignore[return-value]

    def setup(self, master: str) -> None:
        if self.exists():
            raise VaultError("A vault already exists")
        if len(master) < 12 or strength(master)["score"] < 3:
            raise VaultError("Master password too weak: use 12+ characters and mix words, numbers and symbols (a long passphrase is fine)")
        salt = os.urandom(16)
        key = self._derive(master, salt, self.kdf)
        with self.db.transaction() as c:
            c.execute("INSERT INTO vault_meta (id, salt, kdf, verifier, created_at, failed) VALUES (1,?,?,?,?,0)", (base64.b64encode(salt).decode(), json.dumps(self.kdf), self._seal(key, VERIFY_TEXT, b"verify"), self.clock().isoformat()))
        self._key, self._last = key, self.clock()

    def unlock(self, master: str) -> bool:
        row = self.db.conn.execute("SELECT * FROM vault_meta WHERE id=1").fetchone()
        if row is None:
            raise VaultError("No vault yet - create one first")
        now = self.clock()
        if row["locked_until"] and dt.datetime.fromisoformat(row["locked_until"]) > now:
            raise VaultError(f"Too many attempts - try again in {int((dt.datetime.fromisoformat(row['locked_until']) - now).total_seconds()) + 1} s")
        kdf = json.loads(row["kdf"])
        key = self._derive(master, base64.b64decode(row["salt"]), kdf)
        try:
            ok = self._open(key, row["verifier"], b"verify") == VERIFY_TEXT
        except InvalidTag:
            ok = False
        with self.db.transaction() as c:
            if ok:
                c.execute("UPDATE vault_meta SET failed=0, locked_until=NULL WHERE id=1")
            else:
                n = row["failed"] + 1
                c.execute("UPDATE vault_meta SET failed=?, locked_until=? WHERE id=1", (n, (now + dt.timedelta(seconds=min(300, 2 ** (n - 2)))).isoformat() if n >= 3 else None))
        if not ok:
            return False
        self._key, self._last, self.kdf = key, now, kdf
        return True

    def change_master(self, old: str, new: str) -> None:
        """Re-encrypt every entry under a new master password (one transaction; nothing changes if anything fails)."""
        if not self.unlock(old):
            raise VaultError("The current master password is wrong")
        if len(new) < 12 or strength(new)["score"] < 3:
            raise VaultError("The new master password is too weak")
        entries = self.entries()
        salt = os.urandom(16)
        key = self._derive(new, salt, self.kdf)
        with self.db.transaction() as c:
            c.execute("UPDATE vault_meta SET salt=?, kdf=?, verifier=?, failed=0, locked_until=NULL WHERE id=1", (base64.b64encode(salt).decode(), json.dumps(self.kdf), self._seal(key, VERIFY_TEXT, b"verify")))
            for e in entries:
                c.execute("UPDATE vault_entries SET blob=? WHERE id=?", (self._seal(key, json.dumps(self._plain(e)).encode(), e["id"].encode()), e["id"]))
        self._key = key

    # ---- entries
    FIELDS = ("site", "url", "username", "password", "notes", "tags", "favorite", "totp", "used_at", "used_count", "pw_changed_at", "history")
    DEFAULT = {"tags": [], "history": [], "favorite": False, "used_count": 0}

    @classmethod
    def _plain(cls, e: Dict[str, Any]) -> Dict[str, Any]:
        return {k: e.get(k, cls.DEFAULT.get(k, "")) for k in cls.FIELDS}

    @staticmethod
    def _check(site: str, url: str) -> None:
        if not site.strip():
            raise VaultError("Enter the site or service name")
        if url and not re.match(r"^https?://[^\s]+$", url):
            raise VaultError("The address must start with http:// or https://")

    def add(self, site: str, username: str, password: str, url: str = "", notes: str = "", tags: Optional[List[str]] = None, favorite: bool = False, totp: str = "") -> str:
        key = self._need()
        self._check(site, url)
        if not password:
            raise VaultError("Enter or generate a password")
        eid, now = new_id(), self.clock().isoformat()
        rec = {**self.DEFAULT, "site": site.strip()[:200], "url": url.strip()[:500], "username": username.strip()[:200], "password": password, "notes": notes[:5000], "tags": [t.strip()[:40] for t in (tags or []) if t.strip()][:12],
               "favorite": bool(favorite), "totp": normalize_totp(totp), "used_at": "", "used_count": 0, "pw_changed_at": now, "history": []}
        with self.db.transaction() as c:
            c.execute("INSERT INTO vault_entries (id, blob, created_at, updated_at) VALUES (?,?,?,?)", (eid, self._seal(key, json.dumps(rec).encode(), eid.encode()), now, now))
        return eid

    def get(self, eid: str) -> Dict[str, Any]:
        key = self._need()
        row = self.db.conn.execute("SELECT * FROM vault_entries WHERE id=?", (eid,)).fetchone()
        if row is None:
            raise KeyError(eid)
        try:
            rec = json.loads(self._open(key, row["blob"], eid.encode()))
        except InvalidTag as exc:
            raise VaultError("This entry is damaged or was tampered with") from exc
        return {"id": eid, **{k: rec.get(k, self.DEFAULT.get(k, "")) for k in self.FIELDS}, "created_at": row["created_at"], "updated_at": row["updated_at"], "pw_changed_at": rec.get("pw_changed_at") or row["created_at"]}

    def update(self, eid: str, **fields: Any) -> Dict[str, Any]:
        cur = self.get(eid)
        bad = set(fields) - {"site", "url", "username", "password", "notes", "tags", "favorite", "totp"}
        if bad:
            raise VaultError(f"Unknown field(s): {sorted(bad)}")
        if "totp" in fields:
            fields["totp"] = normalize_totp(fields["totp"])
        if "password" in fields and fields["password"] != cur["password"]:
            if not fields["password"]:
                raise VaultError("Enter or generate a password")
            cur["history"] = ([{"password": cur["password"], "changed_at": cur["pw_changed_at"]}] + list(cur["history"]))[:5]      # the last five passwords stay recoverable
            cur["pw_changed_at"] = self.clock().isoformat()
        cur.update(fields)
        self._check(cur["site"], cur["url"])
        with self.db.transaction() as c:
            c.execute("UPDATE vault_entries SET blob=?, updated_at=? WHERE id=?", (self._seal(self._need(), json.dumps(self._plain(cur)).encode(), eid.encode()), self.clock().isoformat(), eid))
        return self.get(eid)

    def touch_used(self, eid: str) -> None:
        """Remember that an entry was just used (copied / opened) - without counting it as an edit."""
        cur = self.get(eid)
        cur["used_at"], cur["used_count"] = self.clock().isoformat(), int(cur["used_count"]) + 1
        with self.db.transaction() as c:
            c.execute("UPDATE vault_entries SET blob=? WHERE id=?", (self._seal(self._need(), json.dumps(self._plain(cur)).encode(), eid.encode()), eid))

    def delete(self, eid: str) -> bool:
        self._need()
        with self.db.transaction() as c:
            return c.execute("DELETE FROM vault_entries WHERE id=?", (eid,)).rowcount > 0

    def entries(self, query: str = "") -> List[Dict[str, Any]]:
        out = [self.get(r["id"]) for r in self.db.conn.execute("SELECT id FROM vault_entries ORDER BY created_at")]
        q = query.strip().lower()
        if q:
            out = [e for e in out if q in e["site"].lower() or q in e["username"].lower() or q in e["url"].lower() or any(q in t.lower() for t in e["tags"])]
        return sorted(out, key=lambda e: e["site"].lower())

    def audit(self, old_days: int = 365) -> Dict[str, Any]:
        """Weak, reused and old passwords - computed in memory, never stored."""
        es = self.entries()
        by_pw: Dict[str, List[str]] = {}
        for e in es:
            by_pw.setdefault(e["password"], []).append(e["id"])
        cutoff = (self.clock() - dt.timedelta(days=old_days)).isoformat()
        return {"total": len(es), "weak": [e["id"] for e in es if strength(e["password"])["score"] < 2], "reused": [ids for ids in by_pw.values() if len(ids) > 1], "old": [e["id"] for e in es if (e["pw_changed_at"] or e["updated_at"]) < cutoff]}

    def import_csv(self, path: Path) -> Dict[str, int]:
        """Bring passwords over from a browser / manager CSV export (Chrome, Edge, Firefox, Bitwarden, 1Password style columns). Rows without a password are skipped; duplicates (same site + user) are skipped."""
        p = Path(path)
        if p.stat().st_size > MAX_IMPORT_BYTES:
            raise VaultError("The file is too large")
        self._need()
        pick = lambda row, names: next((row[k].strip() for k in row if k and k.strip().lower() in names and row[k]), "")
        have = {(e["site"].lower(), e["username"].lower()) for e in self.entries()}
        added = skipped = invalid = 0
        try:
            with open(p, newline="", encoding="utf-8-sig") as fh:
                for i, row in enumerate(csv.DictReader(fh)):
                    if i >= 5000:
                        break
                    pw, url = pick(row, {"password", "login_password"}), pick(row, {"url", "login_uri", "website", "uri", "web site"})
                    name = pick(row, {"name", "title", "site"}) or re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
                    user = pick(row, {"username", "login_username", "login", "user", "email"})
                    if not pw or not name:
                        invalid += 1; continue
                    if (name.lower(), user.lower()) in have:
                        skipped += 1; continue
                    try:
                        self.add(name, user, pw, url if re.match(r"^https?://\S+$", url) else "", pick(row, {"note", "notes", "extra", "comments"}))
                    except VaultError:
                        invalid += 1; continue
                    have.add((name.lower(), user.lower())); added += 1
        except (UnicodeDecodeError, csv.Error) as exc:
            raise VaultError("This is not a readable CSV file") from exc
        return {"added": added, "skipped": skipped, "invalid": invalid}

    # ---- independent encrypted export / import
    def export_file(self, path: Path, export_password: str) -> int:
        es = self.entries()
        if len(export_password) < 12 or strength(export_password)["score"] < 3:
            raise VaultError("Use a strong password for the export file (12+ characters)")
        salt = os.urandom(16)
        key = self._derive(export_password, salt, self.kdf)
        doc = {"format": "freelog-vault", "v": 1, "kdf": self.kdf, "salt": base64.b64encode(salt).decode(), "blob": self._seal(key, json.dumps([self._plain(e) | {"id": e["id"]} for e in es]).encode(), b"export")}
        path = Path(path); path.write_text(json.dumps(doc), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return len(es)

    def import_file(self, path: Path, export_password: str) -> Dict[str, int]:
        """Merge an export into this (unlocked) vault. An entry with the same site + user name is skipped, never overwritten."""
        self._need()
        p = Path(path)
        if p.stat().st_size > MAX_IMPORT_BYTES:
            raise VaultError("The file is too large to be a vault export")
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if doc.get("format") != "freelog-vault" or doc.get("v") != 1:
                raise ValueError
            key = self._derive(export_password, base64.b64decode(doc["salt"]), {**KDF, **doc["kdf"]})
            items = json.loads(self._open(key, doc["blob"], b"export"))
        except InvalidTag as exc:
            raise VaultError("Wrong password for this file") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise VaultError("This is not a FreeLog vault export") from exc
        have = {(e["site"].lower(), e["username"].lower()) for e in self.entries()}
        added = skipped = 0
        for it in items:
            if (it["site"].lower(), it["username"].lower()) in have:
                skipped += 1; continue
            self.add(it["site"], it.get("username", ""), it["password"], it.get("url", ""), it.get("notes", ""), it.get("tags", [])); added += 1
        return {"added": added, "skipped": skipped}
