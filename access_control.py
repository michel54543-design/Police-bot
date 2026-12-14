"""Owner-only group access decisions, keyed by Telegram chat and user IDs."""
import asyncio
import logging
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

OWNER = "michel54543"
COMMANDS = ("разбан", "допуск", "доверенный", "убратьдоверие")
DB = Path(os.getenv("BOT_ACCESS_DB") or Path(__file__).with_name("access.sqlite3"))
lock = asyncio.Lock()
recent = {}
known = {}


def sql(query, params=()):
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS access (
            chat INTEGER, uid INTEGER, name TEXT, grant_type TEXT, ticket TEXT, expiry INTEGER,
            PRIMARY KEY(chat, uid))""")
        return db.execute(query, params).fetchall()


def remember(chat, user):
    name = (user.username or "").lower()
    sql("""INSERT INTO access(chat,uid,name) VALUES(?,?,?)
           ON CONFLICT(chat,uid) DO UPDATE SET name=excluded.name""", (chat, user.id, name))


def consume(chat, uid):
    now = time.monotonic()
    key = (chat, uid)
    # Telegram may deliver both new_chat_members and chat_member for one join.
    if recent.get(key, 0) > now:
        return "duplicate"
    rows = sql("SELECT grant_type FROM access WHERE chat=? AND uid=?", key)
    if not rows or not rows[0][0]:
        return None
    if rows[0][0] == "once":
        sql("UPDATE access SET grant_type=NULL WHERE chat=? AND uid=?", key)
    for k in list(recent):
        if recent[k] <= now:
            del recent[k]
    recent[key] = now + 20
    return "allow"


async def admin_owner(bot, chat):
    for member in await bot.get_chat_administrators(chat):
        if (member.user.username or "").lower() == OWNER:
            return member.user.id
    return None


async def notify(bot, chat, user, expiry):
    try:
        remember(chat, user)
        token = secrets.token_hex(12)
        sql("UPDATE access SET ticket=?, expiry=? WHERE chat=? AND uid=?",
            (token, expiry, chat, user.id))
        owner = await admin_owner(bot, chat)
        if not owner:
            logging.warning("Captcha owner not found among group admins")
            return
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Разрешить вход", callback_data="access:yes:" + token),
            InlineKeyboardButton(text="🚫 Оставить бан", callback_data="access:no:" + token),
        ]])
        handle = f" @{user.username}" if user.username else ""
        await bot.send_message(owner, f"❌ Ошибка в капче. Бан на 24 часа.\n"
                               f"👤 {user.full_name}{handle}\nID {user.id}\nГруппа {chat}\n"
                               "Разрешить вход — снять бан и пропустить одну капчу.",
                               reply_markup=keyboard)
    except Exception:
        logging.exception("Could not send owner captcha notice")


async def apply(bot, chat, uid, command):
    key = (chat, uid)
    if command == "убратьдоверие":
        sql("UPDATE access SET grant_type=NULL WHERE chat=? AND uid=?", key)
        recent.pop(key, None)
        return "Следующий вход с капчей."
    if command != "разбан":
        # Save before unbanning so an immediate join sees the permission.
        old = sql("SELECT grant_type FROM access WHERE chat=? AND uid=?", key)[0][0]
        grant = "trusted" if command == "доверенный" or old == "trusted" else "once"
        sql("UPDATE access SET grant_type=? WHERE chat=? AND uid=?", (grant, *key))
    try:
        await bot.unban_chat_member(chat_id=chat, user_id=uid, only_if_banned=True)
    except Exception:
        if command != "разбан":
            sql("UPDATE access SET grant_type=? WHERE chat=? AND uid=?", (old, *key))
        raise
    sql("UPDATE access SET ticket=NULL WHERE chat=? AND uid=?", key)
    if command == "разбан":
        return "Блокировка снята. Правила капчи не изменены."
    return "Вход без капчи до отмены доверия." if grant == "trusted" else "Следующий вход без капчи."


async def decide(bot, callback):
    msg = callback.message
    user = callback.from_user
    if not msg or msg.chat.id != user.id or (user.username or "").lower() != OWNER:
        await callback.answer("Только для владельца.", show_alert=True)
        return
    _, action, token = callback.data.split(":", 2)
    try:
        async with lock:
            rows = sql("SELECT chat,uid,expiry FROM access WHERE ticket=? AND expiry>?",
                       (token, time.time()))
            if not rows or action not in ("yes", "no"):
                await callback.answer("Кнопка устарела или решение уже принято.", show_alert=True)
                return
            chat, uid, expiry = rows[0]
            if user.id != await admin_owner(bot, chat):
                await callback.answer("Нет прав.", show_alert=True)
                return
            if action == "yes":
                member = await bot.get_chat_member(chat, uid)
                if member.status != "kicked" or int(member.until_date.timestamp()) != expiry:
                    await callback.answer("Блокировка изменилась. Проверьте участника.", show_alert=True)
                    return
                result = await apply(bot, chat, uid, "допуск")
            else:
                sql("UPDATE access SET ticket=NULL WHERE ticket=?", (token,))
                result = "Блокировка оставлена."
    except Exception:
        logging.exception("Owner captcha decision failed")
        await callback.answer("Не удалось выполнить. Проверьте права бота.", show_alert=True)
        return
    await callback.answer(result)
    await msg.edit_text(f"{msg.text}\n\n{result}", reply_markup=None)


async def resolve(bot, chat, arg, reply):
    if not arg and reply and reply.from_user:
        return reply.from_user
    if arg.isdecimal() and len(arg) <= 19:
        return (await bot.get_chat_member(chat, int(arg))).user
    if arg.startswith("@"):
        candidate = known.get((chat, arg[1:].lower()))
        if candidate:
            member = await bot.get_chat_member(chat, candidate)
            if (member.user.username or "").lower() == arg[1:].lower():
                return member.user
        name = arg[1:].lower()
        for (uid,) in sql("SELECT uid FROM access WHERE chat=? AND name=?", (chat, name)):
            member = await bot.get_chat_member(chat, uid)
            if (member.user.username or "").lower() == name:
                return member.user
    raise ValueError("Укажите ID, известный @username или ответьте на сообщение игрока.")


async def command(bot, message, cmd, chats):
    if not message.from_user or (message.from_user.username or "").lower() != OWNER:
        await message.answer("Только для владельца.")
        return
    chat = message.chat.id
    args = (cmd.args or "").split()
    reply = message.reply_to_message
    if chat > 0:
        reply = None
        groups = {gid for gid in chats if gid < 0}
        if len(args) == 2 and args[0].startswith("-") and args[0][1:].isdecimal():
            chat = int(args.pop(0))
        elif len(groups) == 1:
            chat = groups.pop()
        else:
            await message.answer(f"Укажите группу и игрока: /{cmd.command} -1001234567890 123456789")
            return
    try:
        if await admin_owner(bot, chat) != message.from_user.id:
            await message.answer("Владелец должен быть администратором этой группы.")
            return
        target = await resolve(bot, chat, " ".join(args), reply)
        if target.is_bot:
            await message.answer("Укажите игрока.")
            return
        async with lock:
            remember(chat, target)
            result = await apply(bot, chat, target.id, cmd.command)
    except ValueError as error:
        await message.answer(str(error))
        return
    except Exception:
        logging.exception("Access command failed")
        await message.answer("Не удалось выполнить команду. Проверьте ID группы, игрока и права бота.")
        return
    await message.answer(f"ID {target.id}. {result}")
