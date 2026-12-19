import asyncio
import json
import logging
import os
import re
import threading
import time
from contextlib import suppress
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message
from dotenv import load_dotenv

import auto_news
import attack_alerts
import challenges
import conversation
import image_job_ad_filter
import access_control
import access_panel
import watch_reports
import join_manager
import newcomer_guard
import jokes
import luck
import moderation
import predictions
import playful_mode
import riddles
import stats
import stories
import toasts
import today_tops
from utils import safe_delete_message

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("police.main")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not TOKEN:
    raise RuntimeError("BOT_TOKEN is not set")

BASE_DIR = Path(__file__).resolve().parent
OWNER_USERNAME = access_control.OWNER
YURA_USERNAME = "darkboogimen"

with (BASE_DIR / "owner_replies.json").open("r", encoding="utf-8") as f:
    OWNER_REPLIES = json.load(f)
with (BASE_DIR / "yura_replies.json").open("r", encoding="utf-8") as f:
    YURA_REPLIES = json.load(f)

BOT_ID = 0
BOT_USERNAME = ""
MOLDOVA_TZ = ZoneInfo("Europe/Chisinau")
GAME_LINKS_NOTICE = (
    "⚔️ <b>Актуальные рабочие ссылки на игру:</b>\n\n"
    "🇷🇺 Для игроков из России:\n"
    "https://playwekings.com\n\n"
    "🌍 Для всех игроков:\n"
    "https://wekings.online\n\n"
    "🌐 Дополнительные ссылки для входа:\n"
    "https://playwekings.mobi\n"
    "https://playwekings.ru\n"
    "https://proxy.playwekings.ru\n"
    "https://wekings.mobi\n\n"
    "🔧 Резервный адрес, если другие не открываются:\n"
    "http://87.228.3.220\n\n"
    "📊 <b>Статистика WEKINGS</b>\n"
    "Рейтинги, прирост игроков, топы и события игры:\n"
    "https://wekings-statistics.onrender.com"
)
TOP_COMMAND_COOLDOWN_SECONDS = 60 * 60
AD_OFFENSES_PATH = BASE_DIR / "ad_offenses.json"
AD_OFFENSE_WINDOW_SECONDS = 24 * 60 * 60
AD_OFFENSE_LIMIT = 2


def register_ad_offense(chat_id: int, user_id: int) -> int:
    """Сохраняет нарушения рекламы между перезапусками бота."""
    now = time.time()
    try:
        data = json.loads(AD_OFFENSES_PATH.read_text(encoding="utf-8")) if AD_OFFENSES_PATH.exists() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        logger.exception("AD OFFENSES LOAD ERROR")
        data = {}
    key = f"{chat_id}:{user_id}"
    stamps = data.get(key, [])
    if not isinstance(stamps, list):
        stamps = []
    recent = [float(stamp) for stamp in stamps if now - float(stamp) <= AD_OFFENSE_WINDOW_SECONDS]
    recent.append(now)
    data[key] = recent
    try:
        AD_OFFENSES_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        logger.exception("AD OFFENSES SAVE ERROR")
    return len(recent)
_top_command_last_used: dict[int, float] = {}
_top_command_lock = asyncio.Lock()

AD_PHRASES = (
    "заработок без вложений", "доход в день", "работа на дому", "работа из дома",
    "пишите менеджеру", "ставки на спорт", "казино", "инвестиции с гарантией",
    "крипто доход", "легкие деньги", "лёгкие деньги", "вакансия удаленно", "вакансия удалённо",
    "вакансия в телеграм", "вакансия в telegram", "менеджер чата", "оплата в звездах",
    "оплата в звёздах", "пиши в личку", "пиши мне", "набор сотрудников", "ищу сотрудников",
    "удаленная работа", "удалённая работа", "ежедневная оплата", "без опыта", "быстрый заработок",
    "пассивный доход", "приглашаю в команду", "напиши менеджеру", "работа онлайн",
)
AD_DOMAINS = (
    "t.me/", "telegram.me/", "wa.me/", "instagram.com/", "facebook.com/",
    "vk.com/", "discord.gg/", "bit.ly/", "tinyurl.com/", "t.me/+", "t.me/joinchat/",
)


def _entity_has_link(message: Message) -> tuple[bool, bool]:
    has_clickable_link = False
    has_text_link = False
    for entity in list(message.entities or []) + list(message.caption_entities or []):
        etype = getattr(entity.type, "value", str(entity.type))
        if etype == "url":
            has_clickable_link = True
        elif etype == "text_link":
            has_text_link = True
    return has_clickable_link, has_text_link


def looks_like_ad(message: Message, *, allow_plain_links: bool) -> bool:
    text = (message.text or message.caption or "").lower()
    has_clickable_link, has_text_link = _entity_has_link(message)

    # Любые ссылки на рекламные/внешние площадки из списка проверяются и после капчи.
    if any(domain in text for domain in AD_DOMAINS):
        return True
    if (has_clickable_link or has_text_link) and not allow_plain_links:
        return True
    # Рекламные формулировки блокируются даже у участников, прошедших капчу.
    if any(phrase in text for phrase in AD_PHRASES):
        return True
    return False


def is_bot_addressed(message: Message) -> bool:
    text = (message.text or message.caption or "").lower()
    if BOT_USERNAME and re.search(rf"(?<!\w)@{re.escape(BOT_USERNAME.lower())}\b", text):
        return True
    if re.search(r"(?<![\w@])(?:вахт[её]р|police(?:\s+bot)?|полис|полицейский)\b", text):
        return True
    reply = message.reply_to_message
    return bool(reply and reply.from_user and reply.from_user.id == BOT_ID)


def health_server() -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, *_args):
            return

    port = int(os.getenv("PORT", "10000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


async def is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        status = getattr(member.status, "value", str(member.status))
        return status in {"administrator", "creator"}
    except Exception:
        return False


async def daily_report_worker(bot: Bot) -> None:
    last_cleanup = None
    while True:
        now = datetime.now(MOLDOVA_TZ)
        try:
            if last_cleanup != now.date():
                watch_reports.cleanup()
                last_cleanup = now.date()
            if now.hour == 23 and now.minute == 59:
                await watch_reports.deliver(bot, now.date().isoformat())
        except Exception:
            logger.exception("Daily report worker failed")
        await asyncio.sleep(10)


async def send_command_result(message: Message, module, getter_name: str) -> None:
    if not message.from_user:
        return
    uid = message.from_user.id
    if not module.can_use(uid):
        await message.answer(module.cooldown_text(uid))
        return
    await message.answer(getattr(module, getter_name)(uid))


def register_handlers(dp: Dispatcher, bot: Bot) -> None:
    async def guard(handler, message: Message, data):
        user = message.from_user
        if (message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}
                or not user or user.is_bot or message.sender_chat):
            return await handler(message, data)
        chat_id = message.chat.id
        if user.username:
            if len(access_control.known) >= 10000:
                access_control.known.pop(next(iter(access_control.known)))
            access_control.known[chat_id, user.username.lower()] = user.id
        if moderation.direct_bot_insult(message, BOT_ID, BOT_USERNAME):
            if not await is_admin(bot, chat_id, user.id):
                await moderation.mute_for_bot_insult(bot, message)
                return
        spam = newcomer_guard.vacancy(message.text or message.caption or "")
        new = newcomer_guard.active(chat_id, user.id)
        if spam or new:
            admin = await is_admin(bot, chat_id, user.id)
            data["checked_admin"] = admin
            if not admin:
                image_ad = False
                blocked = spam or newcomer_guard.restricted(message, BOT_USERNAME)
                if not blocked and (message.photo or message.document):
                    ocr = await image_job_ad_filter.image_text(bot, message)
                    spam = newcomer_guard.vacancy(ocr)
                    image_ad = (spam or image_job_ad_filter.looks_like_job_ad_text(ocr)
                               or any(phrase in ocr.lower() for phrase in AD_PHRASES))
                    blocked = image_ad
                if blocked:
                    deleted = await safe_delete_message(bot, chat_id, message.message_id)
                    if deleted and (spam or image_ad or looks_like_ad(message, allow_plain_links=True)):
                        watch_reports.record(chat_id, "ad_deleted")
                    if spam:
                        await bot.ban_chat_member(chat_id, user.id)
                        watch_reports.record(chat_id, "ad_ban")
                    stats.increment("ads_removed", chat_id=chat_id)
                    return
        return await handler(message, data)

    dp.message.outer_middleware(guard)
    dp.edited_message.outer_middleware(guard)

    @dp.edited_message()
    async def checked_edit(message: Message) -> None:
        # Правки проходят через guard без повторного запуска команд.
        return

    @dp.message(Command(*access_control.COMMANDS))
    async def manage_access(message: Message, command) -> None:
        await access_control.command(bot, message, command, stats.chat_ids())

    @dp.callback_query(F.data.startswith("access:"))
    async def decide_access(callback: CallbackQuery) -> None:
        await access_control.decide(bot, callback)

    @dp.callback_query(F.data.startswith("panel:"))
    async def access_menu(callback: CallbackQuery) -> None:
        await access_panel.handle(bot, callback)

    @dp.message(Command("непрошли"))
    async def failed_checks(message: Message, command) -> None:
        await watch_reports.requested(bot, message, (command.args or "").strip().lower() == "вчера")

    @dp.message(CommandStart())
    async def start_handler(message: Message) -> None:
        if message.chat.type == ChatType.PRIVATE and message.from_user:
            handled = await join_manager.handle_private_start(bot, message.from_user.id)
            if handled:
                return
        await message.answer("🛡 Викинг-вахтёр на связи.")

    @dp.message(Command("анекдот"))
    async def joke_handler(message: Message) -> None:
        await send_command_result(message, jokes, "get_joke")

    @dp.message(Command("история"))
    async def story_handler(message: Message) -> None:
        await send_command_result(message, stories, "get_story")

    @dp.message(Command("тост"))
    async def toast_handler(message: Message) -> None:
        await send_command_result(message, toasts, "get_toast")

    @dp.message(Command("предсказание"))
    async def prediction_handler(message: Message) -> None:
        await send_command_result(message, predictions, "get_prediction")

    @dp.message(Command("фарт"))
    async def luck_handler(message: Message) -> None:
        await send_command_result(message, luck, "get_luck")

    @dp.message(Command("загадка"))
    async def riddle_handler(message: Message) -> None:
        if not message.from_user:
            return
        parts = (message.text or "").split(maxsplit=1)
        requested_category = parts[1] if len(parts) > 1 else None
        if requested_category and not riddles.normalize_category(requested_category):
            await message.answer("Категории: обычная, смешная, логическая, с_подвохом.")
            return
        await message.answer(riddles.new_riddle(
            message.chat.id,
            message.from_user.id,
            requested_category,
        ))

    @dp.message(Command("испытание"))
    async def challenge_handler(message: Message) -> None:
        await message.answer(challenges.get_challenge())

    @dp.message(Command("атакивкл"))
    async def attacks_on_handler(message: Message) -> None:
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            await message.answer("Эту команду нужно отправить в общей группе.")
            return
        stats.register_chat(message.chat.id)
        logger.info("ATTACK ALERTS ENABLED chat_id=%s", message.chat.id)
        await message.answer(await attack_alerts.schedule_status_text())

    @dp.message(Command("атакистатус"))
    async def attacks_status_handler(message: Message) -> None:
        if message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}:
            stats.register_chat(message.chat.id)
        await message.answer(await attack_alerts.schedule_status_text())

    @dp.message(Command("осадавкл"))
    async def raid_on(message: Message) -> None:
        if not message.from_user or (message.from_user.username or "").lower() not in {OWNER_USERNAME, YURA_USERNAME}:
            return
        join_manager.set_raid_mode(True, forced=True, chat_id=message.chat.id)
        await message.answer(join_manager.raid_status_text())

    @dp.message(Command("осадавыкл"))
    async def raid_off(message: Message) -> None:
        if not message.from_user or (message.from_user.username or "").lower() not in {OWNER_USERNAME, YURA_USERNAME}:
            return
        join_manager.set_raid_mode(False)
        await message.answer(join_manager.raid_status_text())

    @dp.message(Command("осадастатус", "нагрузка"))
    async def raid_status(message: Message) -> None:
        if not message.from_user or (message.from_user.username or "").lower() not in {OWNER_USERNAME, YURA_USERNAME}:
            return
        await message.answer(join_manager.raid_status_text())

    @dp.callback_query(F.data.startswith("captcha:"))
    async def captcha_callback(callback: CallbackQuery) -> None:
        await join_manager.handle_callback(bot, callback)

    @dp.callback_query(F.data == "verify:open")
    async def verify_callback(callback: CallbackQuery) -> None:
        await join_manager.handle_verify_button(bot, callback)

    @dp.chat_member()
    async def chat_member_handler(event: ChatMemberUpdated) -> None:
        await join_manager.handle_chat_member_update(bot, event)

    @dp.message(F.new_chat_members)
    async def new_members_handler(message: Message) -> None:
        await join_manager.handle_new_chat_members(bot, message)

    @dp.message(Command("сказать"))
    async def owner_say_handler(message: Message) -> None:
        # Только Михаил, только в личном чате с ботом.
        if message.chat.type != ChatType.PRIVATE or not message.from_user:
            return
        username = (message.from_user.username or "").lower()
        if username != OWNER_USERNAME:
            await message.answer("⛔ Эта команда доступна только владельцу.")
            return

        raw = (message.text or "").strip()
        parts = raw.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await message.answer("Напишите так: /сказать Ваш текст сообщения")
            return

        relay_text = parts[1].strip()
        delivered = 0
        for chat_id in stats.chat_ids():
            try:
                await bot.send_message(chat_id=chat_id, text=relay_text)
                delivered += 1
            except Exception as error:
                logger.exception("OWNER SAY ERROR chat_id=%s: %r", chat_id, error)

        if delivered:
            await message.answer("✅ Сообщение опубликовано в общем чате от имени бота.")
        else:
            await message.answer("⚠️ Общий чат пока не зарегистрирован у бота.")

    @dp.message(Command("топы"))
    async def today_top_command(message: Message) -> None:
        """Показывает TOP за сегодня. Общий лимит: один успешный вызов в час на чат."""
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        stats.register_chat(message.chat.id)
        chat_id = message.chat.id
        now_ts = datetime.now(MOLDOVA_TZ).timestamp()

        async with _top_command_lock:
            last_used = _top_command_last_used.get(chat_id, 0.0)
            remaining = int(TOP_COMMAND_COOLDOWN_SECONDS - (now_ts - last_used))
            if remaining > 0:
                minutes = max(1, (remaining + 59) // 60)
                await message.reply(f"⏳ /топы можно вызвать не чаще одного раза в час. Осталось примерно {minutes} мин.")
                return

            try:
                text = await today_tops.build_today_top_text()
            except Exception:
                logger.exception("TOP COMMAND BUILD ERROR chat_id=%s", chat_id)
                await message.reply("⚠️ Сейчас не удалось получить Топы сегодня. Попробуйте немного позже.")
                return

            # Отсчёт часа начинается только после успешного получения статистики.
            _top_command_last_used[chat_id] = datetime.now(MOLDOVA_TZ).timestamp()

        await message.answer(text, parse_mode="HTML")

    @dp.message()
    async def general_handler(message: Message, checked_admin: bool | None = None) -> None:
        if not message.from_user:
            return
        if message.chat.type == ChatType.PRIVATE:
            username = (message.from_user.username or "").lower()
            text = (message.text or message.caption or "").strip()
            lowered = text.lower().replace("ё", "е")
            if " ".join(lowered.split()) == "показать уведомления":
                if username != OWNER_USERNAME:
                    await message.answer("⛔ Эта команда доступна только владельцу.")
                    return
                chat_ids = [chat_id for chat_id in stats.chat_ids() if chat_id < 0]
                if not chat_ids:
                    await message.answer("⚠️ Общий чат пока не зарегистрирован у бота. Напишите сообщение в группе и повторите команду.")
                    return
                if len(chat_ids) > 1:
                    await message.answer("⚠️ Бот знает несколько групп. Нужно выбрать группу для уведомления; отправка отменена.")
                    return
                try:
                    await bot.send_message(
                        chat_id=chat_ids[0], text=GAME_LINKS_NOTICE,
                        parse_mode="HTML", disable_web_page_preview=True
                    )
                except Exception:
                    logger.exception("GAME LINKS NOTICE SEND ERROR chat_id=%s", chat_ids[0])
                    await message.answer("⚠️ Не удалось отправить уведомление в группу. Проверьте, что бот состоит в ней и может отправлять сообщения.")
                else:
                    await message.answer("✅ Уведомление со ссылками опубликовано в группе.")
                return
            if username == OWNER_USERNAME and lowered.startswith("начать шутить"):
                target = playful_mode.parse_target(text)
                if not target:
                    await message.answer("Напишите так: начать шутить @имя_пользователя")
                    return
                playful_mode.arm(target)
                await message.answer(
                    f"😄 Принято. Когда @{target} напишет в общей группе, "
                    "я обращусь к нему с одной шуткой. Повторяться по таймеру не буду."
                )
                return
            if username == OWNER_USERNAME and lowered.startswith("перестать шутить"):
                target = playful_mode.parse_target(text)
                if not target:
                    await message.answer("Напишите так: перестать шутить @имя_пользователя")
                    return
                removed = playful_mode.cancel(target)
                await message.answer("Команда отменена." if removed else "Для этого участника активной команды нет.")
                return
            # Обычные личные сообщения Михаила больше не публикуются в группу.
            # Для публикации используется только команда /сказать <текст>.
            return
        if message.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return

        stats.register_chat(message.chat.id)
        pending_captcha = join_manager.is_pending(message.chat.id, message.from_user.id)

        if checked_admin is None:
            checked_admin = await is_admin(bot, message.chat.id, message.from_user.id)
        if not checked_admin:
            detected_ad = looks_like_ad(message, allow_plain_links=not pending_captcha)
            if not detected_ad and message.photo and not newcomer_guard.active(message.chat.id, message.from_user.id):
                detected_ad = await image_job_ad_filter.image_contains_job_ad(bot, message)
            if detected_ad:
                if await safe_delete_message(bot, message.chat.id, message.message_id):
                    watch_reports.record(message.chat.id, "ad_deleted")
                stats.increment("ads_removed", chat_id=message.chat.id)
                violations = register_ad_offense(message.chat.id, message.from_user.id)
                logger.warning(
                    "AD REMOVED chat_id=%s user_id=%s violations_24h=%s",
                    message.chat.id, message.from_user.id, violations
                )
                if violations >= AD_OFFENSE_LIMIT:
                    try:
                        await bot.ban_chat_member(message.chat.id, message.from_user.id)
                        watch_reports.record(message.chat.id, "ad_ban")
                        await bot.send_message(
                            message.chat.id,
                            f"🚫 Пользователь {message.from_user.mention_html()} заблокирован за повторную рекламу.",
                            parse_mode="HTML",
                        )
                        logger.warning("AD USER BANNED chat_id=%s user_id=%s", message.chat.id, message.from_user.id)
                    except Exception:
                        logger.exception("AD BAN ERROR chat_id=%s user_id=%s", message.chat.id, message.from_user.id)
                else:
                    try:
                        await bot.send_message(message.chat.id, "⚠️ Реклама запрещена. Повторное нарушение приведёт к блокировке.")
                    except Exception:
                        logger.exception("AD WARNING SEND ERROR chat_id=%s", message.chat.id)
                return

        addressed = is_bot_addressed(message)
        if await moderation.handle_bad_language(bot, message, addressed_to_bot=addressed):
            return

        text = message.text or message.caption or ""
        conversation.remember(message.from_user.id, text)
        if not message.from_user.is_bot:
            display_name = message.from_user.full_name
            if message.from_user.username:
                display_name = f"@{message.from_user.username}"
            conversation.register_activity(message.chat.id, message.from_user.id, display_name)

            opener = playful_mode.take_opener(message.from_user.username or "", display_name)
            if opener:
                await message.reply(opener)
                return

        riddle_reply = riddles.check_answer(message.chat.id, message.from_user.id, text)
        if riddle_reply:
            await message.reply(riddle_reply)
            return

        if not conversation.should_respond(message.from_user.id, text, addressed):
            return

        username = (message.from_user.username or "").lower()
        # Вопросы о возможностях/командах всегда важнее персональных шуточных ответов.
        # Иначе владелец/Юра могли получить «Я слушаю» вместо списка возможностей.
        category = conversation.detect_category(text, addressed=True, continuation=conversation.is_dialog_continuation(message.from_user.id))
        if category == "commands":
            reply = conversation.reply_for(
                message.from_user.id, text, addressed=True, chat_id=message.chat.id
            )
        elif addressed and username == OWNER_USERNAME:
            reply = OWNER_REPLIES[message.from_user.id % len(OWNER_REPLIES)]
        elif addressed and username == YURA_USERNAME:
            reply = YURA_REPLIES[message.from_user.id % len(YURA_REPLIES)]
        else:
            reply = conversation.reply_for(
                message.from_user.id,
                text,
                addressed=addressed,
                chat_id=message.chat.id,
            )
        if reply:
            await message.reply(reply)

    auto_news.register(dp, bot)


async def main() -> None:
    global BOT_ID, BOT_USERNAME
    try:
        await asyncio.to_thread(image_job_ad_filter.check_ocr)
    except Exception:
        logger.exception("OCR startup check failed, will retry on incoming photos")
    bot = Bot(TOKEN)
    dp = Dispatcher()

    me = await bot.get_me()
    BOT_ID = me.id
    BOT_USERNAME = me.username or ""
    join_manager.set_bot_identity(BOT_ID, BOT_USERNAME)

    stats.ensure_file()
    await bot.delete_webhook(drop_pending_updates=True)
    await join_manager.start_workers()
    await join_manager.restore_pending(bot)
    await auto_news.start_worker(bot)
    register_handlers(dp, bot)
    report_task = asyncio.create_task(daily_report_worker(bot))
    today_tops_task = asyncio.create_task(today_tops.today_tops_worker(bot))
    attack_alert_task = asyncio.create_task(attack_alerts.attack_alert_worker(bot))

    logger.info("Police Bot started as @%s", BOT_USERNAME)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        today_tops_task.cancel()
        with suppress(asyncio.CancelledError):
            await today_tops_task
        attack_alert_task.cancel()
        with suppress(asyncio.CancelledError):
            await attack_alert_task
        report_task.cancel()
        with suppress(asyncio.CancelledError):
            await report_task
        await auto_news.stop_worker()
        await join_manager.stop_workers()
        await bot.session.close()


if __name__ == "__main__":
    threading.Thread(target=health_server, daemon=True).start()
    asyncio.run(main())
