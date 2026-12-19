"""Private captcha report navigation for the owner."""
import logging
import secrets
import sqlite3

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import access_control as access
import watch_reports as reports

PAGE_SIZE = 10


def button(title, action, token, page, event=0):
    return InlineKeyboardButton(text=title, callback_data=f"panel:{action}:{token}:{page}:{event}")


def players(day, chat):
    # Keep one card per account, pointing to its last failed check.
    return reports.query("""
        SELECT rowid,uid,stamp,label,kind FROM events WHERE rowid IN (
            SELECT max(rowid) FROM events WHERE day=? AND chat=?
            AND kind IN ('wrong','unopened','late') GROUP BY uid
        ) ORDER BY rowid DESC""", (day, chat))


def menu(day, chat):
    if not players(day, chat):
        return None
    reports.query("""CREATE TABLE IF NOT EXISTS panels (
        token TEXT PRIMARY KEY, day TEXT, chat INTEGER, UNIQUE(day,chat))""")
    reports.query("DELETE FROM panels WHERE day NOT IN (SELECT DISTINCT day FROM events)")
    reports.query("INSERT OR IGNORE INTO panels VALUES(?,?,?)", (secrets.token_hex(10), day, chat))
    token = reports.query("SELECT token FROM panels WHERE day=? AND chat=?", (day, chat))[0][0]
    return InlineKeyboardMarkup(inline_keyboard=[[button("👥 Управление входом", "open", token, 0)]])


def page_view(rows, token, page, day, chat):
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(max(page, 0), pages - 1)
    start = page * PAGE_SIZE
    keys = []
    for event, uid, stamp, label, kind in rows[start:start+PAGE_SIZE]:
        title = f"{stamp[:5]} · {label[:28] or uid} · {reports.REASONS[kind]}"
        keys.append([button(title, "user", token, page, event)])
    nav = []
    if page:
        nav.append(button("⬅️ Назад", "list", token, page - 1))
    if page + 1 < pages:
        nav.append(button("Далее ➡️", "list", token, page + 1))
    if nav:
        keys.append(nav)
    return (f"🛡 Вахтёр • {day} • группа {chat}\n"
            f"Участников: {len(rows)} • страница {page+1}/{pages}\n"
            "Выберите игрока. Показана последняя неудачная попытка за день.",
            InlineKeyboardMarkup(inline_keyboard=keys))


def card(row, day, chat):
    _, uid, stamp, label, kind = row
    return (f"👤 {label or 'Без имени'}\nID {uid} • группа {chat}\n"
            f"{day} в {stamp} по Кишинёву\n{reports.REASONS[kind]}")


async def act(bot, chat, row, action):
    event, uid, _, _, kind = row
    latest = reports.query("""SELECT max(rowid) FROM events WHERE chat=? AND uid=?
                            AND kind IN ('wrong','late','unopened','resolved','attempt','passed','admitted')""", (chat, uid))
    if latest[0][0] != event:
        return "Эта попытка устарела или уже обработана."
    member = await bot.get_chat_member(chat, uid)
    if member.user.id != uid or member.user.is_bot or member.status not in {"left", "kicked"}:
        return "Игрок уже в группе или его статус изменился. Действие отменено."
    key = (chat, uid)
    if action == "ban":
        await bot.ban_chat_member(chat_id=chat, user_id=uid)
        access.sql("UPDATE access SET ticket=NULL, grant_type=NULL WHERE chat=? AND uid=?", key)
        access.recent.pop(key, None)
        result = "🚫 Вход заблокирован до ручного разбана."
    else:
        if member.status == "kicked":
            expiry = int(member.until_date.timestamp())
            if kind != "wrong" or not access.sql(
                    "SELECT 1 FROM access WHERE chat=? AND uid=? AND expiry=? AND ticket IS NOT NULL",
                    (*key, expiry)):
                return "Бан изменился или уже рассмотрен. Автоматическое снятие отменено."
        access.remember(chat, member.user)
        command = "допуск" if action == "once" else "доверенный"
        result = await access.apply(bot, chat, uid, command)
        result += " Игрок может войти по ссылке группы."
    reports.record(chat, "resolved", uid)
    return result


async def handle(bot, callback):
    msg, owner = callback.message, callback.from_user
    if not msg or msg.chat.id != owner.id or (owner.username or "").lower() != access.OWNER:
        await callback.answer("Только для владельца в личном чате.", show_alert=True)
        return
    try:
        _, action, token, page, event = callback.data.split(":")
        page, event = int(page), int(event)
        groups = reports.query("SELECT day,chat FROM panels WHERE token=?", (token,))
        if not groups:
            raise ValueError
        day, chat = groups[0]
        if owner.id != await access.admin_owner(bot, chat):
            await callback.answer("Нет прав в этой группе.", show_alert=True)
            return
        rows = players(day, chat)
        if not rows:
            raise ValueError
        if action in {"open", "list"}:
            text, keyboard = page_view(rows, token, page, day, chat)
        else:
            row = next((r for r in rows if r[0] == event), None)
            if not row:
                raise ValueError
            text = card(row, day, chat)
            back = [button("⬅️ К списку", "list", token, page)]
            keys = []
            if action == "user":
                keys = [[button("✅ Разрешить вход", "once", token, page, event)],
                        [button("⭐ Доверенный", "trust", token, page, event)],
                        [button("🚫 Заблокировать", "confirm", token, page, event)]]
            elif action == "confirm":
                text += "\n\nЗаблокировать до ручного разбана?"
                keys = [[button("Да, заблокировать", "ban", token, page, event)],
                        [button("Отмена", "user", token, page, event)]]
            elif action in {"once", "trust", "ban"}:
                async with access.lock:
                    result = await act(bot, chat, row, action)
                text += "\n\n" + result
            else:
                raise ValueError
            keyboard = InlineKeyboardMarkup(inline_keyboard=keys + [back])
    except (ValueError, sqlite3.OperationalError):
        await callback.answer("Список устарел. Запросите /непрошли.", show_alert=True)
        return
    except Exception:
        logging.exception("Access panel failed")
        await callback.answer("Проверьте права Вахтёра и статус игрока.", show_alert=True)
        return
    await callback.answer()
    if action == "open":
        await bot.send_message(owner.id, text, reply_markup=keyboard, parse_mode=None)
    else:
        await msg.edit_text(text, reply_markup=keyboard, parse_mode=None, disable_web_page_preview=True)
