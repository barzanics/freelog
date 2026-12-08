"""The Passwords page: create / unlock the vault, add / edit / delete entries, generate strong passwords, copy (the clipboard is wiped after 20 s), audit, export / import, change the master
password. All cryptography and rules are in services/vault.py; the helpers here take plain values so they are tested without a display."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget

from ..core.persian import tr
from ..services import vault as vl
from .dialogs import PopDialog, confirm
from .glass import GlassButton, LiquidCheck

log = logging.getLogger("worktracker.vault_ui")
CLIPBOARD_SECONDS = 20


def vault(win) -> vl.Vault:
    if getattr(win, "vault", None) is None:
        win.vault = vl.Vault(win.db)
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
    tags = [t for t in str(v.get("tags", "")).replace("،", ",").split(",") if t.strip()]
    if eid:
        vt.update(eid, site=v["site"], url=v.get("url", ""), username=v.get("username", ""), password=v["password"], notes=v.get("notes", ""), tags=tags); return eid
    return vt.add(v["site"], v.get("username", ""), v["password"], v.get("url", ""), v.get("notes", ""), tags)


def copy_secret(win, eid: str, field: str = "password", seconds: int = CLIPBOARD_SECONDS) -> str:
    """Copy a field to the clipboard; passwords are removed from it again after ``seconds`` (only if it still holds that value)."""
    value = vault(win).get(eid)[field]
    cb = QApplication.clipboard()
    cb.setText(value)
    if field == "password":
        QTimer.singleShot(seconds * 1000, lambda: cb.clear() if cb.text() == value else None)
    return value


def open_site(win, eid: str) -> bool:
    from .event_alert import open_link
    url = vault(win).get(eid)["url"]
    return bool(url) and open_link(win, url)


# ---- dialogs -------------------------------------------------------------------------------
class MasterDialog(PopDialog):
    def __init__(self, win, mode: str) -> None:           # "create" | "unlock" | "change"
        title = {"create": tr("ساخت گاوصندوق رمز", "Create your vault"), "unlock": tr("باز کردن گاوصندوق", "Unlock the vault"), "change": tr("تغییر رمز اصلی", "Change master password")}[mode]
        super().__init__(win, title, "settings", 520)
        self.mode, self.ok_ = mode, False
        self.old = QLineEdit(); self.old.setEchoMode(QLineEdit.Password); self.old.setPlaceholderText(tr("رمز اصلی فعلی", "Current master password"))
        self.p1 = QLineEdit(); self.p1.setEchoMode(QLineEdit.Password); self.p1.setPlaceholderText(tr("رمز اصلی", "Master password") if mode != "change" else tr("رمز اصلی تازه", "New master password"))
        self.p2 = QLineEdit(); self.p2.setEchoMode(QLineEdit.Password); self.p2.setPlaceholderText(tr("تکرار رمز اصلی", "Repeat master password"))
        self.meter = QLabel(""); self.meter.setWordWrap(True); self.p1.textChanged.connect(self._meter)
        self.body.addWidget(self.win.label(tr("رمز اصلی فقط در حافظه می‌ماند و هیچ‌جا ذخیره نمی‌شود. اگر فراموشش کنی هیچ راهی برای بازیابی نیست — آن را در جای امن بنویس.", "The master password is never stored. If you forget it there is no recovery — write it down somewhere safe."), 9, muted=True))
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
        super().__init__(win, tr("رمز سایت", "Site password"), "settings", 560)
        self.entry = entry
        e = entry or {}
        self.f = {k: QLineEdit() for k in ("site", "url", "username", "password", "tags")}
        for k, w in self.f.items():
            w.setText(", ".join(e.get(k, [])) if k == "tags" else str(e.get(k, ""))); w.setPlaceholderText({"site": tr("نام سایت یا سرویس (مثلاً GitHub)", "Site or service (e.g. GitHub)"), "url": "https://…", "username": tr("نام کاربری / ایمیل", "User name / e-mail"),
                                                                                                                      "password": tr("رمز", "Password"), "tags": tr("برچسب‌ها (با ویرگول)", "Tags (comma separated)")}[k]); self.body.addWidget(w)
        self.f["password"].textChanged.connect(self._meter); self.meter = QLabel(""); self.body.addWidget(self.meter)
        self.show = LiquidCheck(tr("نمایش رمز", "Show password"), self.theme, False); self.show.toggled.connect(lambda on: self.f["password"].setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        self.f["password"].setEchoMode(QLineEdit.Password); self.body.addWidget(self.show)
        self.length = QSpinBox(); self.length.setRange(8, 64); self.length.setValue(20); self.sym = LiquidCheck(tr("نمادها", "Symbols"), self.theme, True)
        gen = GlassButton(tr("ساخت رمز قوی", "Generate strong password"), self.theme, icon="refresh"); gen.clicked.connect(self._gen)
        row = QHBoxLayout(); row.addWidget(self.length); row.addWidget(self.sym); row.addWidget(gen); self.body.addLayout(row)
        self.notes = QPlainTextEdit(); self.notes.setPlainText(e.get("notes", "")); self.notes.setMaximumHeight(80); self.notes.setPlaceholderText(tr("یادداشت (مثلاً کدهای بازیابی)", "Notes (e.g. recovery codes)")); self.body.addWidget(self.notes)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save); self.buttons(cancel, ok)
        self.saved: Optional[str] = None
        self._meter()

    def _gen(self) -> None:
        self.f["password"].setText(vl.generate_password(self.length.value(), symbols=self.sym.isChecked())); self.show.setChecked(True)

    def _meter(self) -> None:
        s = vl.strength(self.f["password"].text()); self.meter.setText(f"{s['label']} · {s['bits']:.0f} bits")

    def _save(self) -> None:
        try:
            self.saved = save_entry_values(self.win, {**{k: w.text() for k, w in self.f.items()}, "notes": self.notes.toPlainText()}, self.entry["id"] if self.entry else None)
        except vl.VaultError as exc:
            self.show_error(str(exc)); return
        self.accept()


# ---- the page ------------------------------------------------------------------------------
def build_vault(win) -> None:
    win.vault = vl.Vault(win.db)
    page = QWidget(); lay = QVBoxLayout(page); lay.setContentsMargins(4, 4, 4, 4); lay.setSpacing(10)
    win.vault_state = win.label("", 12, True); win.vault_state.setWordWrap(True); lay.addWidget(win.vault_state)
    top = QHBoxLayout(); win.vault_search = QLineEdit(); win.vault_search.setPlaceholderText(tr("جستجو…", "Search…")); win.vault_search.textChanged.connect(lambda _t: refresh_vault(win)); top.addWidget(win.vault_search, 1)
    for label, ic, fn in ((tr("رمز تازه", "Add"), "plus", lambda: _add(win)), (tr("ویرایش", "Edit"), "edit", lambda: _edit(win)), (tr("حذف", "Delete"), "trash", lambda: _delete(win)),
                          (tr("کپی رمز", "Copy password"), "copy", lambda: _copy(win, "password")), (tr("کپی نام کاربری", "Copy user"), "copy", lambda: _copy(win, "username")),
                          (tr("باز کردن سایت", "Open site"), "eye", lambda: _open(win))):
        b = GlassButton(label, win.theme, icon=ic); b.clicked.connect(lambda _c=False, f=fn: f()); top.addWidget(b)
    lay.addLayout(top)
    win.vault_list = QListWidget(); win.vault_list.setMinimumHeight(300); lay.addWidget(win.vault_list, 1)
    bar = QHBoxLayout()
    for label, ic, fn in ((tr("قفل / باز کردن", "Lock / unlock"), "play", lambda: _lock_toggle(win)), (tr("بررسی امنیت", "Security audit"), "check", lambda: _audit(win)), (tr("خروجی رمزنگاری‌شده", "Export (encrypted)"), "download", lambda: _export(win)),
                          (tr("وارد کردن", "Import"), "plus", lambda: _import(win)), (tr("تغییر رمز اصلی", "Change master"), "settings", lambda: _change(win))):
        b = GlassButton(label, win.theme, icon=ic); b.clicked.connect(lambda _c=False, f=fn: f()); bar.addWidget(b)
    lay.addLayout(bar)
    win.vault_timer = QTimer(win); win.vault_timer.setInterval(15000); win.vault_timer.timeout.connect(lambda: refresh_vault(win) if win.vault_state is not None else None); win.vault_timer.start()
    win.pages.addWidget(page)


def refresh_vault(win) -> None:
    v = vault(win)
    win.vault_list.clear()
    if not v.exists():
        win.vault_state.setText(tr("هنوز گاوصندوقی نساخته‌ای. «قفل / باز کردن» را بزن تا با یک رمز اصلی قوی بسازی.", "No vault yet. Press “Lock / unlock” to create one with a strong master password.")); return
    if not v.unlocked():
        win.vault_state.setText("🔒 " + tr("قفل است. برای دیدن رمزها آن را باز کن (بعد از ۵ دقیقه بی‌کاری خودکار قفل می‌شود).", "Locked. Unlock to see your passwords (it locks itself after 5 idle minutes).")); return
    es = v.entries(win.vault_search.text())
    win.vault_state.setText("🔓 " + tr(f"{len(es)} رمز ذخیره شده — رمزنگاری AES-256 + scrypt؛ در پشتیبان هم رمزنگاری‌شده می‌ماند.", f"{len(es)} saved — AES-256 + scrypt; stays encrypted in backups."))
    for e in es:
        it = QListWidgetItem(f"{e['site']}  ·  {e['username']}" + ("  ⚠" if vl.strength(e["password"])["score"] < 2 else "")); it.setData(Qt.UserRole, e["id"]); win.vault_list.addItem(it)


def _need_unlocked(win) -> bool:
    if not vault(win).unlocked():
        win.toast(tr("اول گاوصندوق را باز کن", "Unlock the vault first")); return False
    return True


def _selected(win) -> Optional[str]:
    it = win.vault_list.currentItem()
    return it.data(Qt.UserRole) if it is not None else None


def _lock_toggle(win) -> None:
    v = vault(win)
    if not v.exists():
        MasterDialog(win, "create").exec_()
    elif v.unlocked():
        v.lock()
    else:
        MasterDialog(win, "unlock").exec_()
    refresh_vault(win)


def _add(win) -> None:
    if _need_unlocked(win) and EntryDialog(win).exec_():
        refresh_vault(win)


def _edit(win) -> None:
    eid = _selected(win)
    if _need_unlocked(win) and eid and EntryDialog(win, vault(win).get(eid)).exec_():
        refresh_vault(win)


def _delete(win) -> None:
    eid = _selected(win)
    if _need_unlocked(win) and eid and confirm(win, tr("این رمز حذف شود؟", "Delete this entry?")):
        vault(win).delete(eid); refresh_vault(win)


def _copy(win, field: str) -> None:
    eid = _selected(win)
    if _need_unlocked(win) and eid:
        copy_secret(win, eid, field); win.toast(tr(f"کپی شد؛ رمز بعد از {CLIPBOARD_SECONDS} ثانیه از کلیپ‌بورد پاک می‌شود", f"Copied; a password is cleared from the clipboard after {CLIPBOARD_SECONDS} s") if field == "password" else tr("کپی شد", "Copied"))


def _open(win) -> None:
    eid = _selected(win)
    if _need_unlocked(win) and eid:
        open_site(win, eid)


def _audit(win) -> None:
    if _need_unlocked(win):
        a = vault(win).audit()
        win.toast(tr(f"{len(a['weak'])} رمز ضعیف · {len(a['reused'])} گروه رمز تکراری · {len(a['old'])} رمز قدیمی (بیش از یک سال)", f"{len(a['weak'])} weak · {len(a['reused'])} reused group(s) · {len(a['old'])} older than a year"))


def _export(win) -> None:
    if not _need_unlocked(win):
        return
    from PyQt5.QtWidgets import QInputDialog
    pw, ok = QInputDialog.getText(win, tr("رمز فایل خروجی", "Export password"), tr("یک رمز قوی برای فایل خروجی بنویس", "Choose a strong password for the file"), QLineEdit.Password)
    path, _ = QFileDialog.getSaveFileName(win, tr("ذخیره", "Save"), "freelog-vault.wtvault", "FreeLog vault (*.wtvault)") if ok else ("", "")
    if path:
        try:
            n = vault(win).export_file(Path(path), pw); win.toast(tr(f"{n} رمز صادر شد", f"{n} entries exported"))
        except vl.VaultError as exc:
            win.toast(str(exc))


def _import(win) -> None:
    if not _need_unlocked(win):
        return
    from PyQt5.QtWidgets import QInputDialog
    path, _ = QFileDialog.getOpenFileName(win, tr("وارد کردن", "Import"), "", "FreeLog vault (*.wtvault)")
    if path:
        pw, ok = QInputDialog.getText(win, tr("رمز فایل", "File password"), tr("رمز فایل خروجی", "Password of the export file"), QLineEdit.Password)
        if ok:
            try:
                r = vault(win).import_file(Path(path), pw); win.toast(tr(f"{r['added']} افزوده، {r['skipped']} تکراری ردشد", f"{r['added']} added, {r['skipped']} duplicates skipped")); refresh_vault(win)
            except vl.VaultError as exc:
                win.toast(str(exc))


def _change(win) -> None:
    if _need_unlocked(win):
        MasterDialog(win, "change").exec_()
