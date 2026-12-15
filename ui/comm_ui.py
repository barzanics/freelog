"""Message draft window: a ready-to-send client message built from your real records (Client Communication Assistant), editable, with an honest log: copying is not sending."""
from __future__ import annotations

from typing import Any, Dict, Optional

from PyQt5.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit

from ..core.persian import is_gregorian, now_utc, tr
from ..services import communication as cm
from .dialogs import PopDialog
from .glass import GlassButton

TONE_LABEL = {"professional": ("رسمی", "Professional"), "friendly": ("دوستانه", "Friendly"), "concise": ("کوتاه", "Concise"), "detailed": ("مفصل", "Detailed"), "diplomatic": ("دیپلماتیک", "Diplomatic"),
              "technical": ("فنی", "Technical"), "executive": ("مدیریتی", "Executive")}
KIND_LABEL = {"daily": ("به‌روزرسانی روزانه", "Daily update"), "weekly": ("به‌روزرسانی هفتگی", "Weekly update"), "progress": ("پیشرفت", "Progress"), "delivery": ("تحویل", "Delivery"), "approval_request": ("درخواست تأیید", "Approval request"),
              "clarification": ("درخواست شفاف‌سازی", "Clarification"), "blocker": ("نیاز به ورودی", "Input needed"), "deadline_change": ("تغییر ددلاین", "Deadline change"), "scope_change": ("تغییر دامنه", "Scope change"),
              "budget_warning": ("هشدار بودجه", "Budget warning"), "meeting_followup": ("پیگیری جلسه", "Meeting follow-up"), "thank_you": ("تشکر", "Thank you"), "completion": ("پایان پروژه", "Completion"), "maintenance": ("نگهداری", "Maintenance")}


def draft_for(db, project_id: str, kind: str, tone: str, lang: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return cm.compose(db, project_id, kind, tone, lang, None, extra)


def log_message(db, project_id: str, draft: Dict[str, Any], edited_body: str, how: str) -> Dict[str, Any]:
    """Record it honestly: how='copied' (not sent!) or 'manually_sent' (you confirm you sent it yourself)."""
    d = {**draft, "body": edited_body}
    row = cm.save_draft(db, project_id, d, followup_days=3 if how == "manually_sent" else None, now=now_utc())
    cm.approve(db, row["id"], edited_body)
    return cm.mark_copied(db, row["id"]) if how == "copied" else cm.mark_manually_sent(db, row["id"], "manual", "", 3)


class MessageDraftDialog(PopDialog):
    def __init__(self, win, project_id: str, kind: str = "weekly") -> None:
        super().__init__(win, tr("پیش‌نویس پیام به کلاینت", "Client message draft"), "bell", 760)
        self.pid, self.kind = project_id, kind
        self.kind_box = QComboBox(); self.tone_box = QComboBox(); self.lang_box = QComboBox()
        for k in cm.KINDS:
            self.kind_box.addItem(KIND_LABEL[k][0 if not is_gregorian() else 1], k)
        for k in cm.TONES:
            self.tone_box.addItem(TONE_LABEL[k][0 if not is_gregorian() else 1], k)
        self.lang_box.addItem("فارسی", "fa"); self.lang_box.addItem("English", "en")
        _i = self.kind_box.findData(kind); self.kind_box.setCurrentIndex(_i if isinstance(_i, int) and _i > 0 else 0); self.lang_box.setCurrentIndex(0 if not is_gregorian() else 1)
        for w in (self.kind_box, self.tone_box, self.lang_box):
            w.currentIndexChanged.connect(lambda _i: self.regenerate()); self.body.addWidget(w)
        self.subject = QLineEdit(); self.text = QPlainTextEdit(); self.text.setMinimumHeight(260)
        self.warn = QLabel(""); self.warn.setWordWrap(True); self.warn.setStyleSheet("color:#FFB020;font-size:12px;")
        for w in (self.subject, self.text, self.warn):
            self.body.addWidget(w)
        self.draft: Dict[str, Any] = {}
        cp = GlassButton(tr("کپی (هنوز ارسال نشده)", "Copy (not sent yet)"), self.theme, icon="copy"); cp.clicked.connect(lambda: self.finish("copied"))
        sent = GlassButton(tr("خودم فرستادم ✓", "I sent it ✓"), self.theme, primary=True, icon="check"); sent.clicked.connect(lambda: self.finish("manually_sent"))
        close = GlassButton(tr("بستن", "Close"), self.theme); close.clicked.connect(self.reject); self.buttons(close, cp, sent)
        self.regenerate()

    def regenerate(self) -> None:
        extra = {"question": "", "new_deadline": "", "reason": ""}
        try:
            self.draft = draft_for(self.db, self.pid, self.kind_box.currentData() if isinstance(self.kind_box.currentData(), str) else self.kind, self.tone_box.currentData() if isinstance(self.tone_box.currentData(), str) else "professional", self.lang_box.currentData() if isinstance(self.lang_box.currentData(), str) else ("en" if is_gregorian() else "fa"), extra)
        except cm.CommError as exc:
            self.show_error(str(exc)); return
        self.subject.setText(self.draft["subject"]); self.text.setPlainText(self.draft["body"])
        self.warn.setText("⚠ " + " · ".join(self.draft["missing"]) if self.draft["missing"] else tr(f"✓ همه‌ی جمله‌ها از رکوردهای شما ساخته شده ({len(self.draft['sources'])} منبع)", f"✓ every sentence comes from your records ({len(self.draft['sources'])} sources)"))

    def finish(self, how: str) -> None:
        body = self.text.toPlainText()
        try:
            log_message(self.db, self.pid, {**self.draft, "subject": self.subject.text()}, body, how)
        except cm.CommError as exc:
            self.show_error(str(exc)); return
        if how == "copied":
            QApplication.clipboard().setText(self.subject.text() + "\n\n" + body); self.win.toast(tr("کپی شد؛ در سابقه «کپی‌شده» ثبت شد (نه ارسال‌شده)", "Copied; logged as copied (not sent)"))
        else:
            self.win.toast(tr("به‌عنوان «ارسال دستی» ثبت شد؛ پیگیری ۳ روز بعد", "Logged as sent manually; follow-up in 3 days"))
        self.accept()
