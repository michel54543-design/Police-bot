"""Per-group event journal. Public totals and private captcha details stay separate."""
import logging
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta

import stats

REASONS = {"unopened": "Капча не доставлена", "late": "Не успел ответить",
           "wrong": "Неверный ответ"}


def query(statement, params=()):
    path = stats.STATS_PATH.with_name("watch_reports.sqlite3")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            day TEXT, chat INTEGER, kind TEXT, stamp TEXT, uid INTEGER, label TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_day ON events(day, chat, kind)")
        return db.execute(statement, params).fetchall()


def record(chat, kind, uid=None, label=""):
    if not chat or chat >= 0:
        return
    now = datetime.now(stats.MOLDOVA_TZ)
    try:
        query("INSERT INTO events VALUES (?,?,?,?,?,?)",
              (now.date().isoformat(), chat, kind, now.strftime("%H:%M:%S"), uid,
               " ".join(label.split())[:180]))
    except (OSError, sqlite3.Error):
        logging.exception("Report event write failed")


def totals(day, chat):
    return Counter(dict(query("SELECT kind,count(*) FROM events WHERE day=? AND chat=? GROUP BY kind",
                              (day, chat))))


def coverage(day):
    rows = query("SELECT stamp FROM events WHERE day=? AND kind='start' LIMIT 1", (day,))
    return f" (учёт с {rows[0][0]})" if rows else ""


def summary(day, chat):
    c = totals(day, chat)
    failed = sum(c[key] for key in REASONS)
    completed = failed + c["passed"]
    rate = (f"{100*c['passed']/completed:.2f}%".replace(".", ",") if completed else "нет данных")
    return (
        f"🛡 Сводка Вахтёра за {day}{coverage(day)}\n\n"
        f"👥 Попыток входа с капчей: {c['attempt']}\n"
        f"✅ Прошли капчу: {c['passed']}\n"
        f"🚫 Не прошли капчу: {failed}\n"
        f"  ❌ Неверный ответ: {c['wrong']}\n"
        f"  ⏳ Не начали (капча не доставлена): {c['unopened']}\n"
        f"  ⌛ Не успели ответить: {c['late']}\n"
        f"📊 Прошли среди завершённых проверок: {rate}\n\n"
        f"🔒 Банов на 24 часа за капчу: {c['day_ban']}\n"
        f"🚷 Банов за рекламу: {c['ad_ban']}\n"
        f"🗑 Удалено рекламных сообщений: {c['ad_deleted']}\n"
        f"🔇 Выдано мутов: {c['mute']}\n"
        f"⚔️ Осад: {c['raid']}"
    )


def private_text(day, chat):
    rows = query("""SELECT stamp,uid,label,kind FROM events WHERE day=? AND chat=?
                    AND kind IN ('wrong','late','unopened') ORDER BY rowid""", (day, chat))
    lines = [f"Вахтёр • {day}{coverage(day)} • группа {chat}", f"Не пройдено проверок: {len(rows)}",
             f"Уникальных участников: {len({row[1] for row in rows})}", "Время по Кишинёву"]
    for stamp, uid, label, kind in rows:
        lines.append(f"{stamp} | {REASONS[kind]} | {label or 'Без имени'} | ID {uid}")
    return "\n".join(lines)


async def send_private(bot, owner, chat, day):
    from aiogram.types import BufferedInputFile
    from access_panel import menu
    keyboard = menu(day, chat)
    text = private_text(day, chat)
    if len(text.encode()) <= 3800:
        await bot.send_message(owner, text, reply_markup=keyboard, parse_mode=None, disable_web_page_preview=True)
    else:
        file = BufferedInputFile(text.encode("utf-8-sig"), filename=f"captcha_{day}_{chat}.txt")
        await bot.send_document(owner, file, reply_markup=keyboard, caption="\n".join(text.splitlines()[:3]))


async def deliver(bot, day):
    import access_control
    chats = set(stats.chat_ids()) | {c for c, in query("SELECT DISTINCT chat FROM events WHERE day=? AND chat<0", (day,))}
    for chat in chats:
        if chat >= 0:
            continue
        sent = totals(day, chat)
        if not sent["public_sent"]:
            try:
                await bot.send_message(chat, stats.daily_report_text(chat, day))
                record(chat, "public_sent")
            except Exception:
                logging.exception("Group report failed chat=%s", chat)
        if not sent["private_sent"]:
            try:
                owner = await access_control.admin_owner(bot, chat)
                if not owner:
                    logging.warning("Owner missing from admins chat=%s", chat)
                    continue
                await send_private(bot, owner, chat, day)
                record(chat, "private_sent")
                logging.info("Private captcha report sent chat=%s", chat)
            except Exception as error:
                logging.warning("Private report failed chat=%s error=%s", chat, type(error).__name__)


async def requested(bot, message, yesterday):
    import access_control
    user = message.from_user
    if not user or message.chat.id != user.id or (user.username or "").lower() != access_control.OWNER:
        return
    day = (datetime.now(stats.MOLDOVA_TZ).date() - timedelta(days=int(yesterday))).isoformat()
    found = False
    for chat, in query("SELECT DISTINCT chat FROM events WHERE day=? AND chat<0", (day,)):
        if await access_control.admin_owner(bot, chat) == user.id:
            await send_private(bot, user.id, chat, day)
            found = True
    if not found:
        await message.answer("За эту дату нет сохранённых данных по доступным группам.")


def cleanup():
    now = datetime.now(stats.MOLDOVA_TZ)
    if not query("SELECT 1 FROM events LIMIT 1"):
        query("INSERT INTO events(day,chat,kind,stamp) VALUES (?,0,'start',?)",
              (now.date().isoformat(), now.strftime("%H:%M")))
    cutoff = (now.date() - timedelta(days=1)).isoformat()
    query("DELETE FROM events WHERE day < ?", (cutoff,))
