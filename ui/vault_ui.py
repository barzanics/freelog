"""The Passwords page: every record is a card with its own one-click buttons (copy password, copy user name, live two-factor code, open the site, favourite, reveal, edit / history / delete), filters
for weak / reused / old passwords, a security summary, and the safety nets: inline unlock, idle auto-lock you can set, clipboard wiped after 20 s with a visible countdown. All cryptography and rules are
in services/vault.py; the helpers here take plain values so they are tested without a display."""
from __future__ import annotations

import datetime as dt
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ..core.persian import is_gregorian, now_utc, to_fa_digits, tr
from ..services import vault as vl
from .dialogs import PopDialog, confirm
from .focus_widgets import AMBER, BLUE, GREEN, RED, StackBar
from .glass import GlassButton, LiquidCheck

log = logging.getLogger("worktracker.vault_ui")
CLIPBOARD_SECONDS = 20
REVEAL_SECONDS = 8
IDLE_CHOICES = (1, 5, 15, 30, 60)
SCORE_COLOR = {0: RED, 1: RED, 2: AMBER, 3: GREEN, 4: GREEN}
AVATAR = ("#3C8DFF", "#9F6BFF", "#01CF9A", "#FFA24B", "#FF6B8B", "#2AC4E0", "#7A8CFF", "#C4A04B")


# ---- clipboard (replaceable in tests) --------------------------------------------------------
def set_clipboard(text: str) -> None:
    QApplication.clipboard().setText(text)


def clear_clipboard_if(text: str) -> None:
    cb = QApplication.clipboard()
    if cb.text() == text:
        cb.clear()


def vault(win) -> vl.Vault:
    if win.__dict__.get("vault") is None:
        win.vault = vl.Vault(win.db, idle_timeout=int(win.db.get_setting("vault_idle_minutes", 5)) * 60)
    return win.vault


# ---- plain-value operations (tested) -------------------------------------------------------
def create_vault_ui(win, master: str, confirm_master: str) -> None:
    if master != confirm_master:
        raise vl.VaultError(tr("دو رمز یکسان نیستند", "The two passwords do not match"))
    vault(win).setup(master)


def unlock_ui(win, master: str) -> bool:
    return vault(win).unlock(master)


def save_entry_values(win, v: Dict[str, Any], eid: Optional[str] = None) -> str:
    vt = vault(win)
    tags = [t.strip() for t in str(v.get("tags", "")).replace("،", ",").split(",") if t.strip()]
    if eid:
        vt.update(eid, site=v["site"], url=v.get("url", ""), username=v.get("username", ""), password=v["password"], notes=v.get("notes", ""), tags=tags, favorite=bool(v.get("favorite", False)), totp=v.get("totp", ""))
        return eid
    return vt.add(v["site"], v.get("username", ""), v["password"], v.get("url", ""), v.get("notes", ""), tags, bool(v.get("favorite", False)), v.get("totp", ""))


def copy_secret(win, eid: str, field: str = "password", seconds: int = CLIPBOARD_SECONDS) -> str:
    """Copy 'password' / 'username' / 'totp' (the current 6-digit code) to the clipboard. Secrets are removed from it again after ``seconds`` (only if it still holds that value)."""
    e = vault(win).get(eid)
    value = vl.totp_code(e["totp"])["code"] if field == "totp" else e[field]
    if not value:
        raise vl.VaultError(tr("این فیلد خالی است", "This field is empty"))
    set_clipboard(value)
    vault(win).touch_used(eid)
    if field in ("password", "totp"):
        win.__dict__["_clip"] = {"until": time.time() + seconds, "value": value}
        QTimer.singleShot(seconds * 1000, lambda v=value: clear_clipboard_if(v))
    return value


def open_site(win, eid: str) -> bool:
    from .event_alert import open_link
    e = vault(win).get(eid)
    if not e["url"]:
        return False
    vault(win).touch_used(eid)
    return open_link(win, e["url"])


def age_text(iso: str, now: Optional[dt.datetime] = None) -> str:
    try:
        s = int(((now or now_utc()) - dt.datetime.fromisoformat(iso)).total_seconds())
    except (TypeError, ValueError):
        return ""
    d = s // 86400
    return to_fa_digits(tr("امروز تغییر کرده" if d < 1 else f"{d} روز پیش تغییر کرده" if d < 60 else f"{d // 30} ماه پیش تغییر کرده" if d < 700 else f"{d // 365} سال پیش تغییر کرده",
                           "changed today" if d < 1 else f"changed {d}d ago" if d < 60 else f"changed {d // 30} mo ago" if d < 700 else f"changed {d // 365} y ago"))


def filter_entries(entries: List[Dict[str, Any]], audit: Dict[str, Any], query: str = "", flt: str = "all", tag: Optional[str] = None, sort: str = "name") -> List[Dict[str, Any]]:
    """Pure: the records to show. flt: all | fav | weak | reused | old | totp. sort: name | recent (last used) | changed (password age) | weakest."""
    reused = {i for g in audit["reused"] for i in g}
    pick = {"all": lambda e: True, "fav": lambda e: e["favorite"], "weak": lambda e: e["id"] in audit["weak"], "reused": lambda e: e["id"] in reused, "old": lambda e: e["id"] in audit["old"], "totp": lambda e: bool(e["totp"])}[flt]
    q = (query or "").strip().lower()
    out = [e for e in entries if pick(e) and (not tag or tag in e["tags"]) and (not q or q in e["site"].lower() or q in e["username"].lower() or q in e["url"].lower() or any(q in t.lower() for t in e["tags"]))]
    key = {"name": lambda e: e["site"].lower(), "recent": lambda e: (e["used_at"] or "") , "changed": lambda e: e["pw_changed_at"] or "", "weakest": lambda e: vl.strength(e["password"])["bits"]}[sort]
    return sorted(out, key=key, reverse=sort in ("recent", "changed")) if sort != "name" else sorted(out, key=lambda e: (not e["favorite"], key(e)))


# ---- dialogs ---------------------------------------------------------------------------------
class MasterDialog(PopDialog):
    def __init__(self, win, mode: str) -> None:           # "create" | "unlock" | "change"
        title = {"create": tr("ساخت گاوصندوق رمز", "Create your vault"), "unlock": tr("باز کردن گاوصندوق", "Unlock the vault"), "change": tr("تغییر رمز اصلی", "Change master password")}[mode]
        super().__init__(win, title, "settings", 520)
        self.mode, self.ok_ = mode, False
        self.old = QLineEdit(); self.old.setEchoMode(QLineEdit.Password); self.old.setPlaceholderText(tr("رمز اصلی فعلی", "Current master password"))
        self.p1 = QLineEdit(); self.p1.setEchoMode(QLineEdit.Password); self.p1.setPlaceholderText(tr("رمز اصلی", "Master password") if mode != "change" else tr("رمز اصلی تازه", "New master password"))
        self.p2 = QLineEdit(); self.p2.setEchoMode(QLineEdit.Password); self.p2.setPlaceholderText(tr("تکرار رمز اصلی", "Repeat master password"))
        self.meter = QLabel(""); self.meter.setWordWrap(True); self.p1.textChanged.connect(self._meter)
        warn = self.win.label(tr("رمز اصلی فقط در حافظه می‌ماند و هیچ‌جا ذخیره نمی‌شود. اگر فراموشش کنی هیچ راهی برای بازیابی نیست — آن را در جای امن بنویس.", "The master password is never stored. If you forget it there is no recovery — write it down somewhere safe."), 9, muted=True); warn.setWordWrap(True); self.body.addWidget(warn)
        if mode == "change":
            self.body.addWidget(self.old)
        self.body.addWidget(self.p1)
        if mode != "unlock":
            self.body.addWidget(self.p2); self.body.addWidget(self.meter)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        ok = GlassButton(tr("تأیید", "OK"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._ok); self.buttons(cancel, ok)

    def _meter(self) -> None:
        s = vl.strength(self.p1.text())
        self.meter.setText(f"{s['label']} · {s['bits']:.0f} bits" + ("  —  " + "; ".join(s["feedback"]) if s["feedback"] else ""))

    def _ok(self) -> None:
        try:
            if self.mode == "create":
                create_vault_ui(self.win, self.p1.text(), self.p2.text())
            elif self.mode == "unlock":
                if not unlock_ui(self.win, self.p1.text()):
                    self.show_error(tr("رمز اشتباه است", "Wrong password")); return
            else:
                if self.p1.text() != self.p2.text():
                    raise vl.VaultError(tr("دو رمز یکسان نیستند", "The two passwords do not match"))
                vault(self.win).change_master(self.old.text(), self.p1.text())
        except vl.VaultError as exc:
            self.show_error(str(exc)); return
        self.ok_ = True; self.accept()


class EntryDialog(PopDialog):
    def __init__(self, win, entry: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(win, tr("رمز سایت", "Site password"), "settings", 600)
        self.entry = entry
        e = entry or {}
        self.f = {k: QLineEdit() for k in ("site", "url", "username", "password", "tags", "totp")}
        ph = {"site": tr("نام سایت یا سرویس (مثلاً GitHub)", "Site or service (e.g. GitHub)"), "url": "https://…", "username": tr("نام کاربری / ایمیل", "User name / e-mail"), "password": tr("رمز", "Password"),
              "tags": tr("برچسب‌ها (با ویرگول)", "Tags (comma separated)"), "totp": tr("کلید دومرحله‌ای (اختیاری، base32 یا لینک otpauth)", "Two-factor secret (optional, base32 or otpauth link)")}
        for k, w in self.f.items():
            w.setText(", ".join(e.get(k, [])) if k == "tags" else str(e.get(k, ""))); w.setPlaceholderText(ph[k]); self.body.addWidget(w)
        self.f["password"].textChanged.connect(self._meter)
        self.bar = StackBar([(0, GREEN)], 10); self.body.addWidget(self.bar); self.meter = QLabel(""); self.meter.setWordWrap(True); self.body.addWidget(self.meter)
        self.show = LiquidCheck(tr("نمایش رمز", "Show password"), self.theme, False); self.show.toggled.connect(lambda on: self.f["password"].setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        self.f["password"].setEchoMode(QLineEdit.Password); self.body.addWidget(self.show)
        self.fav = LiquidCheck(tr("★ علاقه‌مندی (بالای فهرست)", "★ Favourite (pinned to the top)"), self.theme, bool(e.get("favorite")))
        self.body.addWidget(self.fav)
        self.length = QSpinBox(); self.length.setRange(8, 64); self.length.setValue(20); self.sym = LiquidCheck(tr("نمادها", "Symbols"), self.theme, True)
        gen = GlassButton(tr("ساخت رمز قوی", "Generate strong password"), self.theme, icon="refresh"); gen.clicked.connect(self._gen)
        row = QHBoxLayout(); row.addWidget(self.length); row.addWidget(self.sym); row.addWidget(gen); self.body.addLayout(row)
        self.warn = QLabel(""); self.warn.setWordWrap(True); self.warn.setStyleSheet("color:#FFB020;"); self.body.addWidget(self.warn)
        self.notes = QPlainTextEdit(); self.notes.setPlainText(e.get("notes", "")); self.notes.setMaximumHeight(80); self.notes.setPlaceholderText(tr("یادداشت (مثلاً کدهای بازیابی)", "Notes (e.g. recovery codes)")); self.body.addWidget(self.notes)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save); self.buttons(cancel, ok)
        self.saved: Optional[str] = None
        self._meter()

    def _gen(self) -> None:
        self.f["password"].setText(vl.generate_password(self.length.value(), symbols=self.sym.isChecked())); self.show.setChecked(True)

    def _meter(self) -> None:
        s = vl.strength(self.f["password"].text()); self.bar.set([(s["score"] + 1, SCORE_COLOR[s["score"]]), (4 - s["score"], "#00000000")])
        self.meter.setText(f"{s['label']} · {s['bits']:.0f} bits" + ("  —  " + "; ".join(s["feedback"]) if s["feedback"] else ""))
        try:
            pw = self.f["password"].text()
            same = [x for x in vault(self.win).entries() if x["password"] == pw and pw and x["id"] != (self.entry or {}).get("id")]
            self.warn.setText(("⚠ " + tr("همین رمز در این موارد هم هست: ", "This password is also used by: ") + "، ".join(x["site"] for x in same[:3])) if same else "")
        except vl.VaultError:
            self.warn.setText("")

    def _save(self) -> None:
        try:
            self.saved = save_entry_values(self.win, {**{k: w.text() for k, w in self.f.items()}, "notes": self.notes.toPlainText(), "favorite": self.fav.isChecked()}, self.entry["id"] if self.entry else None)
        except vl.VaultError as exc:
            self.show_error(str(exc)); return
        self.accept()


class HistoryDialog(PopDialog):
    """The last five passwords of a record - for the day a change locks you out."""

    def __init__(self, win, entry: Dict[str, Any]) -> None:
        super().__init__(win, tr("تاریخچه‌ی رمز", "Password history") + " — " + entry["site"], "clock", 560)
        if not entry["history"]:
            self.body.addWidget(win.label(tr("هنوز رمزی عوض نشده.", "No password has been changed yet."), 11, muted=True))
        for h in entry["history"]:
            row = QHBoxLayout(); row.addWidget(QLabel(age_text(h["changed_at"]).replace(tr("تغییر کرده", "changed"), "").strip() or "—")); pw = QLineEdit(h["password"]); pw.setReadOnly(True); pw.setEchoMode(QLineEdit.Password); row.addWidget(pw, 1)
            b = GlassButton(tr("کپی", "Copy"), self.theme, icon="copy"); b.clicked.connect(lambda _c=False, v=h["password"]: (set_clipboard(v), win.toast(tr("کپی شد", "Copied")))); row.addWidget(b); self.body.addLayout(row)
        close = GlassButton(tr("بستن", "Close"), self.theme, primary=True); close.clicked.connect(self.accept); self.buttons(close)


# ---- one record ------------------------------------------------------------------------------
def _btn(text: str, tip: str, primary: bool = False, w: int = 0) -> QPushButton:
    b = QPushButton(text); b.setToolTip(tip); b.setCursor(Qt.PointingHandCursor); b.setFixedHeight(34)
    if w:
        b.setMinimumWidth(w)
    b.setStyleSheet("QPushButton{background:%s;color:#FFFFFF;border:1px solid rgba(255,255,255,0.16);border-radius:12px;padding:0 12px;font-weight:700;font-size:12.5px;}QPushButton:hover{background:rgba(60,141,255,0.45);}" %
                    ("qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #4DA3FF,stop:1 #1E6BFF)" if primary else "rgba(255,255,255,0.08)"))
    return b


class VaultRow(QFrame):
    def __init__(self, win, e: Dict[str, Any], flags: Dict[str, bool], on_change: Callable[[], None]) -> None:
        super().__init__()
        self.win, self.e, self.on_change = win, e, on_change
        s = vl.strength(e["password"]); col = SCORE_COLOR[s["score"]]
        self.setObjectName("vrow"); self.setStyleSheet("#vrow{background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.11);border-radius:16px;}#vrow:hover{background:rgba(255,255,255,0.10);}QLabel{background:transparent;}")
        lay = QHBoxLayout(self); lay.setContentsMargins(12, 10, 12, 10); lay.setSpacing(10)
        av = QLabel((e["site"][:1] or "?").upper()); av.setFixedSize(42, 42); av.setAlignment(Qt.AlignCenter)
        av.setStyleSheet(f"background:{AVATAR[sum(map(ord, e['site'])) % len(AVATAR)]};color:#FFFFFF;border-radius:21px;font-size:18px;font-weight:900;"); lay.addWidget(av)
        mid = QVBoxLayout(); mid.setSpacing(1)
        head = QHBoxLayout(); t = QLabel(("★ " if e["favorite"] else "") + e["site"]); t.setStyleSheet("font-size:15px;font-weight:800;"); t.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); head.addWidget(t)
        for txt, c, on in ((tr("ضعیف", "weak"), RED, flags["weak"]), (tr("تکراری", "reused"), AMBER, flags["reused"]), (tr("قدیمی", "old"), "#8DA3DB", flags["old"])):
            if on:
                tg = QLabel(txt); tg.setStyleSheet(f"color:{c};border:1px solid {c};border-radius:9px;padding:0 7px;font-size:10.5px;font-weight:700;"); head.addWidget(tg)
        head.addStretch(1); mid.addLayout(head)
        sub = " · ".join(x for x in (e["username"], age_text(e["pw_changed_at"] or e["updated_at"]), (tr("استفاده: ", "used: ") + age_text(e["used_at"]).replace(tr("تغییر کرده", "changed"), "").strip()) if e["used_at"] else "") if x)
        u = QLabel(sub); u.setStyleSheet("color:#8DA3DB;font-size:11.5px;"); u.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); mid.addWidget(u)
        self.pw_label = QLabel("••••••••••"); self.pw_label.setStyleSheet(f"color:{col};font-size:12px;font-weight:700;letter-spacing:1px;"); self.pw_label.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); mid.addWidget(self.pw_label)
        lay.addLayout(mid, 1)
        # one-click buttons right on the record
        cp = _btn("📋 " + tr("کپی رمز", "Copy password"), tr("رمز را کپی کن (بعد از ۲۰ ثانیه پاک می‌شود)", "Copy the password (cleared after 20 s)"), True, 130); cp.clicked.connect(lambda: self.copy("password")); lay.addWidget(cp)
        cu = _btn("👤", tr("کپی نام کاربری", "Copy user name"), w=40); cu.setEnabled(bool(e["username"])); cu.clicked.connect(lambda: self.copy("username")); lay.addWidget(cu)
        self.totp_btn: Optional[QPushButton] = None
        if e["totp"]:
            self.totp_btn = _btn("🔢 ——— ———", tr("کپی کد دومرحله‌ای (هر ۳۰ ثانیه عوض می‌شود)", "Copy the two-factor code (changes every 30 s)"), w=118); self.totp_btn.clicked.connect(lambda: self.copy("totp")); lay.addWidget(self.totp_btn); self.tick()
        ow = _btn("🌐", tr("باز کردن سایت", "Open the site"), w=40); ow.setEnabled(bool(e["url"])); ow.clicked.connect(lambda: (open_site(win, e["id"]), on_change())); lay.addWidget(ow)
        fv = _btn("★" if e["favorite"] else "☆", tr("علاقه‌مندی", "Favourite"), w=40); fv.clicked.connect(lambda: (vault(win).update(e["id"], favorite=not e["favorite"]), on_change())); lay.addWidget(fv)
        ey = _btn("👁", tr("نمایش رمز (۸ ثانیه)", "Reveal (8 s)"), w=40); ey.clicked.connect(self.reveal); lay.addWidget(ey)
        mn = _btn("⋯", tr("ویرایش / تاریخچه / حذف", "Edit / history / delete"), w=40); menu = QMenu(self)
        menu.addAction(tr("ویرایش…", "Edit…"), lambda: (EntryDialog(win, vault(win).get(e["id"])).exec_(), on_change())); menu.addAction(tr("تاریخچه‌ی رمز…", "Password history…"), lambda: HistoryDialog(win, vault(win).get(e["id"])).exec_())
        menu.addAction(tr("حذف", "Delete"), lambda: (vault(win).delete(e["id"]), on_change()) if confirm(win, tr("این رمز حذف شود؟", "Delete this entry?")) else None); mn.setMenu(menu); lay.addWidget(mn)

    def copy(self, field: str) -> None:
        try:
            copy_secret(self.win, self.e["id"], field)
        except vl.VaultError as exc:
            self.win.toast(str(exc)); return
        self.win.toast({"password": tr("رمز کپی شد — ۲۰ ثانیه بعد از کلیپ‌بورد پاک می‌شود", "Password copied — cleared from the clipboard in 20 s"), "username": tr("نام کاربری کپی شد", "User name copied"), "totp": tr("کد دومرحله‌ای کپی شد", "Two-factor code copied")}[field])

    def reveal(self) -> None:
        self.pw_label.setText(self.e["password"]); QTimer.singleShot(REVEAL_SECONDS * 1000, lambda: self.pw_label.setText("••••••••••"))
        vault(self.win).touch_used(self.e["id"])

    def tick(self) -> None:
        if self.totp_btn is not None:
            c = vl.totp_code(self.e["totp"]); self.totp_btn.setText(f"🔢 {c['code'][:3]} {c['code'][3:]}  {c['remaining']:02d}"); self.totp_btn.setStyleSheet(self.totp_btn.styleSheet().replace("rgba(255,255,255,0.08)", "rgba(255,160,70,0.35)" if c["remaining"] <= 5 else "rgba(255,255,255,0.08)"))


# ---- the page --------------------------------------------------------------------------------
def build_vault(win) -> None:
    win.vault = vl.Vault(win.db, idle_timeout=int(win.db.get_setting("vault_idle_minutes", 5)) * 60)
    win.vault_filter = {"flt": "all", "tag": None, "sort": "name"}
    page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(10)
    top = QHBoxLayout(); win.vault_state = win.label("", 12, True); win.vault_state.setWordWrap(True); top.addWidget(win.vault_state, 1)
    win.vault_lock_btn = GlassButton(tr("قفل", "Lock"), win.theme, icon="play"); win.vault_lock_btn.clicked.connect(lambda: _lock_toggle(win)); top.addWidget(win.vault_lock_btn)
    win.vault_add_btn = GlassButton(tr("رمز تازه", "Add password"), win.theme, primary=True, icon="plus"); win.vault_add_btn.clicked.connect(lambda: _add(win)); top.addWidget(win.vault_add_btn); lay.addLayout(top)
    # gate: create / unlock inline
    win.vault_gate = QFrame(); win.vault_gate.setObjectName("vgate"); win.vault_gate.setStyleSheet("#vgate{background:rgba(255,255,255,0.07);border:1px solid rgba(255,255,255,0.14);border-radius:20px;}QLabel{background:transparent;}")
    g = QVBoxLayout(win.vault_gate); g.setContentsMargins(24, 22, 24, 22); g.setSpacing(10)
    win.vault_gate_title = win.label("", 15, True); g.addWidget(win.vault_gate_title); win.vault_gate_text = win.label("", 11, muted=True); win.vault_gate_text.setWordWrap(True); g.addWidget(win.vault_gate_text)
    win.vault_pw = QLineEdit(); win.vault_pw.setEchoMode(QLineEdit.Password); win.vault_pw.returnPressed.connect(lambda: _gate_submit(win)); g.addWidget(win.vault_pw)
    win.vault_pw2 = QLineEdit(); win.vault_pw2.setEchoMode(QLineEdit.Password); win.vault_pw2.setPlaceholderText(tr("تکرار رمز اصلی", "Repeat the master password")); win.vault_pw2.returnPressed.connect(lambda: _gate_submit(win)); g.addWidget(win.vault_pw2)
    win.vault_gate_btn = GlassButton("", win.theme, primary=True, icon="check"); win.vault_gate_btn.clicked.connect(lambda: _gate_submit(win)); g.addWidget(win.vault_gate_btn); lay.addWidget(win.vault_gate)
    # main
    win.vault_main = QWidget(); m = QVBoxLayout(win.vault_main); m.setContentsMargins(0, 0, 0, 0); m.setSpacing(8)
    bar = QHBoxLayout(); win.vault_search = QLineEdit(); win.vault_search.setPlaceholderText(tr("جستجوی سایت، نام کاربری، برچسب…", "Search site, user name, tag…")); win.vault_search.textChanged.connect(lambda _t: refresh_vault(win)); bar.addWidget(win.vault_search, 1)
    win.vault_tag = QComboBox(); win.vault_tag.setMinimumWidth(120); win.vault_tag.currentIndexChanged.connect(lambda _i: _set(win, "tag", win.vault_tag.currentData() if isinstance(win.vault_tag.currentData(), str) else None)); bar.addWidget(win.vault_tag)
    win.vault_sort = QComboBox()
    for lab, key in ((tr("مرتب: نام", "Sort: name"), "name"), (tr("آخرین استفاده", "Last used"), "recent"), (tr("جدیدترین تغییر رمز", "Newest password"), "changed"), (tr("ضعیف‌ترین اول", "Weakest first"), "weakest")):
        win.vault_sort.addItem(lab, key)
    win.vault_sort.currentIndexChanged.connect(lambda _i: _set(win, "sort", win.vault_sort.currentData() if isinstance(win.vault_sort.currentData(), str) else "name")); bar.addWidget(win.vault_sort); m.addLayout(bar)
    win.vault_chips = QHBoxLayout(); win.vault_chips.setSpacing(6); m.addLayout(win.vault_chips)
    win.vault_summary = win.label("", 10.5, muted=True); win.vault_summary.setWordWrap(True); m.addWidget(win.vault_summary)
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); win.vault_body = QWidget(); win.vault_rows = QVBoxLayout(win.vault_body); win.vault_rows.setSpacing(8); win.vault_rows.setContentsMargins(0, 0, 6, 0)
    sa.setWidget(win.vault_body); m.addWidget(sa, 1)
    foot = QHBoxLayout(); foot.setSpacing(6)
    for label, ic, fn in ((tr("بررسی امنیت", "Security audit"), "check", lambda: _audit(win)), (tr("خروجی رمزنگاری‌شده", "Export (encrypted)"), "download", lambda: _export(win)), (tr("وارد کردن", "Import"), "plus", lambda: _import(win)),
                          (tr("وارد کردن CSV مرورگر", "Import browser CSV"), "plus", lambda: _import_csv(win)), (tr("تغییر رمز اصلی", "Change master"), "settings", lambda: _change(win))):
        b = GlassButton(label, win.theme, icon=ic); b.clicked.connect(lambda _c=False, f=fn: f()); foot.addWidget(b)
    win.vault_idle = QComboBox()
    for mnt in IDLE_CHOICES:
        win.vault_idle.addItem(to_fa_digits(tr(f"قفل خودکار: {mnt} دقیقه", f"Auto-lock: {mnt} min")), mnt)
    cur = int(win.db.get_setting("vault_idle_minutes", 5)); win.vault_idle.setCurrentIndex(IDLE_CHOICES.index(cur) if cur in IDLE_CHOICES else 1)
    win.vault_idle.currentIndexChanged.connect(lambda _i: _set_idle(win)); foot.addWidget(win.vault_idle); foot.addStretch(1)
    win.vault_clip = QLabel(""); win.vault_clip.setStyleSheet("color:#FFB020;font-weight:700;background:transparent;"); foot.addWidget(win.vault_clip); m.addLayout(foot)
    lay.addWidget(win.vault_main, 1)
    win.vault_timer = QTimer(win); win.vault_timer.setInterval(1000); win.vault_timer.timeout.connect(lambda: vault_tick(win)); win.vault_timer.start()
    win.pages.addWidget(page)


def _set(win, key: str, value) -> None:
    if win.vault_filter.get(key) != value:
        win.vault_filter[key] = value; refresh_vault(win)


def _set_idle(win) -> None:
    mnt = win.vault_idle.currentData()
    if isinstance(mnt, int):
        win.db.set_setting("vault_idle_minutes", mnt); vault(win).idle = mnt * 60


def vault_tick(win) -> None:
    """Every second: live two-factor codes, the clipboard countdown, and the auto-lock (the page redraws when the state changes)."""
    v = vault(win)
    was = win.__dict__.get("_vault_was", None)
    now_open = v.exists() and v.unlocked()
    if was is not None and was != now_open:
        refresh_vault(win)
    win.__dict__["_vault_was"] = now_open
    clip = win.__dict__.get("_clip")
    left = int(clip["until"] - time.time()) if clip else 0
    win.vault_clip.setText(to_fa_digits(tr(f"📋 کلیپ‌بورد تا {left} ثانیه‌ی دیگر پاک می‌شود", f"📋 clipboard clears in {left} s")) if left > 0 else "")
    for i in range(win.vault_rows.count()):
        w = win.vault_rows.itemAt(i).widget()
        if isinstance(w, VaultRow):
            w.tick()


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()


def refresh_vault(win) -> None:
    v = vault(win)
    exists, open_ = v.exists(), v.exists() and v.unlocked()
    win.__dict__["_vault_was"] = open_
    win.vault_gate.setVisible(not open_); win.vault_main.setVisible(open_); win.vault_add_btn.setEnabled(open_)
    win.vault_lock_btn.setText(tr("قفل کن", "Lock now") if open_ else (tr("ساخت گاوصندوق", "Create vault") if not exists else tr("باز کردن", "Unlock")))
    if not open_:
        win.vault_pw2.setVisible(not exists)
        win.vault_pw.setPlaceholderText(tr("رمز اصلی (۱۲ نویسه یا بیشتر؛ یک جمله‌ی بلند هم خوب است)", "Master password (12+ characters; a long passphrase is fine)") if not exists else tr("رمز اصلی", "Master password"))
        win.vault_gate_title.setText(tr("🔐 گاوصندوق رمز خودت را بساز", "🔐 Create your password vault") if not exists else tr("🔒 گاوصندوق قفل است", "🔒 The vault is locked"))
        win.vault_gate_text.setText(tr("همه‌ی رمزها با AES-256 رمزنگاری می‌شوند و کلید فقط از رمز اصلی تو ساخته می‌شود. رمز اصلی هرگز ذخیره نمی‌شود — اگر فراموشش کنی راه بازیابی نیست.", "Everything is encrypted with AES-256, the key comes only from your master password, and the master password is never stored — if you forget it there is no recovery.")
                                       if not exists else tr("برای دیدن رمزها رمز اصلی را بزن. بعد از بی‌کاری خودکار قفل می‌شود.", "Enter the master password to see your passwords. It locks itself when idle."))
        win.vault_gate_btn.setText(tr("ساخت گاوصندوق", "Create the vault") if not exists else tr("باز کردن", "Unlock"))
        win.vault_state.setText(tr("🔒 قفل", "🔒 Locked")); return
    es = v.entries(); au = v.audit(); f = win.vault_filter
    reused = {i for g in au["reused"] for i in g}
    counts = {"all": len(es), "fav": sum(e["favorite"] for e in es), "weak": len(au["weak"]), "reused": len(reused), "old": len(au["old"]), "totp": sum(bool(e["totp"]) for e in es)}
    win.vault_state.setText(to_fa_digits(tr(f"🔓 باز · {len(es)} رمز · رمزنگاری AES-256 + scrypt", f"🔓 Unlocked · {len(es)} passwords · AES-256 + scrypt")))
    _clear(win.vault_chips)
    for key, label, col in (("all", tr("همه", "All"), BLUE), ("fav", tr("★ علاقه‌مندی", "★ Favourites"), AMBER), ("weak", tr("⚠ ضعیف", "⚠ Weak"), RED), ("reused", tr("♻ تکراری", "♻ Reused"), AMBER), ("old", tr("🕓 قدیمی", "🕓 Old"), "#8DA3DB"), ("totp", tr("🔢 دومرحله‌ای", "🔢 2FA"), GREEN)):
        b = QPushButton(to_fa_digits(f"{label}  {counts[key]}")); b.setCursor(Qt.PointingHandCursor)
        on = f["flt"] == key
        b.setStyleSheet(f"QPushButton{{background:{'rgba(255,255,255,0.18)' if on else 'rgba(255,255,255,0.06)'};color:{col if key != 'all' or not on else '#FFFFFF'};border:{2 if on else 1}px solid {col if on else 'rgba(255,255,255,0.14)'};border-radius:15px;padding:6px 14px;font-weight:700;}}")
        b.clicked.connect(lambda _c=False, k=key: _set(win, "flt", k)); win.vault_chips.addWidget(b)
    win.vault_chips.addStretch(1)
    tags = sorted({t for e in es for t in e["tags"]})
    cur = f["tag"]; win.vault_tag.blockSignals(True); win.vault_tag.clear(); win.vault_tag.addItem(tr("همه‌ی برچسب‌ها", "All tags"), None)
    for t in tags:
        win.vault_tag.addItem("#" + t, t)
    _i = win.vault_tag.findData(cur); win.vault_tag.setCurrentIndex(_i if isinstance(_i, int) and _i > 0 else 0); win.vault_tag.blockSignals(False)
    win.vault_summary.setText(to_fa_digits(tr(f"🛡 {counts['weak']} رمز ضعیف · {counts['reused']} رمز تکراری · {counts['old']} رمز قدیمی‌تر از یک سال" + (" — پیشنهاد: روی «ضعیف» بزن و با «ساخت رمز قوی» عوضشان کن." if counts["weak"] or counts["reused"] else " — وضعیت خوب است ✓"),
                                              f"🛡 {counts['weak']} weak · {counts['reused']} reused · {counts['old']} older than a year" + (" — tip: open “Weak” and replace them with a generated password." if counts["weak"] or counts["reused"] else " — looking good ✓"))))
    rows = filter_entries(es, au, win.vault_search.text(), f["flt"], f["tag"], f["sort"])
    _clear(win.vault_rows)
    if not rows:
        win.vault_rows.addWidget(win.label(tr("رمزی با این فیلتر نیست.", "No passwords match.") if es else tr("هنوز رمزی ذخیره نکرده‌ای. «رمز تازه» را بزن یا از مرورگر وارد کن.", "Nothing saved yet. Press “Add password” or import from your browser."), 12, muted=True))
    for e in rows:
        win.vault_rows.addWidget(VaultRow(win, e, {"weak": e["id"] in au["weak"], "reused": e["id"] in reused, "old": e["id"] in au["old"]}, lambda: refresh_vault(win)))
    win.vault_rows.addStretch(1)


def _gate_submit(win) -> None:
    try:
        if not vault(win).exists():
            create_vault_ui(win, win.vault_pw.text(), win.vault_pw2.text())
        elif not unlock_ui(win, win.vault_pw.text()):
            win.toast(tr("رمز اشتباه است", "Wrong password")); win.vault_pw.clear(); return
    except vl.VaultError as exc:
        win.toast(str(exc)); return
    win.vault_pw.clear(); win.vault_pw2.clear(); refresh_vault(win)


def _lock_toggle(win) -> None:
    v = vault(win)
    if v.exists() and v.unlocked():
        v.lock()
    refresh_vault(win)
    if not v.unlocked():
        win.vault_pw.setFocus()


def _add(win) -> None:
    if vault(win).unlocked() and EntryDialog(win).exec_():
        refresh_vault(win)


def _audit(win) -> None:
    a = vault(win).audit()
    win.toast(to_fa_digits(tr(f"{len(a['weak'])} ضعیف · {len(a['reused'])} گروه تکراری · {len(a['old'])} قدیمی", f"{len(a['weak'])} weak · {len(a['reused'])} reused group(s) · {len(a['old'])} old")))


def _export(win) -> None:
    from PyQt5.QtWidgets import QInputDialog
    pw, ok = QInputDialog.getText(win, tr("رمز فایل خروجی", "Export password"), tr("یک رمز قوی برای فایل خروجی بنویس", "Choose a strong password for the file"), QLineEdit.Password)
    path, _ = QFileDialog.getSaveFileName(win, tr("ذخیره", "Save"), "freelog-vault.wtvault", "FreeLog vault (*.wtvault)") if ok else ("", "")
    if path:
        try:
            n = vault(win).export_file(Path(path), pw); win.toast(to_fa_digits(tr(f"{n} رمز صادر شد", f"{n} entries exported")))
        except vl.VaultError as exc:
            win.toast(str(exc))


def _import(win) -> None:
    from PyQt5.QtWidgets import QInputDialog
    path, _ = QFileDialog.getOpenFileName(win, tr("وارد کردن", "Import"), "", "FreeLog vault (*.wtvault)")
    if path:
        pw, ok = QInputDialog.getText(win, tr("رمز فایل", "File password"), tr("رمز فایل خروجی", "Password of the export file"), QLineEdit.Password)
        if ok:
            try:
                r = vault(win).import_file(Path(path), pw); win.toast(to_fa_digits(tr(f"{r['added']} افزوده، {r['skipped']} تکراری ردشد", f"{r['added']} added, {r['skipped']} duplicates skipped"))); refresh_vault(win)
            except vl.VaultError as exc:
                win.toast(str(exc))


def _import_csv(win) -> None:
    path, _ = QFileDialog.getOpenFileName(win, tr("CSV مرورگر یا مدیر رمز", "Browser / manager CSV"), "", "CSV (*.csv)")
    if path:
        try:
            r = vault(win).import_csv(Path(path)); win.toast(to_fa_digits(tr(f"{r['added']} رمز وارد شد · {r['skipped']} تکراری · {r['invalid']} نامعتبر — فایل CSV را حتماً پاک کن، رمزها در آن بدون رمزنگاری‌اند", f"{r['added']} imported · {r['skipped']} duplicates · {r['invalid']} invalid — delete the CSV now: it holds your passwords in clear text"))); refresh_vault(win)
        except vl.VaultError as exc:
            win.toast(str(exc))


def _change(win) -> None:
    if vault(win).unlocked():
        MasterDialog(win, "change").exec_()
