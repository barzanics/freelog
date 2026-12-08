"""E-mail, schedule and portal controls for the client-reports page. All rules are in services/mailer.py, services/scheduler.py and portal/server.py; the helpers here take plain values
(so they are tested without a display) and the dialogs only collect them."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QApplication, QComboBox, QInputDialog, QLineEdit, QSpinBox

from ..core.crm import Store
from ..core.persian import tr
from ..portal.server import PortalServer
from ..reports import service
from ..services import mailer, scheduler
from .dialogs import PopDialog
from .forms import Segmented
from .glass import GlassButton, LiquidCheck

log = logging.getLogger("worktracker.mail_ui")
smtp_factory = None                      # tests (or a custom transport) can replace the real SMTP connection


# ----------------------------------------------------------------------------- portal
def portal_running(win) -> bool:
    return getattr(win, "portal", None) is not None and win.portal.running


def toggle_portal(win, on: Optional[bool] = None) -> bool:
    """Start / stop the local client portal (127.0.0.1 only). Returns whether it is running."""
    want = (not portal_running(win)) if on is None else on
    if want and not portal_running(win):
        win.portal = PortalServer(str(win.db.path), win.data_dir, port=int(win.db.get_setting("portal_port", 8765)))
        try:
            win.portal.start()
        except OSError as exc:
            win.portal = None; win.toast(tr("پورتال راه نیفتاد: ", "Portal could not start: ") + str(exc)); return False
    elif not want and portal_running(win):
        win.portal.stop(); win.portal = None
    win.db.set_setting("portal_enabled", bool(want and portal_running(win)))
    return portal_running(win)


def portal_link(win, project_id: str) -> Optional[str]:
    if not portal_running(win):
        return None
    return win.portal.project_url(project_id)


# ----------------------------------------------------------------------------- sending
def send_report_ui(win, report_id: str, recipients: Optional[List[str]] = None, subject: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Send an approved report. With no ``recipients`` the client's address is suggested in a prompt."""
    r = service.get(win.db, report_id)
    if recipients is None:
        proj = Store(win.db).get("projects", r["project_id"]) or {}
        cl = Store(win.db).get("clients", proj["client_id"]) if proj.get("client_id") else {}
        text, ok = QInputDialog.getText(win, tr("ارسال گزارش", "Send report"), tr("گیرنده‌ها (با ویرگول جدا کن)", "Recipients (comma separated)"), text=(cl or {}).get("email", ""))
        if not ok:
            return None
        recipients = [x.strip() for x in text.replace(";", ",").split(",") if x.strip()]
    try:
        out = mailer.send_report(win.db, win.data_dir, report_id, recipients, subject, portal=win.portal if portal_running(win) else None, smtp_factory=smtp_factory)
    except (mailer.MailError, service.ReportStateError) as exc:
        win.toast(str(exc)); return None
    win.toast(tr(f"{out['sent']} ایمیل ارسال شد", f"{out['sent']} e-mail(s) sent") + (tr(f" · {len(out['failed'])} ناموفق", f" · {len(out['failed'])} failed") if out["failed"] else ""))
    win.refresh_all()
    return out


def save_smtp_values(win, v: Dict[str, Any]) -> Dict[str, Any]:
    return mailer.set_smtp(win.db, win.data_dir, v.get("password") or None, **{k: v[k] for k in ("host", "port", "user", "security", "from_name", "from_email", "reply_to", "bcc_self") if k in v})


class SmtpDialog(PopDialog):
    def __init__(self, win) -> None:
        super().__init__(win, tr("تنظیمات ایمیل (SMTP)", "E-mail settings (SMTP)"), "settings", 600)
        c = mailer.smtp_config(win.db)
        self.f = {k: QLineEdit() for k in ("host", "user", "from_name", "from_email", "reply_to")}
        for k, e in self.f.items():
            e.setText(str(c[k])); e.setPlaceholderText({"host": "smtp.gmail.com", "user": "you@gmail.com", "from_name": "Your name / company", "from_email": "you@yourdomain.com", "reply_to": tr("اختیاری", "optional")}[k])
        self.port = QSpinBox(); self.port.setRange(1, 65535); self.port.setValue(int(c["port"]))
        self.sec = Segmented([("STARTTLS", "starttls"), ("SSL", "ssl"), (tr("بدون رمزنگاری", "None"), "none")], wrap=False); self.sec.setValue(c["security"], emit=False)
        self.pw = QLineEdit(); self.pw.setEchoMode(QLineEdit.Password); self.pw.setPlaceholderText(tr("رمز برنامه (Gmail App Password) — رمزنگاری‌شده ذخیره می‌شود", "App password — stored encrypted"))
        self.bcc = LiquidCheck(tr("یک نسخه برای خودم (BCC)", "Send me a copy (BCC)"), self.theme, bool(c["bcc_self"]))
        for w in (*self.f.values(), self.port, self.sec, self.pw, self.bcc):
            self.body.addWidget(w)
        test = GlassButton(tr("ارسال آزمایشی", "Send test"), self.theme, icon="play"); test.clicked.connect(self._test)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save); self.buttons(test, cancel, ok)

    def values(self) -> Dict[str, Any]:
        return {**{k: e.text().strip() for k, e in self.f.items()}, "port": self.port.value(), "security": self.sec.value(), "password": self.pw.text(), "bcc_self": self.bcc.isChecked()}

    def _save(self) -> None:
        try:
            save_smtp_values(self.win, self.values())
        except mailer.MailError as exc:
            self.show_error(str(exc)); return
        self.accept()

    def _test(self) -> None:
        try:
            save_smtp_values(self.win, self.values()); mailer.send_test(self.db, self.win.data_dir, self.f["from_email"].text(), smtp_factory)
        except Exception as exc:  # noqa: BLE001 - show the real reason (wrong password, blocked port ...)
            self.show_error(str(exc)); return
        self.win.toast(tr("ایمیل آزمایشی ارسال شد", "Test e-mail sent"))


# ----------------------------------------------------------------------------- schedule
def save_schedule_values(win, project_id: str, v: Dict[str, Any]) -> Dict[str, Any]:
    rec = [x.strip() for x in str(v.get("recipients", "")).replace(";", ",").split(",") if x.strip()] if not isinstance(v.get("recipients"), list) else v["recipients"]
    if rec:
        mailer.validate_recipients(rec)
    return scheduler.set_schedule(win.db, project_id, enabled=bool(v["enabled"]), cadence=v["cadence"], weekday=int(v["weekday"]), time=v["time"], kind=v["kind"], recipients=rec, auto_send=bool(v["auto_send"]))


class ScheduleDialog(PopDialog):
    def __init__(self, win, project_id: str) -> None:
        super().__init__(win, tr("زمان‌بندی گزارش", "Report schedule"), "calendar", 560)
        self.pid = project_id; c = scheduler.get(win.db, project_id)
        self.enabled = LiquidCheck(tr("گزارش را خودکار به‌صورت پیش‌نویس بساز", "Create the report as a draft automatically"), self.theme, c["enabled"])
        self.cad = Segmented([(tr("روزانه", "Daily"), "daily"), (tr("هفتگی", "Weekly"), "weekly"), (tr("دو هفته‌ای", "Bi-weekly"), "biweekly"), (tr("ماهانه", "Monthly"), "monthly")], wrap=True); self.cad.setValue(c["cadence"], emit=False)
        self.kind = Segmented([(tr("هفتگی", "Weekly"), "weekly"), (tr("روزانه", "Daily"), "daily"), (tr("وضعیت", "Snapshot"), "snapshot"), (tr("فاکتور", "Invoice"), "invoice")], wrap=True); self.kind.setValue(c["kind"], emit=False)
        self.day = QComboBox(); [self.day.addItem(n, i) for i, n in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))]; self.day.setCurrentIndex(int(c["weekday"]))
        self.time = QLineEdit(c["time"]); self.rec = QLineEdit(", ".join(c["recipients"])); self.rec.setPlaceholderText(tr("گیرنده‌ها (برای ارسال خودکار)", "Recipients (for auto-send)"))
        self.auto = LiquidCheck(tr("⚠ ارسال خودکار بدون بازبینی من (فقط اگر مطمئنی)", "⚠ Send automatically without my review (only if you are sure)"), self.theme, c["auto_send"])
        for w in (self.enabled, self.cad, self.kind, self.day, self.time, self.rec, self.auto):
            self.body.addWidget(w)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject); ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save); self.buttons(cancel, ok)

    def _save(self) -> None:
        try:
            save_schedule_values(self.win, self.pid, {"enabled": self.enabled.isChecked(), "cadence": self.cad.value(), "weekday": self.day.currentData(), "time": self.time.text().strip(), "kind": self.kind.value(),
                                                      "recipients": self.rec.text(), "auto_send": self.auto.isChecked()})
        except (scheduler.ScheduleError, mailer.MailError) as exc:
            self.show_error(str(exc)); return
        self.accept()


def copy_portal_link(win, project_id: str) -> Optional[str]:
    url = portal_link(win, project_id)
    if url is None:
        win.toast(tr("اول پورتال را روشن کن", "Turn the portal on first")); return None
    QApplication.clipboard().setText(url); win.toast(tr("لینک پورتال کپی شد", "Portal link copied"))
    return url
