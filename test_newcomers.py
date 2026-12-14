import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

from aiogram.types import Message
import join_manager as joins
import newcomer_guard as guard

with patch.dict(os.environ, BOT_TOKEN="test"):
    import main

AD = "🔥 ВАКАНСИЯ В TELEGRAM!\nТребуется менеджер чата.\nОплата в звёздах ⭐\nПиши в @rabota_456bot"


class GuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(guard, "STATE", root / "new.json"))
        self.enterContext(patch.object(guard, "expires", {}))
        self.enterContext(patch.object(joins, "STATE_PATH", root / "pending.json"))
        self.enterContext(patch.object(joins.stats, "increment"))
        self.enterContext(patch.object(joins.access_control, "notify"))
        self.bot = AsyncMock()
        self.bot.send_message.return_value = Obj(message_id=12)
        self.bot.get_chat_member.return_value = Obj(status="member")
        self.user = Obj(id=99)
        self.addCleanup(joins.clear_user, -1, 99)

    def click(self, state, wrong=False):
        index = (state["correct"] + int(wrong)) % 6
        return Obj(message=Obj(message_id=12, chat=self.user), from_user=self.user,
                   data=f"captcha:{state['challenge']['token']}:{index}", answer=AsyncMock())

    async def test_two_steps(self):
        await joins.send_captcha(self.bot, -1, self.user)
        state = joins.pending[-1, 99]
        deadline = state["deadline"]
        first = self.click(state)
        await joins.handle_callback(self.bot, first)
        await joins.handle_private_start(self.bot, 99)
        await joins.handle_callback(self.bot, first)
        self.bot.restrict_chat_member.assert_not_awaited()
        self.bot.ban_chat_member.assert_not_awaited()
        self.assertEqual(state["deadline"], deadline)
        self.assertEqual(joins.load_state()[0]["challenge"]["step"], 2)
        for call in (self.bot.send_message.await_args, self.bot.edit_message_text.await_args):
            rows = call.kwargs["reply_markup"].inline_keyboard
            self.assertEqual(len({b.text for row in rows for b in row}), 6)
        last = self.click(state)
        await joins.handle_callback(self.bot, last)
        await joins.handle_callback(self.bot, last)
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.bot.send_message.assert_awaited_with(-1, joins.WELCOME_TEXT)
        self.assertTrue(guard.active(-1, 99))
        self.assertFalse(guard.active(-2, 99))
        self.assertEqual(guard.load(), guard.expires)
        with patch("time.time", return_value=time.time() + 86401):
            self.assertFalse(guard.active(-1, 99))

    async def test_wrong(self):
        await joins.send_captcha(self.bot, -1, self.user)
        await joins.handle_callback(self.bot, self.click(joins.pending[-1, 99], True))
        end = self.bot.ban_chat_member.await_args.kwargs["until_date"]
        self.assertAlmostEqual(end - time.time(), 86400, delta=2)
        self.bot.unban_chat_member.assert_not_awaited()

    async def test_messages(self):
        dp = main.Dispatcher()
        main.register_handlers(dp, self.bot)
        handler = AsyncMock()
        guard.record(-1, 99)
        for text in ("Привет", "Пиши @otheruser", AD, "https://example.org"):
            msg = Message.model_validate(dict(message_id=3, date=100, text=text,
                chat=dict(id=-1, type="supergroup"),
                **{"from": dict(id=99, first_name="A", is_bot=False)}))
            await dp.message.outer_middleware[0](handler, msg, {})
        handler.assert_awaited_once()
        self.assertEqual(self.bot.delete_message.await_count, 3)
        self.bot.ban_chat_member.assert_awaited_once_with(-1, 99)

    async def test_edited_forward_and_photo(self):
        dp = main.Dispatcher()
        main.register_handlers(dp, self.bot)
        handler = AsyncMock()
        guard.record(-1, 99)
        msg = Message.model_validate(dict(message_id=3, date=100, caption="Фото",
            chat=dict(id=-1, type="supergroup"),
            **{"from": dict(id=99, first_name="A", is_bot=False)}))
        check = dp.edited_message.outer_middleware[0]
        await check(handler, msg.model_copy(update={"forward_origin": object()}), {})
        with patch.object(main.image_job_ad_filter, "image_text", return_value="Работа на дому"):
            await check(handler, msg.model_copy(update={"photo": [object()]}), {})
        handler.assert_not_awaited()
        self.assertEqual(self.bot.delete_message.await_count, 2)
        self.bot.ban_chat_member.assert_not_awaited()
        self.bot.get_chat_member.return_value = Obj(status="administrator")
        await check(handler, msg.model_copy(update={"caption": AD}), {})
        handler.assert_awaited_once()


class AddressTests(unittest.TestCase):
    @patch.object(main, "BOT_USERNAME", "Udaliteli_bot")
    @patch.object(main, "BOT_ID", 77)
    def test_address(self):
        msg = Obj(text="", caption=None, reply_to_message=None)
        for text in ("вахтер", "Вахтёр", "ВАХТЕР, привет!", "Викинг-вахтёр", "@Udaliteli_bot"):
            msg.text = text
            self.assertTrue(main.is_bot_addressed(msg), text)
        for text in ("бот", "Бот, привет!", "вахтёры", "вахтерская", "@Udaliteli_bot2"):
            msg.text = text
            self.assertFalse(main.is_bot_addressed(msg), text)
        msg.reply_to_message = Obj(from_user=Obj(id=77))
        self.assertTrue(main.is_bot_addressed(msg))
        for name in ("вахтер", "вахтёр"):
            self.assertEqual(main.conversation.detect_category(name, addressed=True), "call")


class GameLinksTests(unittest.TestCase):
    def test_notice_matches_welcome_links(self):
        def links(text):
            return [line for line in text.splitlines() if line.startswith(("https://", "http://"))]

        notice = links(main.GAME_LINKS_NOTICE)
        self.assertEqual(len(set(notice)), 8)
        self.assertEqual(notice, links(joins.WELCOME_TEXT))
