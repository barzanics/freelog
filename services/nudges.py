"""Friendly, human notifications (Persian first, English too): "it is break time - go have a coffee and come back". The wording varies so it never feels like a robot repeating itself.
Tone: ``friendly`` (casual; addresses you with a word you choose - default «پسر»), ``polite`` (formal) or ``off``. Mute for a while from the tray menu."""
from __future__ import annotations

import datetime as dt
import random
from typing import Dict, List, Optional, Tuple

from ..core.database import Database
from ..core.persian import is_gregorian, now_utc

POOLS: Dict[str, Dict[str, Dict[str, List[Tuple[str, str]]]]] = {
    "fa": {
        "friendly": {
            "short_break": [("☕ وقت استراحته!", "برو یه استراحتی به خودت بده و بیا {addr}. یه قهوه بخور، {mins} دقیقه وقت داری 😄"), ("🧘 نفس بکش {addr}", "{mins} دقیقه از پشت میز پاشو؛ کش و قوسی بده، یه لیوان آب بخور و برگرد."),
                            ("☕ استراحت!", "مغزت یه نفس تازه می‌خواد. برو یه چایی/قهوه بیار و بیا، {addr} 🙂")],
            "long_break": [("🎉 دمت گرم {addr}!", "چند دور تمرکز زدی؛ یه استراحت طولانی حقته. یه چیزی بخور، یه قدمی بزن و با انرژی برگرد."), ("🏆 آفرین!", "این دوره‌ها رو عالی گذروندی {addr}. {mins} دقیقه بی‌خیال کار شو، حقته!")],
            "work": [("🍅 بزن بریم!", "استراحت تموم شد {addr}. {mins} دقیقه تمرکز کامل؛ گوشی رو بذار کنار 💪"), ("⏰ دوباره کار", "شارژ شدی؟ دور بعدی شروع شد، {mins} دقیقه فقط روی یه کار.")],
            "done": [("✅ تموم شد!", "این چرخه‌ی پومودورو تموم شد {addr}. حسابی کار کردی، به خودت افتخار کن!")],
            "idle_stopped": [("😴 نبودی…", "یه مدت از پشت سیستم نبودی، تایمر رو برات نگه داشتم. برگشتی بگو 🙂")],
            "eyes": [("👀 به چشمات استراحت بده", "۲۰ ثانیه به یه نقطه‌ی دور نگاه کن {addr}.")], "posture": [("🪑 صاف بشین", "کمرت رو صاف کن و چند لحظه بایست {addr}.")],
            "water": [("💧 آب!", "یه لیوان آب بخور {addr}؛ بدنت ازت ممنون می‌شه.")],
            "checkin": [("⏱ ساعت عوض شد", "بگو ساعت قبل چی کار کردی و ساعت بعد چی کار می‌کنی {addr}.")],
        },
        "polite": {
            "short_break": [("زمان استراحت", "لطفاً {mins} دقیقه از پشت میز فاصله بگیرید و استراحت کنید.")], "long_break": [("استراحت طولانی", "چند دوره‌ی تمرکز را به پایان رساندید؛ {mins} دقیقه استراحت کنید.")],
            "work": [("شروع دوره‌ی تمرکز", "استراحت به پایان رسید. دوره‌ی بعدی ({mins} دقیقه) آغاز شد.")], "done": [("پایان چرخه", "چرخه‌ی پومودورو کامل شد.")],
            "idle_stopped": [("تایمر متوقف شد", "به دلیل عدم فعالیت، تایمر متوقف شد.")], "eyes": [("استراحت چشم", "۲۰ ثانیه به نقطه‌ای دور نگاه کنید.")], "posture": [("وضعیت نشستن", "وضعیت نشستن را اصلاح کنید.")],
            "water": [("آب بنوشید", "کمی آب بنوشید.")], "checkin": [("چک‌این ساعتی", "لطفاً گزارش ساعت قبل و برنامه‌ی ساعت بعد را ثبت کنید.")],
        }},
    "en": {"friendly": {
        "short_break": [("☕ Break time!", "Go grab a coffee and come back, {mins} minutes to recharge 😄")], "long_break": [("🎉 Nice work!", "A few focus rounds done — enjoy a proper {mins}-minute break.")],
        "work": [("🍅 Back to it", "Break's over. {mins} minutes of focus — you've got this 💪")], "done": [("✅ Cycle complete", "Great session! Be proud of that.")], "idle_stopped": [("😴 You were away", "I paused your timer. Tell me when you're back 🙂")],
        "eyes": [("👀 Rest your eyes", "Look at something far away for 20 seconds.")], "posture": [("🪑 Posture check", "Sit up straight and stand for a moment.")], "water": [("💧 Water", "Time for a glass of water.")],
        "checkin": [("⏱ New hour", "What did you do last hour, and what's next?")]},
        "polite": {"short_break": [("Break time", "Please step away for {mins} minutes.")], "long_break": [("Long break", "Please take a {mins}-minute break.")], "work": [("Focus round", "The break is over; the next {mins}-minute round has started.")],
                   "done": [("Cycle complete", "The Pomodoro cycle is complete.")], "idle_stopped": [("Timer paused", "The timer was paused due to inactivity.")], "eyes": [("Rest your eyes", "Look at a distant point for 20 seconds.")],
                   "posture": [("Posture", "Please correct your posture.")], "water": [("Hydration", "Please drink some water.")], "checkin": [("Hourly check-in", "Please log last hour and plan the next.")]}},
}


def lang() -> str:
    return "en" if is_gregorian() else "fa"


def is_muted(db: Database, now: Optional[dt.datetime] = None) -> bool:
    until = db.get_setting("notify_muted_until")
    return bool(until) and dt.datetime.fromisoformat(until) > (now or now_utc())


def mute(db: Database, minutes: int, now: Optional[dt.datetime] = None) -> Optional[dt.datetime]:
    """Silence friendly nudges for a while (0 = unmute)."""
    if minutes <= 0:
        db.set_setting("notify_muted_until", ""); return None
    until = (now or now_utc()) + dt.timedelta(minutes=minutes)
    db.set_setting("notify_muted_until", until.isoformat())
    return until


def pick(db: Database, key: str, now: Optional[dt.datetime] = None, **fmt) -> Optional[Tuple[str, str]]:
    """(title, text) for a nudge, or None when nudges are off / muted. The same wording is never used twice in a row."""
    tone = db.get_setting("notify_tone", "friendly")
    if tone == "off" or is_muted(db, now):
        return None
    pool = POOLS[lang()].get(tone) or POOLS[lang()]["friendly"]
    options = pool.get(key) or POOLS[lang()]["friendly"].get(key)
    if not options:
        return None
    last = db.get_setting("nudge_last:" + key, -1)
    idx = random.choice([i for i in range(len(options)) if i != last] or [0])
    db.set_setting("nudge_last:" + key, idx)
    addr = db.get_setting("notify_address", "پسر" if lang() == "fa" else "")
    f = {"addr": addr, "mins": 5, **fmt}
    title, text = options[idx]
    return title.format(**f).strip(), " ".join(text.format(**f).split())


def pomodoro(db: Database, phase: str, minutes: int = 5, now: Optional[dt.datetime] = None) -> Optional[Tuple[str, str]]:
    key = {"short_break": "short_break", "long_break": "long_break", "work": "work", "idle": "done"}.get(phase)
    return pick(db, key, now, mins=minutes) if key else None
