"""Tech news & daily learning: RSS / Atom feeds you choose (Hacker News, GitHub, DEV, Real Python, MDN, Zoomit, Digiato ... or any URL), fetched politely, cached locally so the page works offline, with
read / bookmark state and search. Network use is optional: offline, the cached articles stay available and nothing breaks.

Safety: only http(s) URLs; XML with a DOCTYPE / ENTITY is refused (no entity-expansion attacks); responses are size-capped; summaries are stripped of HTML; unsafe link schemes are dropped."""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import now_utc

MAX_BYTES = 2_000_000
KEEP_PER_SOURCE = 150
KEEP_DAYS = 60
TIMEOUT = 12
UA = "FreeLog/7 (+local desktop feed reader)"
FLAGS = ("read", "bookmarked")
DEFAULTS = [("Hacker News", "https://hnrss.org/frontpage", "en"), ("DEV Community", "https://dev.to/feed", "en"), ("GitHub Blog", "https://github.blog/feed/", "en"), ("Real Python", "https://realpython.com/atom.xml", "en"),
            ("MDN Blog", "https://developer.mozilla.org/en-US/blog/rss.xml", "en"), ("The Verge – Tech", "https://www.theverge.com/rss/tech/index.xml", "en"), ("زومیت", "https://www.zoomit.ir/feed/", "fa"), ("دیجیاتو", "https://digiato.com/feed", "fa")]


class NewsError(ValueError):
    """Invalid source or feed (message is user-facing)."""


def safe_url(url: str) -> str:
    u = (url or "").strip()
    p = urllib.parse.urlparse(u)
    if len(u) > 500 or p.scheme not in ("http", "https") or not p.netloc or re.search(r"[\s\x00-\x1f]", u):
        raise NewsError("The address must be a valid http:// or https:// link")
    return u


class _Strip(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True); self.out: List[str] = []; self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def plain(text: str, limit: int = 400) -> str:
    p = _Strip()
    try:
        p.feed(text or ""); p.close()
    except Exception:  # noqa: BLE001
        return html.unescape(re.sub(r"<[^>]+>", " ", text or ""))[:limit]
    return re.sub(r"\s+", " ", "".join(p.out)).strip()[:limit]


def parse_date(s: Optional[str]) -> Optional[dt.datetime]:
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def parse_feed(data: bytes) -> List[Dict[str, Any]]:
    """RSS 2.0 or Atom -> [{'guid','title','link','summary','published'}]. An entry without a (safe) link is kept with link ''. Raises NewsError for anything that is not a plain feed."""
    if b"<!doctype" in data[:4096].lower() or b"<!entity" in data[:20000].lower():
        raise NewsError("Feed refused: it contains a DOCTYPE / ENTITY declaration")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("This address does not return a valid feed") from exc
    tag = lambda e: e.tag.split("}")[-1]
    entries = [e for e in root.iter() if tag(e) in ("item", "entry")]
    if not entries and tag(root) not in ("rss", "feed", "RDF"):
        raise NewsError("This address does not return a feed")
    out: List[Dict[str, Any]] = []
    for e in entries:
        f = {tag(c): c for c in e}
        title = plain((f["title"].text or "") if "title" in f else "", 300)
        if not title:
            continue
        link = ""
        if tag(e) == "entry":
            link = next((c.get("href") for c in e if tag(c) == "link" and c.get("rel") in (None, "alternate") and c.get("href")), "")
        elif "link" in f:
            link = (f["link"].text or "").strip()
        try:
            link = safe_url(link)
        except NewsError:
            link = ""
        body = next((f[k].text for k in ("encoded", "content", "description", "summary") if k in f and f[k].text), "")
        date = next((f[k].text for k in ("pubDate", "published", "updated", "date") if k in f and f[k].text), None)
        guid = ((f["guid"].text if "guid" in f else None) or (f["id"].text if "id" in f else None) or link or title).strip()
        out.append({"guid": guid[:500], "title": title, "link": link, "summary": plain(body), "published": parse_date(date)})
    return out


def http_fetch(url: str) -> bytes:
    req = urllib.request.Request(safe_url(url), headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise NewsError(f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise NewsError("No connection") from exc
    if len(data) > MAX_BYTES:
        raise NewsError("The feed is too large")
    return data


# ------------------------------------------------------------------ sources
def ensure_defaults(db: Database) -> None:
    st = Store(db)
    if db.get_setting("news_seeded", False):
        return
    for name, url, lang in DEFAULTS:
        if not st.rows("news_sources", "url=?", (url,)):
            st.add("news_sources", name=name, url=url, lang=lang, enabled=1)
    db.set_setting("news_seeded", True)


def sources(db: Database) -> List[Dict[str, Any]]:
    return Store(db).rows("news_sources")


def add_source(db: Database, name: str, url: str, lang: str = "en") -> Dict[str, Any]:
    if not (name or "").strip():
        raise NewsError("Give the source a name")
    u = safe_url(url)
    st = Store(db)
    if st.rows("news_sources", "url=?", (u,)):
        raise NewsError("This source is already in the list")
    return st.add("news_sources", name=name.strip()[:80], url=u, lang=lang if lang in ("en", "fa") else "en", enabled=1)


def remove_source(db: Database, sid: str) -> bool:
    st = Store(db)
    return bool(st.get("news_sources", sid)) and (st.delete("news_sources", sid) or True)


def set_enabled(db: Database, sid: str, on: bool) -> None:
    Store(db).update("news_sources", sid, enabled=int(on))


def due_for_refresh(db: Database, hours: float = 3, now: Optional[dt.datetime] = None) -> bool:
    if not db.get_setting("news_enabled", True):
        return False
    last = db.get_setting("news_last_refresh")
    return not last or ((now or now_utc()) - dt.datetime.fromisoformat(last)) >= dt.timedelta(hours=hours)


# ------------------------------------------------------------------ fetching
def refresh(db: Database, fetcher: Callable[[str], bytes] = http_fetch, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Fetch every enabled source. One failing source never stops the others. Old unbookmarked articles are removed. -> {'new', 'fetched', 'errors': {source name: reason}}"""
    now, st = now or now_utc(), Store(db)
    new, fetched, errors = 0, 0, {}
    for s in st.rows("news_sources", "enabled=1"):
        try:
            items = parse_feed(fetcher(s["url"]))
        except (NewsError, OSError, ValueError) as exc:
            st.update("news_sources", s["id"], last_error=str(exc)[:200] or "error"); errors[s["name"]] = str(exc)[:200] or "error"; continue
        fetched += 1
        have = {r[0] for r in db.conn.execute("SELECT guid FROM news_items WHERE source_id=?", (s["id"],))}
        with db.transaction() as c:
            for it in items[:KEEP_PER_SOURCE]:
                if it["guid"] in have:
                    continue
                c.execute("INSERT INTO news_items (id, source_id, guid, title, link, summary, published, fetched, read, bookmarked) VALUES (?,?,?,?,?,?,?,?,0,0)",
                          (uuid.uuid4().hex, s["id"], it["guid"], it["title"], it["link"], it["summary"], (it["published"] or now).isoformat(), now.isoformat())); new += 1; have.add(it["guid"])
        st.update("news_sources", s["id"], last_ok=now.isoformat(), last_error="")
    with db.transaction() as c:
        c.execute("DELETE FROM news_items WHERE bookmarked=0 AND published < ?", ((now - dt.timedelta(days=KEEP_DAYS)).isoformat(),))
        for s in st.rows("news_sources"):
            c.execute("DELETE FROM news_items WHERE source_id=? AND bookmarked=0 AND id NOT IN (SELECT id FROM news_items WHERE source_id=? ORDER BY published DESC LIMIT ?)", (s["id"], s["id"], KEEP_PER_SOURCE))
    db.set_setting("news_last_refresh", now.isoformat())
    return {"new": new, "fetched": fetched, "errors": errors}


# ------------------------------------------------------------------ reading
def items(db: Database, source_id: Optional[str] = None, unread: bool = False, bookmarked: bool = False, query: str = "", limit: int = 60, lang: Optional[str] = None) -> List[Dict[str, Any]]:
    where, args = ["s.enabled=1"], []
    if source_id:
        where.append("i.source_id=?"); args.append(source_id)
    if unread:
        where.append("i.read=0")
    if bookmarked:
        where.append("i.bookmarked=1")
    if lang:
        where.append("s.lang=?"); args.append(lang)
    for w in (query or "").split():
        where.append("(i.title LIKE ? OR i.summary LIKE ?)"); args += [f"%{w}%", f"%{w}%"]
    rows = db.conn.execute(f"SELECT i.*, s.name AS source, s.lang AS lang FROM news_items i JOIN news_sources s ON s.id=i.source_id WHERE {' AND '.join(where)} ORDER BY i.published DESC LIMIT ?", args + [limit]).fetchall()
    return [dict(r) for r in rows]


def unread_count(db: Database, source_id: Optional[str] = None) -> int:
    return db.conn.execute("SELECT COUNT(*) FROM news_items i JOIN news_sources s ON s.id=i.source_id WHERE i.read=0 AND s.enabled=1" + (" AND i.source_id=?" if source_id else ""), (source_id,) if source_id else ()).fetchone()[0]


def unread_by_source(db: Database) -> Dict[str, int]:
    return {r[0]: r[1] for r in db.conn.execute("SELECT i.source_id, COUNT(*) FROM news_items i JOIN news_sources s ON s.id=i.source_id WHERE i.read=0 AND s.enabled=1 GROUP BY i.source_id")}


def set_flag(db: Database, item_id: str, **flags: int) -> None:
    bad = set(flags) - set(FLAGS)
    if bad:
        raise NewsError(f"Unknown flag(s): {sorted(bad)}")
    if Store(db).get("news_items", item_id) is None:
        raise KeyError(item_id)
    Store(db).update("news_items", item_id, **{k: int(bool(v)) for k, v in flags.items()})


def toggle_bookmark(db: Database, item_id: str) -> bool:
    row = Store(db).get("news_items", item_id)
    if row is None:
        raise KeyError(item_id)
    Store(db).update("news_items", item_id, bookmarked=0 if row["bookmarked"] else 1)
    return not row["bookmarked"]


def mark_all_read(db: Database, source_id: Optional[str] = None) -> int:
    with db.transaction() as c:
        return c.execute("UPDATE news_items SET read=1 WHERE read=0" + (" AND source_id=?" if source_id else ""), (source_id,) if source_id else ()).rowcount


def digest(db: Database, n: int = 3) -> List[Dict[str, Any]]:
    """The few newest unread articles (for a morning notification or the dashboard)."""
    return items(db, unread=True, limit=n)


def open_url(item: Dict[str, Any]) -> str:
    """The link, re-validated right before it is opened."""
    return safe_url(item["link"])
