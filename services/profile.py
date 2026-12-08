"""The user's own profile: name, role, company, contact details and a picture. These feed the header, the report signature and the client-facing footer."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.database import Database

FIELDS = {"name": "user_name", "role": "user_role", "company": "company_name", "email": "company_email", "phone": "company_phone", "website": "company_website", "tax_id": "company_tax_id", "bio": "user_bio"}
MAX = {"name": 60, "role": 80, "company": 100, "email": 120, "phone": 40, "website": 200, "tax_id": 60, "bio": 500}
EMAIL = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")


class ProfileError(ValueError):
    """Invalid profile data (message is user-facing)."""


def get(db: Database, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    out = {k: str(db.get_setting(v, "") or "") for k, v in FIELDS.items()}
    av = db.get_setting("user_avatar", "")
    out["avatar"] = str(Path(data_dir) / av) if av and data_dir and (Path(data_dir) / av).exists() else ""
    return out


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s or "").strip()


def set_profile(db: Database, **kw: str) -> Dict[str, Any]:
    bad = set(kw) - set(FIELDS)
    if bad:
        raise ProfileError(f"Unknown field(s): {sorted(bad)}")
    vals = {k: clean(v) for k, v in kw.items()}
    if "name" in vals and not vals["name"]:
        raise ProfileError("Enter your name")
    for k, v in vals.items():
        if len(v) > MAX[k]:
            raise ProfileError(f"{k} is too long (max {MAX[k]} characters)")
    if vals.get("email") and not EMAIL.match(vals["email"]):
        raise ProfileError("Invalid e-mail address")
    if vals.get("website") and not re.match(r"^https?://[^\s]+$", vals["website"]):
        raise ProfileError("The website must start with http:// or https://")
    if vals.get("phone") and not re.match(r"^[0-9+\-() ۰-۹]{4,40}$", vals["phone"]):
        raise ProfileError("Invalid phone number")
    for k, v in vals.items():
        db.set_setting(FIELDS[k], v)
    if "name" in vals:
        db.set_setting("author_name", vals["name"])                       # the report signature follows the profile
    return get(db)


def set_avatar(db: Database, data_dir: Path, src: Path) -> Path:
    """Centre-crop to a square, resize to 256 px and store as PNG inside the data folder (the original file is untouched)."""
    from PIL import Image
    src = Path(src)
    if not src.is_file() or src.stat().st_size > 12_000_000:
        raise ProfileError("Choose an image file smaller than 12 MB")
    try:
        im = Image.open(src); im.verify(); im = Image.open(src).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        raise ProfileError("This file is not a valid image") from exc
    w, h = im.size
    side = min(w, h)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2)).resize((256, 256), Image.LANCZOS)
    out = Path(data_dir) / "avatar.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    db.set_setting("user_avatar", "avatar.png")
    return out


def remove_avatar(db: Database, data_dir: Path) -> None:
    p = Path(data_dir) / "avatar.png"
    if p.exists():
        p.unlink()
    db.set_setting("user_avatar", "")
