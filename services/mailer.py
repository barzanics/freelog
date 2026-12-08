"""Sending a report by e-mail - only after you approved it. HTML body with inline styles (Gmail / Outlook safe) + plain-text fallback + the PDF attached; your own copy by BCC; one row per
recipient in ``report_sends`` (when, to whom, ok / error, how many times it was opened). Header injection and bad addresses are refused before anything is sent."""
from __future__ import annotations

import datetime as dt
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..core.crm import Store
from ..core.database import Database
from ..core.persian import now_utc
from ..core.secrets_store import SecretStore
from ..reports import render, service

EMAIL_RE = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")
SMTP_DEFAULTS = {"host": "", "port": 587, "user": "", "security": "starttls", "from_name": "", "from_email": "", "reply_to": "", "bcc_self": True}


class MailError(ValueError):
    """The e-mail cannot be sent (message is user-facing)."""


def smtp_config(db: Database) -> Dict[str, Any]:
    return {**SMTP_DEFAULTS, **db.get_setting("smtp", {})}


def set_smtp(db: Database, data_dir: Path, password: Optional[str] = None, **kw: Any) -> Dict[str, Any]:
    bad = set(kw) - set(SMTP_DEFAULTS)
    if bad:
        raise MailError(f"Unknown setting: {sorted(bad)}")
    cfg = smtp_config(db); cfg.update(kw)
    if cfg["security"] not in ("ssl", "starttls", "none"):
        raise MailError("Security must be ssl, starttls or none")
    if not 1 <= int(cfg["port"]) <= 65535:
        raise MailError("Invalid port")
    for k in ("from_name", "from_email", "reply_to", "host", "user"):
        clean_header(str(cfg[k]))
    if cfg["from_email"] and not EMAIL_RE.match(cfg["from_email"]):
        raise MailError("Invalid sender address")
    db.set_setting("smtp", cfg)
    if password is not None:
        SecretStore(db, data_dir).set("smtp_password", password)
    return cfg


def clean_header(s: str) -> str:
    if "\r" in s or "\n" in s or "\x00" in s:
        raise MailError("Line breaks are not allowed in e-mail headers")
    return s.strip()


def validate_recipients(raw: List[str]) -> List[str]:
    out: List[str] = []
    for r in raw:
        r = clean_header(r).lower()
        if not EMAIL_RE.match(r):
            raise MailError(f"Invalid e-mail address: {r}")
        if r not in out:
            out.append(r)
    if not out:
        raise MailError("Add at least one recipient")
    return out[:20]


def build_message(cfg: Dict[str, Any], to: str, subject: str, html: str, text: str, pdf: Optional[bytes] = None, pdf_name: str = "report.pdf") -> EmailMessage:
    m = EmailMessage()
    m["Subject"] = clean_header(subject)[:200]
    m["From"] = formataddr((clean_header(cfg["from_name"]), clean_header(cfg["from_email"])))
    m["To"] = to
    if cfg.get("reply_to"):
        m["Reply-To"] = clean_header(cfg["reply_to"])
    if cfg.get("bcc_self"):
        m["Bcc"] = cfg["from_email"]
    m["Message-ID"] = make_msgid(domain=cfg["from_email"].split("@")[-1])
    m.set_content(text)
    m.add_alternative(html, subtype="html")
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename=clean_header(pdf_name))
    return m


class _Smtp:
    """Context manager around smtplib with the configured security mode and timeouts."""

    def __init__(self, cfg: Dict[str, Any], password: Optional[str]) -> None:
        self.cfg, self.pw, self.conn = cfg, password, None

    def __enter__(self):
        c = self.cfg
        if c["security"] == "ssl":
            self.conn = smtplib.SMTP_SSL(c["host"], int(c["port"]), timeout=20, context=ssl.create_default_context())
        else:
            self.conn = smtplib.SMTP(c["host"], int(c["port"]), timeout=20)
            if c["security"] == "starttls":
                self.conn.starttls(context=ssl.create_default_context())
        if c["user"] and self.pw:
            self.conn.login(c["user"], self.pw)
        return self.conn

    def __exit__(self, *a) -> None:
        try:
            self.conn.quit()
        except Exception:  # noqa: BLE001
            pass


def send_report(db: Database, data_dir: Path, report_id: str, recipients: List[str], subject: Optional[str] = None, portal: Any = None, now: Optional[dt.datetime] = None,
                smtp_factory: Optional[Callable[[Dict[str, Any], Optional[str]], Any]] = None) -> Dict[str, Any]:
    """Send an *approved* report to each recipient (one message each, so every opened-pixel is individual). Returns {"sent", "failed": [(address, error)]}."""
    now = now or now_utc()
    r = service.get(db, report_id)
    if r["status"] not in ("approved", "sent", "acknowledged"):
        raise MailError("Approve the report first - nothing is sent without your approval")
    cfg = smtp_config(db)
    if not cfg["host"] or not cfg["from_email"]:
        raise MailError("Set up your e-mail (SMTP) first")
    to = validate_recipients(recipients)
    data = r["payload"]
    pdf_path = service.ensure_pdf(db, data_dir, report_id, data_dir / "assets")
    pdf = pdf_path.read_bytes()
    subj = clean_header(subject) if subject else re.sub(r"[\r\n\x00]+", " ", f"{data['header']['title']} — {data['project']['name']} · {data['header']['period_label']}")   # a typed subject is validated; a generated one is sanitised
    pw = SecretStore(db, data_dir).get("smtp_password")
    factory = smtp_factory or (lambda c, p: _Smtp(c, p))
    st = Store(db)
    sent, failed = 0, []
    for addr in to:
        row = st.add("report_sends", report_id=report_id, at=now.isoformat(), to_addr=addr, subject=subj[:200], ok=0, error="", opened_count=0)
        rendered = render.render_all(data, portal.report_url(report_id) if portal else None, portal.pixel_url(row["id"]) if portal else None, with_charts=False)
        try:
            msg = build_message(cfg, addr, subj, rendered["email"], rendered["md"], pdf, f"{data['header']['number']}.pdf")
            with factory(cfg, pw) as smtp:
                smtp.send_message(msg, to_addrs=[addr] + ([cfg["from_email"]] if cfg.get("bcc_self") else []))
            st.update("report_sends", row["id"], ok=1, message_id=msg["Message-ID"]); sent += 1
        except Exception as exc:  # noqa: BLE001 - one bad recipient must not stop the others
            st.update("report_sends", row["id"], ok=0, error=str(exc)[:300]); failed.append((addr, str(exc)[:200]))
    if sent:
        st.update("client_reports", report_id, status="sent", sent_at=now.isoformat(), recipients=to)
    return {"sent": sent, "failed": failed}


def history(db: Database, report_id: Optional[str] = None) -> List[Dict[str, Any]]:
    return Store(db).rows("report_sends", "report_id=?" if report_id else "", (report_id,) if report_id else (), "at DESC")


def record_open(db: Database, send_id: str, now: Optional[dt.datetime] = None) -> bool:
    st = Store(db)
    row = st.get("report_sends", send_id)
    if row is None:
        return False
    t = (now or now_utc()).isoformat()
    st.update("report_sends", send_id, opened_count=row["opened_count"] + 1, first_opened_at=row["first_opened_at"] or t, last_opened_at=t)
    return True


def send_test(db: Database, data_dir: Path, to: str, smtp_factory: Optional[Callable[[Dict[str, Any], Optional[str]], Any]] = None) -> bool:
    """A harmless test message so you can check the e-mail settings before a client ever sees anything."""
    cfg = smtp_config(db)
    if not cfg["host"] or not cfg["from_email"]:
        raise MailError("Set up your e-mail (SMTP) first")
    to = validate_recipients([to])[0]
    msg = build_message(cfg, to, "FreeLog e-mail test", "<p>Your FreeLog e-mail settings work. ✓</p>", "Your FreeLog e-mail settings work.")
    with (smtp_factory or (lambda c, p: _Smtp(c, p)))(cfg, SecretStore(db, data_dir).get("smtp_password")) as smtp:
        smtp.send_message(msg, to_addrs=[to])
    return True
