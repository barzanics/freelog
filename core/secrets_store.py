"""Encrypted storage for secrets (SMTP password ...). The OS keyring is used when available; otherwise Fernet (AES-128-CBC + HMAC) with a key file next to the database (mode 600).
Values are never written to the settings table in clear text."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from .database import Database

log = logging.getLogger("worktracker.secrets")


class SecretStore:
    def __init__(self, db: Database, data_dir: Path, use_keyring: bool = True) -> None:
        self.db, self.dir, self.use_keyring = db, Path(data_dir), use_keyring

    def _keyring(self):
        if not self.use_keyring:
            return None
        try:
            import keyring
            return keyring
        except Exception:  # noqa: BLE001
            return None

    def _fernet(self):
        from cryptography.fernet import Fernet
        kf = self.dir / "secret.key"
        if not kf.exists():
            kf.parent.mkdir(parents=True, exist_ok=True)
            kf.write_bytes(Fernet.generate_key())
            try:
                os.chmod(kf, 0o600)
            except OSError:
                pass
        return Fernet(kf.read_bytes())

    def set(self, name: str, value: str) -> None:
        kr = self._keyring()
        if kr is not None:
            try:
                kr.set_password("FreeLog", name, value); self.db.set_setting("secret:" + name, "keyring"); return
            except Exception:  # noqa: BLE001 - fall back to the file key
                log.info("keyring unavailable, using the key file", exc_info=True)
        self.db.set_setting("secret:" + name, self._fernet().encrypt(value.encode()).decode())

    def get(self, name: str) -> Optional[str]:
        stored = self.db.get_setting("secret:" + name)
        if not stored:
            return None
        if stored == "keyring":
            kr = self._keyring()
            return kr.get_password("FreeLog", name) if kr is not None else None
        try:
            return self._fernet().decrypt(stored.encode()).decode()
        except Exception:  # noqa: BLE001 - wrong / missing key: treat as not set
            return None

    def delete(self, name: str) -> None:
        self.db.set_setting("secret:" + name, "")
