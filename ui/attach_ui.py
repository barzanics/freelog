"""Attachments in the UI: the attach bar (add, drag & drop, paste with Ctrl+V, record a voice note), a viewer / player for every kind (image, audio, video, text, anything else) and a small
image editor (pen, highlighter, eraser, several sizes and colours, rotate / flip) - also for a frame grabbed from a video. All storage / editing rules are in services/attachments.py and
services/media_edit.py; this file is the thin, guarded layer on top."""
from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from PyQt5.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QPointF, QRectF, Qt, QTimer, QUrl
from PyQt5.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit, QScrollArea, QSlider, QVBoxLayout, QWidget)

from ..core.persian import now_utc, to_fa_digits, tr
from ..services import attachments as at, media_edit as me
from .dialogs import PopDialog, confirm
from .glass import GlassButton

log = logging.getLogger("worktracker.attach_ui")
Source = Union[Path, Tuple[bytes, str]]
ICON = {"image": "🖼", "audio": "🎙", "video": "🎬", "document": "📄", "other": "📎"}
TEXT_EXT = {".txt", ".md", ".csv", ".json", ".log", ".py", ".html", ".xml", ".ini", ".yml", ".yaml"}


def encode_qimage(img: Any) -> bytes:
    """A QImage (from the clipboard) as PNG bytes."""
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly)
    ok = QImage(img).save(buf, "PNG")
    buf.close()
    return bytes(ba) if ok else b""


def items_from_mime(mime: Any, encode: Callable[[Any], bytes] = encode_qimage, now: Optional[dt.datetime] = None) -> List[Source]:
    """What a paste or a drop carries: local files (a dropped folder contributes its files, up to 20) or a bitmap (a screenshot) as ``(png bytes, name)``."""
    out: List[Source] = []
    if mime.hasUrls():
        for u in mime.urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.is_file():
                    out.append(p)
                elif p.is_dir():
                    out += [f for f in sorted(p.iterdir()) if f.is_file()][:20]
    if not out and mime.hasImage():
        data = encode(mime.imageData())
        if data:
            out.append((data, f"pasted-image-{(now or now_utc()):%Y%m%d-%H%M%S}.png"))
    return out


# ============================================================================== the bar
class AttachBar(QWidget):
    """Attachments of one item. Without an owner id (a task that is not saved yet) files are held and attached by ``commit(owner_id)`` when the task is saved."""

    def __init__(self, win, owner_type: str = "task", owner_id: Optional[str] = None, compact: bool = False) -> None:
        super().__init__()
        self.win, self.owner_type, self.owner_id, self.pending = win, owner_type, owner_id, []
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
        row = QHBoxLayout(); self.label = QLabel(""); self.label.setProperty("muted", True); row.addWidget(self.label, 1)
        self.can_record = self._recorder_available()
        for text, ic, fn, show in ((tr("افزودن فایل…", "Add files…"), "plus", self.choose, True), (tr("چسباندن", "Paste"), "copy", self.paste, True), (tr("ضبط صدا", "Record voice"), "bell", self.toggle_record, self.can_record)):
            if show:
                b = GlassButton(text, win.theme, icon=ic); b.clicked.connect(lambda _c=False, f=fn: f()); row.addWidget(b)
                if fn == self.toggle_record:
                    self.rec_btn = b
        lay.addLayout(row)
        self.list = QListWidget(); self.list.setMaximumHeight(90 if compact else 150); self.list.setIconSize(__import__("PyQt5.QtCore", fromlist=["QSize"]).QSize(36, 36)); self.list.itemDoubleClicked.connect(lambda _i: self.view())
        self.list.installEventFilter(self); lay.addWidget(self.list)
        if not compact:
            row2 = QHBoxLayout()
            for text, ic, fn in ((tr("نمایش / پخش", "View / play"), "eye", self.view), (tr("ذخیره‌ی نسخه…", "Save a copy…"), "download", self.save_copy), (tr("حذف", "Remove"), "trash", self.remove)):
                b = GlassButton(text, win.theme, icon=ic); b.clicked.connect(lambda _c=False, f=fn: f()); row2.addWidget(b)
            row2.addStretch(); lay.addLayout(row2)
        self._rec = None
        self.refresh()

    # ---- state
    def bind(self, owner_id: Optional[str], owner_type: Optional[str] = None) -> None:
        self.owner_id = owner_id
        if owner_type:
            self.owner_type = owner_type
        self.refresh()

    def rows(self) -> List[Dict[str, Any]]:
        return at.for_owner(self.win.db, self.owner_id) if self.owner_id else []

    def count(self) -> int:
        return len(self.rows()) + len(self.pending)

    def refresh(self) -> None:
        self.list.clear()
        for r in self.rows():
            th = at.thumbnail(self.win.data_dir, r) if r["kind"] == "image" else None
            it = QListWidgetItem((QIcon(QPixmap(str(th))) if th else QIcon()), f"{'' if th else ICON.get(r['kind'], '📎') + ' '}{r['name']}  ·  {at.human_size(r['size'])}" + ("  ⚠" if r["risky"] else ""))
            it.setData(Qt.UserRole, r["id"]); self.list.addItem(it)
        for s in self.pending:
            name = s.name if isinstance(s, Path) else s[1]
            it = QListWidgetItem(f"⏳ {name}"); it.setData(Qt.UserRole, None); self.list.addItem(it)
        n = self.count()
        self.label.setText(to_fa_digits(tr(f"📎 {n} پیوست — بکش و رها کن، Ctrl+V بزن یا فایل اضافه کن", f"📎 {n} attachment(s) — drop, press Ctrl+V or add files")) if n else tr("📎 پیوستی نیست — فایل را بکش و رها کن یا Ctrl+V بزن", "📎 No attachments — drop files or press Ctrl+V"))

    # ---- adding
    def add_sources(self, sources: List[Source]) -> None:
        if not sources:
            return
        if not self.owner_id:
            self.pending += list(sources); self.refresh(); return
        res = at.add_many(self.win.db, self.win.data_dir, self.owner_id, sources, self.owner_type)
        if res["failed"]:
            self.win.toast("⚠ " + "; ".join(f"{n}: {why}" for n, why in res["failed"][:2]))
        elif res["added"]:
            self.win.toast(to_fa_digits(tr(f"{len(res['added'])} پیوست اضافه شد", f"{len(res['added'])} attachment(s) added")))
        self.refresh()

    def commit(self, owner_id: str, keep: bool = True) -> Dict[str, Any]:
        """Attach everything that was waiting for the task to be saved. ``keep=False`` (the quick panel) leaves the bar unbound so the NEXT task starts with a clean list."""
        pend, self.pending, self.owner_id = self.pending, [], (owner_id if keep else None)
        res = at.add_many(self.win.db, self.win.data_dir, owner_id, pend, self.owner_type) if pend else {"added": [], "failed": []}
        if res["failed"] and not keep:
            self.pending = [s for s in pend if (s.name if isinstance(s, Path) else s[1]) in {n for n, _w in res["failed"]}]        # keep what failed so nothing is silently lost
        if res["failed"]:
            self.win.toast("⚠ " + "; ".join(f"{n}: {why}" for n, why in res["failed"][:2]))
        self.refresh()
        return res

    def choose(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, tr("افزودن پیوست", "Add attachments"), "", "All files (*)")
        self.add_sources([Path(f) for f in files])

    def paste(self) -> bool:
        items = items_from_mime(QApplication.clipboard().mimeData())
        self.add_sources(items)
        if not items:
            self.win.toast(tr("در کلیپ‌بورد تصویر یا فایلی نیست", "The clipboard holds no image or file"))
        return bool(items)

    def drop_mime(self, mime: Any) -> bool:
        items = items_from_mime(mime)
        self.add_sources(items)
        return bool(items)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        m = e.mimeData()
        if m.hasUrls() or m.hasImage():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        if self.drop_mime(e.mimeData()):
            e.acceptProposedAction()

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_V and (ev.modifiers() & Qt.ControlModifier):
            return self.paste()
        if ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Delete:
            self.remove(); return True
        return False

    # ---- voice
    @staticmethod
    def _recorder_available() -> bool:
        try:
            from PyQt5.QtMultimedia import QAudioRecorder  # noqa: F401
            return True
        except Exception:  # noqa: BLE001
            return False

    def toggle_record(self) -> None:
        from PyQt5.QtMultimedia import QAudioEncoderSettings, QAudioRecorder, QMultimedia, QVideoEncoderSettings
        if self._rec is None:
            r = QAudioRecorder(self); s = QAudioEncoderSettings(); s.setCodec("audio/pcm"); s.setSampleRate(16000); s.setChannelCount(1); s.setQuality(QMultimedia.HighQuality)
            r.setEncodingSettings(s, QVideoEncoderSettings(), "audio/x-wav")
            f = tempfile.NamedTemporaryFile(suffix=".wav", delete=False); f.close(); r.setOutputLocation(QUrl.fromLocalFile(f.name)); self._rec_file = f.name
            r.record(); self._rec = r; self._rec_t = 0
            self._rec_timer = QTimer(self); self._rec_timer.setInterval(1000); self._rec_timer.timeout.connect(self._rec_tick); self._rec_timer.start(); self.rec_btn.setText("⏹ " + tr("توقف", "Stop"))
        else:
            self._rec.stop(); self._rec_timer.stop(); self.rec_btn.setText(tr("ضبط صدا", "Record voice")); self._rec = None
            QTimer.singleShot(400, self._finish_record)                          # the encoder needs a moment to finalise the file

    def _rec_tick(self) -> None:
        self._rec_t += 1; self.rec_btn.setText(f"⏹ {self._rec_t // 60}:{self._rec_t % 60:02d}")

    def _finish_record(self) -> None:
        try:
            data = Path(self._rec_file).read_bytes()
            Path(self._rec_file).unlink(missing_ok=True)
            self.add_sources([(data, f"voice-note-{now_utc():%Y%m%d-%H%M%S}.wav")])
        except OSError:
            self.win.toast(tr("ضبط صدا ذخیره نشد", "The recording could not be saved"))

    # ---- item actions
    def _row(self) -> Optional[Dict[str, Any]]:
        it = self.list.currentItem()
        aid = it.data(Qt.UserRole) if it is not None else None
        return next((r for r in self.rows() if r["id"] == aid), None)

    def view(self) -> None:
        rows = self.rows()
        r = self._row() or (rows[0] if rows else None)
        if r is not None:
            AttachViewer(self.win, rows, rows.index(r), self).exec_()
            self.refresh()

    def save_copy(self) -> None:
        r = self._row()
        if r is None:
            return
        dest, _ = QFileDialog.getSaveFileName(self, tr("ذخیره", "Save"), r["name"])
        if dest:
            at.export_copy(self.win.db, self.win.data_dir, r["id"], dest); self.win.toast(tr("ذخیره شد", "Saved"))

    def remove(self) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        aid = it.data(Qt.UserRole)
        if aid is None:                                                   # a file still waiting for the task to be saved
            i = self.list.row(it) - len(self.rows())
            if 0 <= i < len(self.pending):
                self.pending.pop(i)
        elif confirm(self.win, tr("این پیوست حذف شود؟", "Remove this attachment?")):
            at.remove(self.win.db, self.win.data_dir, aid)
        self.refresh()


# ============================================================================== image editor
class Canvas(QWidget):
    """Shows the image and the strokes drawn so far (strokes are kept in image pixels so the saved result matches exactly)."""

    def __init__(self, data: bytes) -> None:
        super().__init__()
        self.pix = QPixmap(); self.pix.loadFromData(data)
        self.strokes: List[Dict[str, Any]] = []; self.redo: List[Dict[str, Any]] = []; self.cur: Optional[Dict[str, Any]] = None
        self.tool, self.color, self.width = "pen", "#FF3B30", 8
        self.setMinimumSize(480, 320); self.setMouseTracking(True); self.setCursor(Qt.CrossCursor); self._warned = False

    def set_data(self, data: bytes) -> None:
        self.pix = QPixmap(); self.pix.loadFromData(data); self.strokes, self.redo, self.cur = [], [], None; self.update()

    def _fit(self) -> Tuple[QRectF, float]:
        if self.pix.isNull():
            return QRectF(), 1.0
        k = min(self.width() / self.pix.width(), self.height() / self.pix.height())
        w, h = self.pix.width() * k, self.pix.height() * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), k

    def to_img(self, p) -> Tuple[float, float]:
        r, k = self._fit()
        return (p.x() - r.x()) / k, (p.y() - r.y()) / k

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True); p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.fillRect(self.rect(), QColor("#0A1030"))
            r, k = self._fit()
            if not self.pix.isNull():
                p.drawPixmap(r.toRect(), self.pix)
            for s in self.strokes + ([self.cur] if self.cur else []):
                col = QColor(s["color"]); col.setAlpha(s.get("alpha", 255)); pen = QPen(col, s["width"] * k); pen.setCapStyle(Qt.RoundCap); pen.setJoinStyle(Qt.RoundJoin); p.setPen(pen)
                pts = [QPointF(r.x() + x * k, r.y() + y * k) for x, y in s["pts"]]
                if len(pts) == 1:
                    p.drawPoint(pts[0])
                else:
                    for a, b in zip(pts, pts[1:]):
                        p.drawLine(a, b)
        except Exception:  # noqa: BLE001
            if not self._warned:
                self._warned = True; log.exception("editor paint failed")
        finally:
            p.end()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.LeftButton or self.pix.isNull():
            return
        x, y = self.to_img(e.pos())
        if self.tool == "eraser":
            self.strokes = me.erase_near(self.strokes, x, y, max(6.0, self.width)); self.update(); return
        self.redo = []
        self.cur = {"pts": [(x, y)], "color": self.color, "width": self.width * (2.2 if self.tool == "highlighter" else 1), "alpha": 110 if self.tool == "highlighter" else 255}

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if e.buttons() & Qt.LeftButton:
            x, y = self.to_img(e.pos())
            if self.tool == "eraser":
                self.strokes = me.erase_near(self.strokes, x, y, max(6.0, self.width)); self.update()
            elif self.cur:
                self.cur["pts"].append((x, y)); self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self.cur:
            self.strokes.append(self.cur); self.cur = None; self.update()

    def undo(self) -> None:
        if self.strokes:
            self.redo.append(self.strokes.pop()); self.update()

    def redo_last(self) -> None:
        if self.redo:
            self.strokes.append(self.redo.pop()); self.update()


class ImageEditor(PopDialog):
    def __init__(self, win, data: bytes, owner_id: Optional[str], base_name: str, replace_id: Optional[str] = None, owner_type: str = "task") -> None:
        super().__init__(win, tr("ویرایش تصویر", "Edit image"), "edit", 1000)
        self.data, self.owner_id, self.base_name, self.replace_id, self.owner_type, self.saved = data, owner_id, base_name, replace_id, owner_type, None
        self.canvas = Canvas(data); self.canvas.setMinimumHeight(420)
        bar = QHBoxLayout(); bar.setSpacing(6)
        for key, label in (("pen", tr("قلم", "Pen")), ("highlighter", tr("ماژیک", "Highlighter")), ("eraser", tr("پاک‌کن", "Eraser"))):
            b = GlassButton(label, self.theme); b.clicked.connect(lambda _c=False, k=key: self._tool(k)); bar.addWidget(b)
        for c in me.COLORS:
            b = GlassButton("", self.theme); b.setFixedSize(30, 30); b.setStyleSheet(f"background:{c};border-radius:15px;border:2px solid rgba(255,255,255,120);"); b.clicked.connect(lambda _c=False, col=c: self._color(col)); bar.addWidget(b)
        bar.addStretch(); self.body.addLayout(bar)
        bar2 = QHBoxLayout(); bar2.setSpacing(6)
        for sz in me.PEN_SIZES:
            b = GlassButton(f"● {sz}", self.theme); b.clicked.connect(lambda _c=False, s=sz: self._size(s)); bar2.addWidget(b)
        for label, fn in ((tr("↶ واگرد", "↶ Undo"), self.canvas.undo), (tr("↷ بازگرد", "↷ Redo"), self.canvas.redo_last), (tr("پاک کردن همه", "Clear"), self._clear), (tr("⟲ چرخش", "⟲ Rotate"), lambda: self._xf(rotate=-90)),
                          (tr("⟳ چرخش", "⟳ Rotate"), lambda: self._xf(rotate=90)), (tr("⇋ آینه", "⇋ Flip"), lambda: self._xf(flip_h=True))):
            b = GlassButton(label, self.theme); b.clicked.connect(lambda _c=False, f=fn: f()); bar2.addWidget(b)
        bar2.addStretch(); self.body.addLayout(bar2); self.body.addWidget(self.canvas, 1)
        cancel = GlassButton(tr("انصراف", "Cancel"), self.theme); cancel.clicked.connect(self.reject)
        new = GlassButton(tr("ذخیره به‌عنوان پیوست جدید", "Save as new attachment"), self.theme, primary=True, icon="check"); new.clicked.connect(lambda: self._save(False))
        btns = [cancel, new]
        if replace_id:
            rep = GlassButton(tr("جایگزین اصلی", "Replace original"), self.theme, icon="refresh"); rep.clicked.connect(lambda: self._save(True)); btns.append(rep)
        self.buttons(*btns)

    def _tool(self, t: str) -> None:
        self.canvas.tool = t

    def _color(self, c: str) -> None:
        self.canvas.color = c
        if self.canvas.tool == "eraser":
            self.canvas.tool = "pen"

    def _size(self, s: int) -> None:
        self.canvas.width = s

    def _clear(self) -> None:
        self.canvas.strokes, self.canvas.redo = [], []; self.canvas.update()

    def _xf(self, **kw) -> None:
        try:
            self.data = me.transform(self.render(), **kw)                  # keep the drawing: render first, then transform the result
        except me.MediaError as exc:
            self.show_error(str(exc)); return
        self.canvas.set_data(self.data)

    def render(self) -> bytes:
        return me.render_strokes(self.data, self.canvas.strokes)

    def _save(self, replace: bool) -> None:
        try:
            png = self.render()
            name = f"{Path(self.base_name).stem}-edited.png"
            if not self.owner_id:
                raise at.AttachmentError(tr("پیوند به تسک ندارد", "No task to attach to"))
            row = at.add_bytes(self.win.db, self.win.data_dir, self.owner_id, png, name, self.owner_type)
            if replace and self.replace_id:
                at.remove(self.win.db, self.win.data_dir, self.replace_id)
            self.saved = row
        except (me.MediaError, at.AttachmentError) as exc:
            self.show_error(str(exc)); return
        self.accept()


# ============================================================================== viewer / player
def _fmt(ms: int) -> str:
    s = max(0, ms // 1000)
    return f"{s // 60}:{s % 60:02d}"


class Wave(QWidget):
    """The waveform of a voice note with a moving playhead."""

    def __init__(self, peaks: List[float]) -> None:
        super().__init__()
        self.peaks, self.pos = peaks or [0.1] * 60, 0.0
        self.setMinimumHeight(110); self._warned = False

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            n, w, h = len(self.peaks), self.width(), self.height()
            bw = w / n
            for i, v in enumerate(self.peaks):
                played = (i / n) <= self.pos
                p.setPen(Qt.NoPen); p.setBrush(QColor("#01DAFD" if played else "#3C6DD8"))
                bh = max(3.0, v * (h - 8)); p.drawRoundedRect(QRectF(i * bw + 1, (h - bh) / 2, max(2.0, bw - 2), bh), 2, 2)
        except Exception:  # noqa: BLE001
            if not self._warned:
                self._warned = True; log.exception("wave paint failed")
        finally:
            p.end()


class AttachViewer(PopDialog):
    def __init__(self, win, rows: List[Dict[str, Any]], index: int, bar: Optional[AttachBar] = None) -> None:
        super().__init__(win, tr("نمایش پیوست", "Attachment"), "eye", 980)
        self.rows, self.i, self.bar, self.player = rows, max(0, min(index, len(rows) - 1)), bar, None
        self.holder = QVBoxLayout(); self.body.addLayout(self.holder, 1)
        self.title_lbl = win.label("", 11, True); self.body.insertWidget(0, self.title_lbl)
        prev = GlassButton("‹", self.theme); prev.clicked.connect(lambda: self.go(-1)); nxt = GlassButton("›", self.theme); nxt.clicked.connect(lambda: self.go(1))
        ext = GlassButton(tr("باز کردن با برنامه‌ی سیستم", "Open with system app"), self.theme, icon="eye"); ext.clicked.connect(self.open_external)
        cp = GlassButton(tr("ذخیره‌ی نسخه…", "Save a copy…"), self.theme, icon="download"); cp.clicked.connect(self.save_copy)
        close = GlassButton(tr("بستن", "Close"), self.theme, primary=True); close.clicked.connect(self.accept)
        self.buttons(prev, nxt, ext, cp, close); self.show_current()

    def clear(self) -> None:
        self.stop()
        while self.holder.count():
            it = self.holder.takeAt(0)
            if it is not None and it.widget() is not None:
                it.widget().deleteLater()

    def stop(self) -> None:
        if self.player is not None:
            try:
                self.player.stop()
            except Exception:  # noqa: BLE001
                pass
            self.player = None

    def done(self, r: int) -> None:
        self.stop(); super().done(r)

    def go(self, d: int) -> None:
        self.i = (self.i + d) % len(self.rows); self.show_current()

    @property
    def row(self) -> Dict[str, Any]:
        return self.rows[self.i]

    def path(self) -> Path:
        return at.path_of(self.win.data_dir, self.row)

    def show_current(self) -> None:
        self.clear()
        r = self.row
        self.title_lbl.setText(to_fa_digits(f"{ICON.get(r['kind'], '📎')}  {r['name']}   ·   {at.human_size(r['size'])}   ·   {self.i + 1}/{len(self.rows)}" + ("   ⚠ " + tr("فایل اجرایی — خودکار باز نمی‌شود", "executable - never opened automatically") if r["risky"] else "")))
        try:
            {"image": self._image, "audio": self._audio, "video": self._video}.get(r["kind"], self._other)()
        except Exception:  # noqa: BLE001 - a broken file must never crash the viewer
            log.exception("viewer failed"); self.holder.addWidget(self.win.label(tr("این فایل قابل نمایش نیست", "This file cannot be previewed"), 11, muted=True))

    # ---- kinds
    def _image(self) -> None:
        pix = QPixmap(str(self.path()))
        lab = QLabel(); lab.setAlignment(Qt.AlignCenter); lab.setPixmap(pix.scaled(900, 520, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not pix.isNull() else QPixmap())
        sa = QScrollArea(); sa.setWidgetResizable(True); sa.setWidget(lab); sa.setMinimumHeight(420); self.holder.addWidget(sa)
        row = QHBoxLayout()
        zoom = QSlider(Qt.Horizontal); zoom.setRange(10, 300); zoom.setValue(100)
        zoom.valueChanged.connect(lambda v: lab.setPixmap(pix.scaledToWidth(max(40, int(pix.width() * v / 100 * min(1.0, 900 / max(1, pix.width())))), Qt.SmoothTransformation)))
        ed = GlassButton(tr("ویرایش / نقاشی روی تصویر", "Edit / draw on image"), self.theme, primary=True, icon="edit"); ed.clicked.connect(self.edit_image)
        row.addWidget(QLabel("🔍")); row.addWidget(zoom, 1); row.addWidget(ed); w = QWidget(); w.setLayout(row); self.holder.addWidget(w)

    def edit_image(self) -> None:
        r = self.row
        dlg = ImageEditor(self.win, self.path().read_bytes(), r["owner_id"], r["name"], r["id"], r["owner_type"])
        if dlg.exec_() and dlg.saved:
            self.rows = at.for_owner(self.win.db, r["owner_id"]); self.i = next((k for k, x in enumerate(self.rows) if x["id"] == dlg.saved["id"]), 0); self.show_current()

    def _player(self, video: bool):
        from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
        pl = QMediaPlayer(self); pl.setMedia(QMediaContent(QUrl.fromLocalFile(str(self.path())))); self.player = pl
        row = QHBoxLayout()
        play = GlassButton("▶", self.theme, primary=True); play.setFixedWidth(60)
        seek = QSlider(Qt.Horizontal); t = QLabel("0:00 / 0:00"); vol = QSlider(Qt.Horizontal); vol.setRange(0, 100); vol.setValue(80); vol.setMaximumWidth(110); pl.setVolume(80)
        play.clicked.connect(lambda: (pl.pause() if pl.state() == QMediaPlayer.PlayingState else pl.play()))
        pl.stateChanged.connect(lambda _s: play.setText("⏸" if pl.state() == QMediaPlayer.PlayingState else "▶"))
        pl.durationChanged.connect(lambda d: seek.setRange(0, d)); pl.positionChanged.connect(lambda p: (seek.setValue(p), t.setText(f"{_fmt(p)} / {_fmt(pl.duration())}"), self._tick(p, pl.duration())))
        seek.sliderMoved.connect(pl.setPosition); vol.valueChanged.connect(pl.setVolume)
        for w in (play, seek, t, QLabel("🔊"), vol):
            row.addWidget(w)
        box = QWidget(); box.setLayout(row)
        return pl, box

    def _tick(self, p: int, d: int) -> None:
        wv = getattr(self, "wave", None)
        if wv is not None and d:
            wv.pos = p / d; wv.update()

    def _audio(self) -> None:
        try:
            peaks = me.waveform(self.path().read_bytes(), 90) if self.row["name"].lower().endswith(".wav") else []
        except me.MediaError:
            peaks = []
        self.wave = Wave(peaks); self.holder.addWidget(self.wave)
        try:
            pl, box = self._player(False); self.holder.addWidget(box)
        except ImportError:
            self.holder.addWidget(self.win.label(tr("پخش درون‌برنامه‌ای در دسترس نیست؛ «باز کردن با برنامه‌ی سیستم» را بزن", "In-app playback is unavailable; use 'Open with system app'"), 10, muted=True))
        if self.row["name"].lower().endswith(".wav"):
            trim = GlassButton(tr("برش صدا…", "Trim audio…"), self.theme, icon="edit"); trim.clicked.connect(self.trim_audio); self.holder.addWidget(trim)

    def trim_audio(self) -> None:
        from PyQt5.QtWidgets import QInputDialog
        data = self.path().read_bytes()
        try:
            secs = me.wav_info(data)["seconds"]
            txt, ok = QInputDialog.getText(self, tr("برش صدا", "Trim audio"), tr(f"بازه به ثانیه (۰ تا {secs:.1f}) مثل 1.5-4", f"Range in seconds (0-{secs:.1f}), e.g. 1.5-4"))
            if not ok:
                return
            a, b = (float(x) for x in txt.split("-"))
            row = at.add_bytes(self.win.db, self.win.data_dir, self.row["owner_id"], me.trim_wav(data, a, b), f"{Path(self.row['name']).stem}-trimmed.wav", self.row["owner_type"])
        except (ValueError, me.MediaError, at.AttachmentError) as exc:
            self.show_error(str(exc)); return
        self.rows = at.for_owner(self.win.db, self.row["owner_id"]); self.i = next((k for k, x in enumerate(self.rows) if x["id"] == row["id"]), 0); self.show_current()

    def _video(self) -> None:
        from PyQt5.QtMultimediaWidgets import QVideoWidget
        pl, box = self._player(True)
        vw = QVideoWidget(); vw.setMinimumHeight(380); pl.setVideoOutput(vw); self.holder.addWidget(vw, 1); self.holder.addWidget(box)
        fr = GlassButton(tr("نقاشی روی این فریم", "Draw on this frame"), self.theme, icon="edit"); fr.clicked.connect(lambda: self.annotate_frame(vw)); self.holder.addWidget(fr)

    def annotate_frame(self, vw) -> None:
        pix = vw.grab()
        if pix.isNull():
            self.show_error(tr("فریم گرفته نشد", "Could not grab the frame")); return
        ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly); pix.save(buf, "PNG"); buf.close()
        r = self.row
        ImageEditor(self.win, bytes(ba), r["owner_id"], f"{Path(r['name']).stem}-frame.png", None, r["owner_type"]).exec_()

    def _other(self) -> None:
        r = self.row
        if Path(r["name"]).suffix.lower() in TEXT_EXT:
            box = QPlainTextEdit(); box.setReadOnly(True); box.setPlainText(self.path().read_bytes()[:40000].decode("utf-8", "replace")); box.setMinimumHeight(380); self.holder.addWidget(box)
        else:
            big = self.win.label(ICON.get(r["kind"], "📎"), 60); big.setAlignment(Qt.AlignCenter); self.holder.addWidget(big)
            self.holder.addWidget(self.win.label(tr("پیش‌نمایش درون‌برنامه‌ای برای این نوع فایل نیست.", "No in-app preview for this kind of file."), 11, muted=True))

    def open_external(self) -> None:
        if self.row["risky"]:
            self.win.toast(tr("فایل اجرایی از داخل برنامه باز نمی‌شود؛ «ذخیره‌ی نسخه» را بزن و با احتیاط باز کن", "Executables are not opened from here; save a copy and open it with care")); return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path())))

    def save_copy(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(self, tr("ذخیره", "Save"), self.row["name"])
        if dest:
            at.export_copy(self.win.db, self.win.data_dir, self.row["id"], dest); self.win.toast(tr("ذخیره شد", "Saved"))


class ItemAttachDialog(PopDialog):
    """Attachments of one list item / sub-task / check-list item."""

    def __init__(self, win, owner_id: str, owner_type: str, title: str) -> None:
        super().__init__(win, tr("پیوست‌ها", "Attachments") + " — " + title[:60], "plus", 700)
        self.bar = AttachBar(win, owner_type, owner_id); self.body.addWidget(self.bar)
        close = GlassButton(tr("بستن", "Close"), self.theme, primary=True); close.clicked.connect(self.accept); self.buttons(close)


class ChecklistAttachDialog(PopDialog):
    """Pick a check-list item or a sub-task of a task and attach files to it."""

    def __init__(self, win, entry) -> None:
        super().__init__(win, tr("پیوست آیتم‌های چک‌لیست و زیرتسک‌ها", "Check-list item & sub-task attachments"), "tasks", 720)
        self.entry = entry
        self.combo = QComboBox(); self.targets: List[Tuple[str, str]] = []
        for c in entry.checklist or []:
            text = (c.get("text") or c.get("title") or "").strip() if isinstance(c, dict) else str(c).strip()
            if text:
                self.combo.addItem("☑ " + text, len(self.targets)); self.targets.append((at.checklist_owner(entry.id, text), "checklist"))
        for r in win.db.conn.execute("SELECT id, title FROM entries WHERE parent_id=? AND column!='cancelled'", (entry.id,)):
            self.combo.addItem("↳ " + r[1], len(self.targets)); self.targets.append((r[0], "task"))
        self.bar = AttachBar(win, "checklist", self.targets[0][0] if self.targets else None)
        self.combo.currentIndexChanged.connect(lambda _i: self._pick())
        self.body.addWidget(self.combo); self.body.addWidget(self.bar)
        if not self.targets:
            self.body.addWidget(win.label(tr("این تسک چک‌لیست یا زیرتسکی ندارد", "This task has no check-list items or sub-tasks"), 10, muted=True))
        close = GlassButton(tr("بستن", "Close"), self.theme, primary=True); close.clicked.connect(self.accept); self.buttons(close)

    def _pick(self) -> None:
        i = self.combo.currentData()
        if i is not None and 0 <= i < len(self.targets):
            self.bar.bind(*self.targets[i])


class QuickAttachDialog(PopDialog):
    """A small window to attach files while writing a new task, from any tab (shares the task dialog's pending list)."""

    def __init__(self, win, main_bar: "AttachBar") -> None:
        super().__init__(win, tr("پیوست‌ها", "Attachments"), "plus", 640)
        self.main = main_bar
        self.bar = AttachBar(win, main_bar.owner_type, main_bar.owner_id); self.bar.pending = main_bar.pending; self.bar.refresh(); self.body.addWidget(self.bar)
        close = GlassButton(tr("تأیید", "Done"), self.theme, primary=True); close.clicked.connect(self.accept); self.buttons(close)

    def done(self, r: int) -> None:
        self.main.pending = self.bar.pending; self.main.refresh(); super().done(r)
