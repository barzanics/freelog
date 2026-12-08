"""The profile dialog: name, role, company, contact details and a picture (shown in the header, used in report signatures)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from PyQt5.QtWidgets import QFileDialog, QLineEdit, QPlainTextEdit

from ..core.persian import tr
from ..services import profile
from .dialogs import PopDialog
from .glass import GlassButton


def save_profile_values(win, v: Dict[str, str], avatar_path: Optional[str] = None, remove_avatar: bool = False) -> Dict[str, Any]:
    out = profile.set_profile(win.db, **v)
    if avatar_path:
        profile.set_avatar(win.db, win.data_dir, __import__("pathlib").Path(avatar_path))
    elif remove_avatar:
        profile.remove_avatar(win.db, win.data_dir)
    hdr = getattr(win, "header", None)
    if hdr is not None and hasattr(hdr, "reload_avatar"):
        hdr.reload_avatar()
    return {**out, **profile.get(win.db, win.data_dir)}


class ProfileDialog(PopDialog):
    def __init__(self, win) -> None:
        super().__init__(win, tr("پروفایل من", "My profile"), "settings", 560)
        p = profile.get(win.db, win.data_dir)
        self.f = {k: QLineEdit() for k in ("name", "role", "company", "email", "phone", "website", "tax_id")}
        ph = {"name": tr("نام و نام خانوادگی", "Full name"), "role": tr("عنوان (مثلاً توسعه‌دهنده‌ی فریلنس)", "Role (e.g. Freelance developer)"), "company": tr("شرکت / برند", "Company / brand"), "email": tr("ایمیل", "E-mail"),
              "phone": tr("تلفن", "Phone"), "website": "https://", "tax_id": tr("شماره‌ی مالیاتی (اختیاری)", "Tax ID (optional)")}
        for k, e in self.f.items():
            e.setText(p[k]); e.setPlaceholderText(ph[k]); self.body.addWidget(e)
        self.bio = QPlainTextEdit(); self.bio.setPlainText(p["bio"]); self.bio.setMaximumHeight(70); self.bio.setPlaceholderText(tr("درباره‌ی من (اختیاری)", "About me (optional)")); self.body.addWidget(self.bio)
        self.avatar_path: Optional[str] = None; self.remove = False
        pick = GlassButton(tr("انتخاب عکس…", "Choose photo…"), self.theme, icon="plus"); pick.clicked.connect(self._pick)
        rm = GlassButton(tr("حذف عکس", "Remove photo"), self.theme, icon="trash"); rm.clicked.connect(self._remove)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        ok = GlassButton(tr("ذخیره", "Save"), self.theme, primary=True, icon="check"); ok.clicked.connect(self._save); self.buttons(pick, rm, cancel, ok)

    def _pick(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, tr("عکس پروفایل", "Profile photo"), "", "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if f:
            self.avatar_path, self.remove = f, False

    def _remove(self) -> None:
        self.avatar_path, self.remove = None, True

    def _save(self) -> None:
        try:
            save_profile_values(self.win, {**{k: e.text() for k, e in self.f.items()}, "bio": self.bio.toPlainText()}, self.avatar_path, self.remove)
        except profile.ProfileError as exc:
            self.show_error(str(exc)); return
        self.win.refresh_all(); self.accept()
