import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import moderation


class BotMuteTests(unittest.IsolatedAsyncioTestCase):
    def message(self, text, target=None):
        return Obj(text=text, caption=None, forward_origin=None, reply=AsyncMock(),
                   chat=Obj(id=-1), from_user=Obj(id=5),
                   reply_to_message=Obj(from_user=Obj(id=target)) if target else None)

    def test_direct(self):
        for text, target in [("Вахтёр, пошёл нахуй!", None), ("Бот, пошёл нахуй!", 7), ("@Udaliteli_bot иди на хуй", None),
                             ("Иди нахуй", 7), ("Пошел ты нахуй, вахтер", None)]:
            self.assertTrue(moderation.direct_bot_insult(self.message(text, target), 7, "Udaliteli_bot"), text)

    def test_not_direct(self):
        for text, target in [("Бот, иди нахуй", None), ("Бот, иди нахуй", 8), ("Иди нахуй", 8), ("Иди нахуй", None), ("Бот, Петя пошёл нахуй", None),
                             ("«Вахтёр, иди нахуй»", None), ("Иди нахуй @player", 7), ("Бот ты дебил", None)]:
            self.assertFalse(moderation.direct_bot_insult(self.message(text, target), 7, "Udaliteli_bot"), text)

    async def test_duration(self):
        bot = AsyncMock()
        msg = self.message("Бот иди нахуй")
        with patch("moderation.time.time", return_value=1000):
            await moderation.mute_for_bot_insult(bot, msg)
        args = bot.restrict_chat_member.await_args.kwargs
        self.assertEqual((args["chat_id"], args["user_id"], args["until_date"]), (-1, 5, 1600))
        self.assertFalse(args["permissions"].can_send_messages)
        msg.reply.assert_awaited_once()
