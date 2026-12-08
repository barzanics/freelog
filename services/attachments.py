"""Attachments: any number of images, voice notes, documents or other files on a task, a sub-task or a check-list item.

* **Content-addressed storage**: a file is stored once under ``<data>/attachments/<aa>/<sha256><ext>``; attaching the same file twice (to one or many items) shares one copy; the copy is deleted when its
  last reference goes. The name you see is kept separately.
* **Safe by construction**: stored names never come from the user (hash + a sanitised extension), display names are stripped of paths / control characters / reserved Windows names, size and count are
  limited, executables and scripts are flagged ``risky`` and are never opened automatically, and every file path is checked to stay inside the attachments folder.
* Images get a small thumbnail (Pillow, optional). Nothing here is ever included in client reports or the portal."""
from __future__ import annotations

import datetime as dt
import hashlib
import mimetypes
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import now_utc, tr

MAX_BYTES_DEFAULT = 50 * 1024 * 1024
MAX_PER_OWNER = 60
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".svg"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".aac", ".wma", ".amr"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv", ".rtf", ".odt", ".ods", ".json", ".zip", ".7z", ".rar"}
RISKY_EXT = {".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".hta", ".lnk", ".jar", ".sh", ".app", ".dll", ".reg", ".pif", ".cpl", ".apk"}
RESERVED = {"con", "prn", "aux", "nul", *{f"com{i}" for i in range(1, 10)}, *{f"lpt{i}" for i in range(1, 10)}}


class AttachmentError(ValueError):
    """The file cannot be attached (message is user-facing)."""


def kind_of(name: str, mime: str = "") -> str:
    ext = Path(name).suffix.lower()
    m = (mime or mimetypes.guess_type(name)[0] or "").lower()
    if ext in IMAGE_EXT or m.startswith("image/"):
        return "image"
    if ext in AUDIO_EXT or m.startswith("audio/"):
        return "audio"
    if ext in VIDEO_EXT or m.startswith("video/"):
        return "video"
    return "document" if ext in DOC_EXT or m.startswith("text/") or m == "application/pdf" else "other"


def clean_name(name: str, fallback: str = "file") -> str:
    """A display name that is safe everywhere: no directories, no control characters, no reserved device names, limited length (Persian and other Unicode names are kept)."""
    n = unicodedata.normalize("NFC", str(name or "")).replace("\\", "/").split("/")[-1]
    n = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", n).strip(" .")
    if not n or n in (".", ".."):
        n = fallback
    stem, dot, ext = n.rpartition(".")
    base = stem if dot else n
    if base.lower() in RESERVED:
        n = "_" + n
    return n[:120]


def _safe_ext(name: str) -> str:
    ext = Path(name).suffix.lower()
    return ext if re.fullmatch(r"\.[a-z0-9]{1,8}", ext) else ""


def is_risky(name: str) -> bool:
    return _safe_ext(name) in RISKY_EXT


def root(data_dir: Path) -> Path:
    r = Path(data_dir) / "attachments"
    r.mkdir(parents=True, exist_ok=True)
    return r


def path_of(data_dir: Path, row: Dict[str, Any]) -> Path:
    """The file of an attachment - verified to be inside the attachments folder."""
    base = root(data_dir).resolve()
    p = (base / row["stored"][:2] / row["stored"]).resolve()
    if base not in p.parents or not re.fullmatch(r"[0-9a-f]{64}(\.[a-z0-9]{1,8})?", row["stored"]):
        raise AttachmentError("Invalid attachment reference")
    return p


def _max_bytes(db: Database) -> int:
    return int(float(db.get_setting("attach_max_mb", 50)) * 1024 * 1024)


def add_bytes(db: Database, data_dir: Path, owner_id: str, data: bytes, name: str, owner_type: str = "task", mime: str = "", note: str = "", now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Attach raw bytes (a pasted screenshot, a recorded voice note, a dropped file already read into memory)."""
    if not owner_id:
        raise AttachmentError(tr("اول تسک را ذخیره کن", "Save the task first"))
    if not data:
        raise AttachmentError(tr("فایل خالی است", "The file is empty"))
    if len(data) > _max_bytes(db):
        raise AttachmentError(tr(f"فایل بزرگ‌تر از {_max_bytes(db) // 1048576} مگابایت است", f"The file is larger than {_max_bytes(db) // 1048576} MB"))
    st = Store(db)
    if db.conn.execute("SELECT COUNT(*) FROM attachments WHERE owner_id=?", (owner_id,)).fetchone()[0] >= MAX_PER_OWNER:
        raise AttachmentError(tr(f"حداکثر {MAX_PER_OWNER} پیوست برای هر مورد", f"At most {MAX_PER_OWNER} attachments per item"))
    display = clean_name(name)
    sha = hashlib.sha256(data).hexdigest()
    stored = sha + _safe_ext(display)
    dest = root(data_dir) / sha[:2] / stored
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(dest)                                                    # atomic: an interrupted write never leaves a half file under the final name
    return st.add("attachments", owner_id=owner_id, owner_type=owner_type, name=display, stored=stored, mime=(mime or mimetypes.guess_type(display)[0] or "")[:100], kind=kind_of(display, mime), size=len(data),
                  sha256=sha, note=note[:500], risky=int(is_risky(display)), added_at=(now or now_utc()).isoformat())


def add_file(db: Database, data_dir: Path, owner_id: str, src: Union[str, Path], owner_type: str = "task", note: str = "", now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    p = Path(src)
    if not p.is_file():
        raise AttachmentError(tr("فایل پیدا نشد", "File not found"))
    if p.stat().st_size > _max_bytes(db):
        raise AttachmentError(tr(f"فایل بزرگ‌تر از {_max_bytes(db) // 1048576} مگابایت است", f"The file is larger than {_max_bytes(db) // 1048576} MB"))
    return add_bytes(db, data_dir, owner_id, p.read_bytes(), p.name, owner_type, note=note, now=now)


def add_many(db: Database, data_dir: Path, owner_id: str, sources: Iterable[Union[str, Path, Tuple[bytes, str]]], owner_type: str = "task") -> Dict[str, Any]:
    """Attach several things at once (paths or ``(bytes, name)`` pairs). One bad file never stops the others: returns {'added': [...], 'failed': [(name, reason)]}."""
    added, failed = [], []
    for s in sources:
        label = s[1] if isinstance(s, tuple) else str(s)
        try:
            added.append(add_bytes(db, data_dir, owner_id, s[0], s[1], owner_type) if isinstance(s, tuple) else add_file(db, data_dir, owner_id, s, owner_type))
        except (AttachmentError, OSError) as exc:
            failed.append((Path(label).name or label, str(exc)))
    return {"added": added, "failed": failed}


def for_owner(db: Database, owner_id: str) -> List[Dict[str, Any]]:
    return Store(db).rows("attachments", "owner_id=?", (owner_id,), "added_at, name")


def counts(db: Database, owner_ids: Iterable[str]) -> Dict[str, int]:
    ids = list(owner_ids)
    if not ids:
        return {}
    q = ",".join("?" * len(ids))
    return {r[0]: r[1] for r in db.conn.execute(f"SELECT owner_id, COUNT(*) FROM attachments WHERE owner_id IN ({q}) GROUP BY owner_id", ids)}


def _release(db: Database, data_dir: Path, rows: List[Dict[str, Any]]) -> int:
    """Delete the files whose last reference was just removed."""
    freed = 0
    for r in rows:
        if db.conn.execute("SELECT 1 FROM attachments WHERE stored=? LIMIT 1", (r["stored"],)).fetchone() is None:
            try:
                p = path_of(data_dir, r)
                if p.exists():
                    p.unlink(); freed += 1
                th = thumb_path(data_dir, r)
                if th.exists():
                    th.unlink()
            except (OSError, AttachmentError):
                pass
    return freed


def remove(db: Database, data_dir: Path, attachment_id: str) -> bool:
    st = Store(db)
    row = st.get("attachments", attachment_id)
    if row is None:
        return False
    st.delete("attachments", attachment_id)
    _release(db, data_dir, [row])
    return True


def purge_owner(db: Database, data_dir: Path, owner_id: str) -> int:
    """Remove every attachment of a deleted task / item (and the files nobody else uses)."""
    rows = Store(db).rows("attachments", "owner_id=? OR owner_id LIKE ?", (owner_id, owner_id + ":%"))        # the item itself and its check-list items (<id>:cl:<hash>)
    with db.transaction() as c:
        c.execute("DELETE FROM attachments WHERE owner_id=? OR owner_id LIKE ?", (owner_id, owner_id + ":%"))
    return _release(db, data_dir, rows)


def purge_task_tree(db: Database, data_dir: Path, task_id: str) -> int:
    """A deleted task takes its sub-tasks' and check-list items' attachments with it."""
    ids = [task_id] + [r[0] for r in db.conn.execute("SELECT id FROM entries WHERE parent_id=?", (task_id,))]
    return sum(purge_owner(db, data_dir, i) for i in ids)


def checklist_owner(task_id: str, text: str) -> str:
    """A stable owner id for a check-list item of a task (the item's text decides it, so reordering never loses attachments)."""
    return f"{task_id}:cl:{hashlib.sha1(text.strip().lower().encode('utf-8')).hexdigest()[:10]}"


def purge_orphans(db: Database, data_dir: Path) -> Dict[str, int]:
    """Housekeeping: attachments whose task no longer exists, and files on disk no row refers to."""
    ids = {r[0] for r in db.conn.execute("SELECT id FROM entries")}
    rows = Store(db).rows("attachments")
    gone = [r for r in rows if r["owner_id"] not in ids]
    for r in gone:
        Store(db).delete("attachments", r["id"])
    _release(db, data_dir, gone)
    live = {r[0] for r in db.conn.execute("SELECT DISTINCT stored FROM attachments")}
    stray = 0
    for f in root(data_dir).glob("*/*"):
        if f.is_file() and f.name not in live and not f.name.endswith(".part") and f.parent.name != "thumbs":
            f.unlink(); stray += 1
    return {"rows": len(gone), "files": stray}


def verify(db: Database, data_dir: Path, row: Dict[str, Any]) -> bool:
    """Is the stored file still exactly what was attached? (detects a damaged / replaced file)"""
    try:
        return hashlib.sha256(path_of(data_dir, row).read_bytes()).hexdigest() == row["sha256"]
    except (OSError, AttachmentError):
        return False


def thumb_path(data_dir: Path, row: Dict[str, Any]) -> Path:
    return root(data_dir) / "thumbs" / (row["sha256"][:32] + ".png")


def thumbnail(data_dir: Path, row: Dict[str, Any], size: int = 160) -> Optional[Path]:
    """A small PNG preview of an image attachment (None for other kinds or when Pillow / the image is unusable)."""
    if row["kind"] != "image" or Path(row["name"]).suffix.lower() == ".svg":
        return None
    out = thumb_path(data_dir, row)
    if out.exists():
        return out
    try:
        from PIL import Image
        with Image.open(path_of(data_dir, row)) as im:
            im.thumbnail((size, size))
            out.parent.mkdir(parents=True, exist_ok=True)
            im.convert("RGBA").save(out, "PNG")
        return out
    except Exception:  # noqa: BLE001 - a corrupt image must not break the task dialog
        return None


def export_copy(db: Database, data_dir: Path, attachment_id: str, dest: Union[str, Path]) -> Path:
    """Save a copy of an attachment under its display name (e.g. to share it)."""
    row = Store(db).get("attachments", attachment_id)
    if row is None:
        raise KeyError(attachment_id)
    dest = Path(dest)
    if dest.is_dir():
        dest = dest / row["name"]
    shutil.copyfile(path_of(data_dir, row), dest)
    return dest


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n} B"


def quick_task_with_attachments(db: Database, data_dir: Path, text: str, sources: Iterable[Union[str, Path, Tuple[bytes, str]]], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Quick submit: one line of text + whatever was pasted / dropped = a planned task (for today) with all the attachments."""
    from . import dash_data
    entry = dash_data.quick_add_task(db, text, now)
    res = add_many(db, data_dir, entry.id, sources)
    return {"entry": entry, **res}
