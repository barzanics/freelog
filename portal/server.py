"""The local client portal. A small web server (standard library only) that listens on 127.0.0.1 and serves your clients - through long, signed, expiring links, no login - their approved
reports, the project status, pending deliverables to approve, and forms for feedback / comments.

Security model: loopback only by default (a LAN bind needs an explicit opt-in); every link is an HMAC-signed capability (scope + id + expiry) and an invalid / expired / tampered link gets the same
404; drafts are never served; request bodies are capped; per-address rate limit; no JavaScript; strict headers (CSP, no framing, no referrer); all output is auto-escaped; each request uses
its own database connection. Rotating the secret invalidates every link ever issued."""
from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from jinja2 import Environment, select_autoescape

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import now_utc
from ..reports import locale_us as us, render, service
from ..services import client_ops as ops, mailer, project_health as ph

log = logging.getLogger("worktracker.portal")
GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
SEGMENT = re.compile(r"^[A-Za-z0-9_\-\.]{10,300}$")
VISIBLE = ("approved", "sent", "acknowledged")
MAX_BODY, RATE_PER_MIN = 8192, 120


class Tokens:
    def __init__(self, secret: bytes) -> None:
        self.secret = secret

    def _sig(self, payload: str) -> str:
        return base64.urlsafe_b64encode(hmac.new(self.secret, payload.encode(), hashlib.sha256).digest()[:18]).decode().rstrip("=")

    def make(self, scope: str, ref: str, days: float = 60, now: Optional[float] = None) -> str:
        if "." in ref or "." in scope:
            raise ValueError("scope / ref must not contain '.'")
        payload = f"{scope}.{ref}.{int((now or time.time()) + days * 86400)}"
        return f"{payload}.{self._sig(payload)}"

    def verify(self, token: str, scope: str, now: Optional[float] = None) -> Optional[str]:
        if not SEGMENT.match(token or ""):
            return None
        try:
            payload, sig = token.rsplit(".", 1)
            sc, ref, exp = payload.split(".")
            if not hmac.compare_digest(sig, self._sig(payload)) or sc != scope or int(exp) < (now or time.time()):
                return None
            return ref
        except ValueError:
            return None


ENV = Environment(autoescape=select_autoescape(default=True, default_for_string=True))
PAGE = ENV.from_string("""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{{ title }}</title>
<style>body{font:15px/1.5 Inter,Arial,sans-serif;background:#F4F6F9;color:#1F2A37;margin:0}.w{max-width:820px;margin:24px auto;padding:0 16px}.c{background:#fff;border-radius:14px;padding:22px 26px;margin-bottom:16px;box-shadow:0 4px 18px rgba(31,42,55,.07)}
h1{margin:0 0 4px;font-size:24px}h2{font-size:14px;text-transform:uppercase;letter-spacing:.06em;color:#2F5D8C;margin:0 0 10px}.m{color:#6B7A8F}.bar{background:#E3E8EF;border-radius:99px;height:10px;overflow:hidden}.bar i{display:block;height:100%;background:#2F5D8C}
.chip{display:inline-block;padding:2px 10px;border-radius:99px;color:#fff;font-size:12px;font-weight:700}a{color:#2F5D8C}button{background:#2F5D8C;color:#fff;border:0;border-radius:8px;padding:8px 16px;font-weight:600;cursor:pointer}
button.o{background:#fff;color:#2F5D8C;border:1px solid #2F5D8C}textarea,select{width:100%;border:1px solid #DDE3EA;border-radius:8px;padding:8px;font:inherit;box-sizing:border-box}.ok{background:#E8F7EF;border:1px solid #9AD8B5;border-radius:8px;padding:10px 14px;margin-bottom:14px}
table{width:100%;border-collapse:collapse}td{padding:6px 4px;border-top:1px solid #EEF1F5}</style></head><body><div class="w">{% if banner %}<div class="ok">{{ banner }}</div>{% endif %}{{ body|safe }}</div></body></html>""")
PROJECT = ENV.from_string("""<div class="c"><h1>{{ p.name }}</h1><div class="m">{{ company }}</div>
<p><span class="chip" style="background:{{ color }}">{{ label }}</span> &nbsp; {{ '%.0f'|format(prog.pct) }}% complete{% if reason %} — <span class="m">{{ reason }}</span>{% endif %}</p><div class="bar"><i style="width:{{ prog.pct }}%"></i></div></div>
{% if milestones %}<div class="c"><h2>Milestones</h2><table>{% for m in milestones %}<tr><td>{{ m.name }}</td><td class="m">{{ m.due_label }}</td><td style="text-align:right"><b>{{ '%.0f'|format(m.pct) }}%</b></td></tr>{% endfor %}</table></div>{% endif %}
{% if pending %}<div class="c"><h2>Waiting for your review</h2>{% for d in pending %}<form method="post" action="/p/{{ token }}/decide" style="margin-bottom:14px"><b>{{ d.title }}</b>{% if d.ref.startswith('http') %} — <a href="{{ d.ref }}" rel="noopener noreferrer">open</a>{% endif %}
<input type="hidden" name="did" value="{{ d.id }}"><textarea name="feedback" rows="2" maxlength="2000" placeholder="Comments (optional)"></textarea><p><button name="decision" value="approved">Approve</button> <button class="o" name="decision" value="changes_requested">Request changes</button></p></form>{% endfor %}</div>{% endif %}
<div class="c"><h2>Reports</h2>{% if reports %}<table>{% for r in reports %}<tr><td><a href="/r/{{ r.token }}">{{ r.number }}</a></td><td class="m">{{ r.title }}</td><td class="m" style="text-align:right">{{ r.when }}</td></tr>{% endfor %}</table>{% else %}<span class="m">No reports yet.</span>{% endif %}</div>
{% if changes %}<div class="c"><h2>Recent changes</h2>{% for c in changes %}<div>{{ c.at }} · {{ c.text }}</div>{% endfor %}</div>{% endif %}
<div class="c"><h2>Send a note or request a meeting</h2><form method="post" action="/p/{{ token }}/comment"><textarea name="text" rows="3" maxlength="2000" required></textarea><p><button name="kind" value="comment">Send comment</button> <button class="o" name="kind" value="meeting_request">Request a meeting</button></p></form></div>""")
FORM = ENV.from_string("""<div class="c" style="max-width:820px;margin:16px auto;font-family:Arial,sans-serif"><h2 style="color:#2F5D8C">How was this report?</h2><form method="post" action="/r/{{ token }}/feedback">
{% for i in range(1,6) %}<label style="margin-right:14px"><input type="radio" name="rating" value="{{ i }}" required> {{ i }}</label>{% endfor %}<p><textarea name="comment" rows="3" maxlength="2000" placeholder="Anything we should know? (optional)" style="width:100%"></textarea></p><button>Send feedback</button></form></div>""")


class Context:
    def __init__(self, db_path: str, data_dir: Path, tokens: Tokens) -> None:
        self.db_path, self.data_dir, self.tokens = db_path, Path(data_dir), tokens
        self.hits: Dict[str, collections.deque] = collections.defaultdict(collections.deque)
        self.cache: Dict[str, str] = {}
        self.rate = RATE_PER_MIN
        self.base = ""


def make_handler(ctx: Context):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FreeLogPortal"
        sys_version = ""

        def log_message(self, *_a) -> None:  # noqa: D401 - silence the default stderr logging
            pass

        # ---- helpers
        def _send(self, code: int, body: bytes = b"", ctype: str = "text/html; charset=utf-8", extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(code)
            for k, v in {"Content-Type": ctype, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                         "X-Frame-Options": "DENY", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data: 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
                         **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _page(self, title: str, body: str, banner: str = "", code: int = 200) -> None:
            self._send(code, PAGE.render(title=title, body=body, banner=banner).encode())

        def _not_found(self) -> None:
            self._page("Not found", "<div class='c'><h1>Link not valid</h1><p class='m'>This link is invalid or has expired. Please ask for a new one.</p></div>", code=404)

        def _limited(self) -> bool:
            ip, now = self.client_address[0], time.time()
            q = ctx.hits[ip]
            while q and now - q[0] > 60:
                q.popleft()
            q.append(now)
            if len(q) > ctx.rate:
                self._send(429, b"Too many requests", "text/plain"); return True
            return False

        def _form(self) -> Optional[Dict[str, str]]:
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                self._send(413, b"Request too large", "text/plain"); return None
            raw = urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace"), keep_blank_values=True)
            return {k: v[0] for k, v in raw.items()}

        def _redirect(self, to: str) -> None:
            self._send(303, b"", extra={"Location": to})

        # ---- routes
        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            if self._limited():
                return
            path, _, query = self.path.partition("?")
            db = Database(ctx.db_path)
            try:
                if path == "/healthz":
                    self._send(200, b"ok", "text/plain"); return
                m = re.match(r"^/r/([^/]+?)(\.pdf)?$", path)
                if m:
                    self._report(db, m.group(1), bool(m.group(2)), "thanks" in query); return
                m = re.match(r"^/p/([^/]+)$", path)
                if m:
                    self._project(db, m.group(1), "ok" in query); return
                m = re.match(r"^/px/([^/]+?)\.gif$", path)
                if m:
                    sid = ctx.tokens.verify(m.group(1), "send")
                    if sid:
                        mailer.record_open(db, sid)
                    self._send(200, GIF, "image/gif"); return
                self._not_found()
            except Exception:  # noqa: BLE001 - never leak a traceback to a client
                log.exception("portal GET failed"); self._send(500, b"Something went wrong", "text/plain")
            finally:
                db.close()

        def do_POST(self) -> None:  # noqa: N802
            if self._limited():
                return
            db = Database(ctx.db_path)
            try:
                m = re.match(r"^/r/([^/]+)/feedback$", self.path)
                if m:
                    rid = ctx.tokens.verify(m.group(1), "report")
                    st = Store(db); r = st.get("client_reports", rid) if rid else None
                    if r is None or r["status"] not in VISIBLE:
                        self._not_found(); return
                    f = self._form()
                    if f is None:
                        return
                    try:
                        ops.add_feedback(db, rid, int(f.get("rating", "0")), f.get("comment", ""))
                    except (ValueError, ops.OpsError):
                        self._send(400, b"Please choose a rating from 1 to 5", "text/plain"); return
                    if r["status"] == "sent":
                        st.update("client_reports", rid, status="acknowledged")
                    self._redirect(f"/r/{m.group(1)}?thanks=1"); return
                m = re.match(r"^/p/([^/]+)/(decide|comment)$", self.path)
                if m:
                    pid = ctx.tokens.verify(m.group(1), "project")
                    st = Store(db)
                    if not pid or st.get("projects", pid) is None:
                        self._not_found(); return
                    f = self._form()
                    if f is None:
                        return
                    if m.group(2) == "decide":
                        d = st.get("deliverables", f.get("did", ""))
                        if d is None or d["project_id"] != pid or not d["visible"] or f.get("decision") not in ("approved", "changes_requested"):
                            self._send(400, b"Invalid request", "text/plain"); return
                        ops.decide_deliverable(db, d["id"], f["decision"], f.get("feedback", ""))
                    else:
                        text = f.get("text", "").strip()[:2000]
                        if not text or f.get("kind") not in ("comment", "meeting_request"):
                            self._send(400, b"Invalid request", "text/plain"); return
                        st.add("client_comments", project_id=pid, at=now_utc().isoformat(), author="client", text=text, kind=f["kind"])
                        proj = st.get("projects", pid)
                        if proj.get("client_id"):
                            ops.touch_contact(db, proj["client_id"])
                    self._redirect(f"/p/{m.group(1)}?ok=1"); return
                self._not_found()
            except Exception:  # noqa: BLE001
                log.exception("portal POST failed"); self._send(500, b"Something went wrong", "text/plain")
            finally:
                db.close()

        def _report(self, db: Database, token: str, as_pdf: bool, thanks: bool) -> None:
            rid = ctx.tokens.verify(token, "report")
            r = Store(db).get("client_reports", rid) if rid else None
            if r is None or r["status"] not in VISIBLE:
                self._not_found(); return
            if as_pdf:
                pdf = service.ensure_pdf(db, ctx.data_dir, rid, ctx.data_dir / "assets")
                self._send(200, pdf.read_bytes(), "application/pdf", {"Content-Disposition": f'inline; filename="{r["number"]}.pdf"'}); return
            html = ctx.cache.get(rid + r["status"])
            if html is None:
                html = render.render_all(r["payload"])["html"]
                ctx.cache[rid + r["status"]] = html
            banner = '<div style="background:#E8F7EF;padding:10px 16px;font-family:Arial">Thank you for your feedback!</div>' if thanks else ""
            self._send(200, html.replace("</body>", banner + FORM.render(token=token) + f'<p style="text-align:center;font-family:Arial"><a href="/r/{token}.pdf">Download PDF</a></p></body>').encode())

        def _project(self, db: Database, token: str, ok: bool) -> None:
            pid = ctx.tokens.verify(token, "project")
            st = Store(db); p = st.get("projects", pid) if pid else None
            if p is None:
                self._not_found(); return
            prog, h = ph.weighted_progress(db, pid), ph.health(db, pid)
            c = st.get("clients", p["client_id"]) if p.get("client_id") else None
            color, label = render.RAG[h["status"]]
            ms = [{**m, "due_label": us.fmt_date(__import__("datetime").datetime.fromisoformat(m["due"]).date()) if m.get("due") else "—"} for m in prog["milestones"]]
            reports = [{"number": r["number"], "title": r["payload"]["header"]["title"], "when": us.fmt_date(__import__("datetime").datetime.fromisoformat(r["generated_at"]).date()), "token": ctx.tokens.make("report", r["id"])}
                       for r in service.list_reports(db, pid) if r["status"] in VISIBLE][:30]
            changes = [{"at": us.fmt_date(__import__("datetime").datetime.fromisoformat(x["at"]).date()), "text": x["text"]} for x in ops.public_changes(db, pid)[:8]]
            body = PROJECT.render(p=p, company=(c or {}).get("company") or (c or {}).get("name", ""), prog=prog, color=color, label=label, reason="" if h["status"] == "on_track" else h["reasons"][0]["text"], milestones=ms,
                                  pending=ops.pending_approvals(db, pid), reports=reports, changes=changes, token=token)
            self._page(p["name"], body, "Thank you — we received your message." if ok else "")
    return Handler


class PortalServer:
    """Start / stop the portal and make links. ``port=0`` picks a free port (tests)."""

    def __init__(self, db_path: str, data_dir: Path, host: str = "127.0.0.1", port: int = 8765, allow_lan: bool = False) -> None:
        if host not in ("127.0.0.1", "localhost", "::1") and not allow_lan:
            raise ValueError("The portal only listens on this computer unless you explicitly allow the local network")
        db = Database(db_path)
        sec = db.get_setting("portal_secret")
        if not sec:
            sec = secrets.token_hex(32); db.set_setting("portal_secret", sec)
        db.close()
        self.ctx = Context(db_path, data_dir, Tokens(bytes.fromhex(sec)))
        self.host, self.port, self._srv, self._thread = host, port, None, None

    def start(self) -> int:
        self._srv = ThreadingHTTPServer((self.host, self.port), make_handler(self.ctx))
        self._srv.daemon_threads = True
        self.port = self._srv.server_address[1]
        self.ctx.base = f"http://{'127.0.0.1' if self.host in ('localhost', '::1') else self.host}:{self.port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True, name="freelog-portal"); self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._srv is not None:
            self._srv.shutdown(); self._srv.server_close(); self._srv = None

    @property
    def running(self) -> bool:
        return self._srv is not None

    def report_url(self, report_id: str, days: float = 60) -> str:
        return f"{self.ctx.base}/r/{self.ctx.tokens.make('report', report_id, days)}"

    def project_url(self, project_id: str, days: float = 90) -> str:
        return f"{self.ctx.base}/p/{self.ctx.tokens.make('project', project_id, days)}"

    def pixel_url(self, send_id: str) -> str:
        return f"{self.ctx.base}/px/{self.ctx.tokens.make('send', send_id, 365)}.gif"

    def rotate_secret(self) -> None:
        """Invalidate every link ever issued."""
        db = Database(self.ctx.db_path); sec = secrets.token_hex(32); db.set_setting("portal_secret", sec); db.close()
        self.ctx.tokens = Tokens(bytes.fromhex(sec)); self.ctx.cache.clear()
