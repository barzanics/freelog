"""Tech News page: the articles of the feeds you chose (cached, so it works offline), unread / saved filters, search, and a source manager. Fetching runs in a background thread."""
from __future__ import annotations

import datetime as dt
import logging
import threading
from typing import Any, Dict, Optional

from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..core.database import Database
from ..core.persian import is_gregorian, now_utc, to_fa_digits, tr
from ..services import news
from .dialogs import PopDialog
from .fl_core import is_rtl_text
from .focus_widgets import BLUE, GRAY, GREEN
from .glass import GlassButton

log = logging.getLogger("worktracker.news_ui")


def ago(published: str, now: Optional[dt.datetime] = None) -> str:
    try:
        d = dt.datetime.fromisoformat(published)
    except (TypeError, ValueError):
        return ""
    s = int(((now or now_utc()) - d).total_seconds())
    if s < 3600:
        return to_fa_digits(tr(f"{max(1, s // 60)} دقیقه پیش", f"{max(1, s // 60)} min ago"))
    if s < 86400:
        return to_fa_digits(tr(f"{s // 3600} ساعت پیش", f"{s // 3600} h ago"))
    return to_fa_digits(tr(f"{s // 86400} روز پیش", f"{s // 86400} d ago"))


def start_refresh(win, fetcher=None) -> bool:
    """Fetch in a background thread (own database connection). False when a fetch is already running."""
    if win.__dict__.get("_news_job"):
        return False
    job: Dict[str, Any] = {"done": False, "result": None}
    win._news_job = job
    path = str(win.db.path)

    def work(db: Database, close: bool) -> None:
        try:
            job["result"] = news.refresh(db, fetcher) if fetcher else news.refresh(db)
        except Exception as exc:  # noqa: BLE001 - report, never crash
            job["result"] = {"new": 0, "fetched": 0, "errors": {"*": str(exc)[:120]}}
        finally:
            job["done"] = True
            if close:
                db.close()
    if path in (":memory:", ""):
        work(win.db, False)                                              # an in-memory database cannot be shared with a thread
    else:
        threading.Thread(target=lambda: work(Database(path), True), daemon=True, name="freelog-news").start()
    return True


def poll_refresh(win) -> Optional[Dict[str, Any]]:
    job = win.__dict__.get("_news_job")
    if not job or not job["done"]:
        return None
    win._news_job = None
    r = job["result"]
    if r["new"]:
        win.toast(to_fa_digits(tr(f"{r['new']} مقاله‌ی تازه", f"{r['new']} new article(s)")))
    elif r["errors"] and not r["fetched"]:
        win.toast(tr("اتصال برقرار نشد؛ مقاله‌های ذخیره‌شده در دسترس‌اند", "No connection — cached articles are still available"))
    if win.pages.currentWidget() is not None:
        refresh_news(win)
    return r


class Article(QFrame):
    def __init__(self, win, it: Dict[str, Any], on_change) -> None:
        super().__init__()
        unread = not it["read"]
        self.setObjectName("art"); self.it, self.win = it, win
        self.setStyleSheet(f"#art{{background:rgba(255,255,255,{0.09 if unread else 0.04});border:1px solid rgba(255,255,255,{0.18 if unread else 0.08});border-radius:16px;}}#art:hover{{background:rgba(255,255,255,0.12);}}")
        lay = QVBoxLayout(self); lay.setContentsMargins(16, 12, 16, 12); lay.setSpacing(6)
        title = QLabel(it["title"]); title.setWordWrap(True); title.setStyleSheet(f"font-size:15.5px;font-weight:{800 if unread else 600};background:transparent;{'color:#EAF0FF;' if unread else 'color:#9FB0D8;'}")
        title.setLayoutDirection(Qt.RightToLeft if is_rtl_text(it["title"]) else Qt.LeftToRight); title.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); lay.addWidget(title)
        meta = QHBoxLayout(); src = QLabel(it["source"]); src.setStyleSheet(f"color:{BLUE};font-weight:700;font-size:11.5px;background:transparent;")
        t = QLabel(ago(it["published"])); t.setStyleSheet("color:#8DA3DB;font-size:11.5px;background:transparent;")
        meta.addWidget(src); meta.addWidget(t); meta.addStretch(1); lay.addLayout(meta)
        if it["summary"]:
            s = QLabel(it["summary"][:240] + ("…" if len(it["summary"]) > 240 else "")); s.setWordWrap(True); s.setStyleSheet("color:#B8C6EC;font-size:12.5px;background:transparent;")
            s.setLayoutDirection(Qt.RightToLeft if is_rtl_text(it["summary"]) else Qt.LeftToRight); s.setAlignment(Qt.AlignLeading | Qt.AlignTop); lay.addWidget(s)
        row = QHBoxLayout(); row.setSpacing(8)
        for text, fn, primary in ((tr("باز کردن ↗", "Open ↗"), lambda: self.open(on_change), True), ("★" if it["bookmarked"] else "☆", lambda: (news.toggle_bookmark(win.db, it["id"]), on_change()), False),
                                  (tr("خوانده شد ✓", "Mark read ✓") if unread else tr("نخوانده", "Mark unread"), lambda: (news.set_flag(win.db, it["id"], read=int(unread)), on_change()), False)):
            b = GlassButton(text, win.theme, primary=primary); b.clicked.connect(lambda _c=False, f=fn: f()); row.addWidget(b)
        row.addStretch(1); lay.addLayout(row)

    def open(self, on_change) -> None:
        try:
            QDesktopServices.openUrl(QUrl(news.open_url(self.it)))
        except news.NewsError:
            self.win.toast(tr("این مقاله پیوند معتبر ندارد", "This article has no valid link")); return
        news.set_flag(self.win.db, self.it["id"], read=1); on_change()


class SourcesDialog(PopDialog):
    def __init__(self, win) -> None:
        super().__init__(win, tr("منبع‌های خبر", "News sources"), "settings", 640)
        self.list = QListWidget(); self.list.setMinimumHeight(240); self.body.addWidget(self.list)
        self.name, self.url = QLineEdit(), QLineEdit(); self.name.setPlaceholderText(tr("نام منبع", "Source name")); self.url.setPlaceholderText("https://example.com/feed.xml"); self.lang = QComboBox(); self.lang.addItem("English", "en"); self.lang.addItem("فارسی", "fa")
        for w in (self.name, self.url, self.lang):
            self.body.addWidget(w)
        add = GlassButton(tr("افزودن منبع", "Add source"), self.theme, primary=True, icon="plus"); add.clicked.connect(self.add)
        rm = GlassButton(tr("حذف انتخاب‌شده", "Remove selected"), self.theme, icon="trash"); rm.clicked.connect(self.remove)
        tg = GlassButton(tr("روشن / خاموش", "Enable / disable"), self.theme); tg.clicked.connect(self.toggle)
        close = GlassButton(tr("بستن", "Close"), self.theme); close.clicked.connect(self.accept); self.buttons(rm, tg, add, close); self.fill()

    def fill(self) -> None:
        self.list.clear()
        for s in news.sources(self.db):
            it = QListWidgetItem(("● " if s["enabled"] else "○ ") + s["name"] + "   (" + s["lang"] + ")" + (f"   ⚠ {s['last_error']}" if s["last_error"] else "")); it.setData(Qt.UserRole, s["id"]); self.list.addItem(it)

    def _sid(self) -> Optional[str]:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    def add(self) -> None:
        try:
            news.add_source(self.db, self.name.text(), self.url.text(), self.lang.currentData() if isinstance(self.lang.currentData(), str) else "en")
        except news.NewsError as exc:
            self.show_error(str(exc)); return
        self.name.clear(); self.url.clear(); self.fill()

    def remove(self) -> None:
        sid = self._sid()
        if sid:
            news.remove_source(self.db, sid); self.fill()

    def toggle(self) -> None:
        sid = self._sid()
        if sid:
            cur = next(s for s in news.sources(self.db) if s["id"] == sid); news.set_enabled(self.db, sid, not cur["enabled"]); self.fill()


def build_news(win) -> None:
    news.ensure_defaults(win.db)
    win.news_state = {"mode": "all", "source": None}
    page = QWidget(); v = QVBoxLayout(page); v.setContentsMargins(4, 4, 4, 4); v.setSpacing(10)
    win.news_learn = QLabel(""); win.news_learn.setWordWrap(True); win.news_learn.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(60,141,255,0.30),stop:1 rgba(159,107,255,0.30));border:1px solid rgba(125,170,255,0.4);border-radius:16px;padding:12px 16px;font-size:14px;font-weight:600;")
    win.news_learn.setAlignment(Qt.AlignLeading | Qt.AlignVCenter); v.addWidget(win.news_learn)
    bar = QHBoxLayout(); bar.setSpacing(8)
    for mode, label in (("all", tr("همه", "All")), ("unread", tr("نخوانده", "Unread")), ("saved", tr("ذخیره‌شده", "Saved"))):
        b = QPushButton(label); b.setCheckable(False); b.setCursor(Qt.PointingHandCursor); b.clicked.connect(lambda _c=False, m=mode: _set(win, "mode", m)); bar.addWidget(b); setattr(win, f"news_btn_{mode}", b)
    win.news_src = QComboBox(); win.news_src.setMinimumWidth(160); win.news_src.currentIndexChanged.connect(lambda _i: _set(win, "source", win.news_src.currentData() if isinstance(win.news_src.currentData(), str) else None)); bar.addWidget(win.news_src)
    win.news_search = QLineEdit(); win.news_search.setPlaceholderText(tr("جستجو در مقاله‌ها…", "Search articles…")); win.news_search.textChanged.connect(lambda _t: refresh_news(win)); bar.addWidget(win.news_search, 1)
    for text, fn in ((tr("به‌روزرسانی", "Refresh"), lambda: _refresh_click(win)), (tr("همه خوانده شد", "Mark all read"), lambda: (news.mark_all_read(win.db, win.news_state["source"]), refresh_news(win))), (tr("منبع‌ها…", "Sources…"), lambda: (SourcesDialog(win).exec_(), refresh_news(win)))):
        b = GlassButton(text, win.theme, primary=text == tr("به‌روزرسانی", "Refresh")); b.clicked.connect(lambda _c=False, f=fn: f()); bar.addWidget(b)
    v.addLayout(bar)
    win.news_status = win.label("", 10.5, muted=True); win.news_status.setWordWrap(True); v.addWidget(win.news_status)
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); win.news_body = QWidget(); win.news_list = QVBoxLayout(win.news_body); win.news_list.setSpacing(8); win.news_list.setContentsMargins(0, 0, 6, 0)
    sa.setWidget(win.news_body); v.addWidget(sa, 1); win.pages.addWidget(page)
    win._news_timer = QTimer(win); win._news_timer.setInterval(1500); win._news_timer.timeout.connect(lambda: poll_refresh(win)); win._news_timer.start()


def _set(win, key: str, value) -> None:
    if win.news_state.get(key) != value:
        win.news_state[key] = value; refresh_news(win)


def _refresh_click(win) -> None:
    if start_refresh(win):
        win.news_status.setText(tr("در حال دریافت خبرها…", "Fetching the latest articles…"))
        if win.__dict__.get("_news_job") is None:
            refresh_news(win)
    else:
        win.toast(tr("دریافت در حال انجام است", "A refresh is already running"))


def _clear(layout) -> None:
    while layout.count():
        it = layout.takeAt(0)
        if it is not None and it.widget() is not None:
            it.widget().deleteLater()


def refresh_news(win) -> None:
    st = win.news_state
    try:
        from .pages_ops import refresh_tip
        refresh_tip(win); tip = win.tip_btn.text() if isinstance(win.tip_btn.text(), str) else ""
    except Exception:  # noqa: BLE001
        tip = ""
    win.news_learn.setText("💡 " + (tip or tr("یادگیری روزانه: امروز یک مقاله بخوان و یک نکته یادداشت کن.", "Daily learning: read one article today and note one takeaway.")))
    cur = win.news_src.currentData() if win.news_src.count() else None
    win.news_src.blockSignals(True); win.news_src.clear(); win.news_src.addItem(tr("همه‌ی منبع‌ها", "All sources"), None); counts = news.unread_by_source(win.db)
    for s in news.sources(win.db):
        win.news_src.addItem(f"{s['name']}" + (f" ({counts[s['id']]})" if counts.get(s["id"]) else ""), s["id"])
    _i = win.news_src.findData(st["source"] if st["source"] else cur); win.news_src.setCurrentIndex(_i if isinstance(_i, int) and _i > 0 else 0); win.news_src.blockSignals(False)
    rows = news.items(win.db, source_id=st["source"], unread=st["mode"] == "unread", bookmarked=st["mode"] == "saved", query=win.news_search.text(), limit=80)
    unread = news.unread_count(win.db)
    last = win.db.get_setting("news_last_refresh")
    win.news_status.setText(to_fa_digits(tr(f"{unread} مقاله‌ی نخوانده · آخرین به‌روزرسانی: " + (ago(last) if last else "هنوز انجام نشده"), f"{unread} unread · last updated: " + (ago(last) if last else "never"))
                                          + ("" if win.db.get_setting("news_enabled", True) else tr(" · دریافت خودکار خاموش است", " · automatic fetching is off"))))
    for m, key in (("all", "news_btn_all"), ("unread", "news_btn_unread"), ("saved", "news_btn_saved")):
        getattr(win, key).setStyleSheet(f"QPushButton{{background:{'qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #4DA3FF,stop:1 #1E6BFF)' if st['mode'] == m else 'rgba(255,255,255,0.07)'};color:#FFFFFF;border:1px solid rgba(255,255,255,0.15);border-radius:15px;padding:7px 16px;font-weight:700;}}")
    _clear(win.news_list)
    if not rows:
        win.news_list.addWidget(win.label(tr("مقاله‌ای نیست. «به‌روزرسانی» را بزن (نیاز به اینترنت) یا منبع تازه اضافه کن.", "No articles. Press Refresh (needs a connection) or add a source."), 12, muted=True))
    for it in rows:
        win.news_list.addWidget(Article(win, it, lambda: refresh_news(win)))
    win.news_list.addStretch(1)
