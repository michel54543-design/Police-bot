import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import access_control as ac
import join_manager as jm


class AccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ac, "DB", root / "access.db"))
        self.enterContext(patch.object(ac, "recent", {}))
        self.bot = AsyncMock()
        self.owner = Obj(username=ac.OWNER, id=77)
        self.bot.get_chat_administrators.return_value = [Obj(user=self.owner)]
        self.player = Obj(id=11, username="player", full_name="Игрок", is_bot=False)
        self.end = int(time.time()) + 86400
        self.member = Obj(user=self.player, status="kicked",
                          until_date=datetime.fromtimestamp(self.end, timezone.utc))
        self.bot.get_chat_member.return_value = self.member

    async def button(self, index=0):
        await ac.notify(self.bot, -1, self.player, self.end)
        args = self.bot.send_message.await_args
        self.assertEqual(args.args[0], 77)
        data = args.kwargs["reply_markup"].inline_keyboard[0][index].callback_data
        return Obj(message=Obj(chat=Obj(id=77), text="test", edit_text=AsyncMock()),
                   from_user=self.owner, data=data, answer=AsyncMock())

    async def test_once(self):
        cb = await self.button()
        await ac.decide(self.bot, cb)
        await ac.decide(self.bot, cb)
        self.bot.unban_chat_member.assert_awaited_once_with(chat_id=-1, user_id=11, only_if_banned=True)
        self.member.status = "member"
        with patch.object(jm.newcomer_guard, "record"):
            await jm.process_queued_user(self.bot, -1, self.player)
            await jm.process_queued_user(self.bot, -1, self.player)
        self.bot.restrict_chat_member.assert_not_awaited()
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.bot.send_message.assert_awaited_with(-1, jm.WELCOME_TEXT)
        ac.recent.clear()
        self.assertIsNone(ac.consume(-1, 11))

    async def test_keep(self):
        cb = await self.button(1)
        await ac.decide(self.bot, cb)
        self.assertFalse(ac.sql("SELECT uid FROM access WHERE ticket IS NOT NULL"))
        self.bot.unban_chat_member.assert_not_awaited()

    async def test_access_checks(self):
        cb = await self.button()
        cb.from_user = self.player
        await ac.decide(self.bot, cb)
        cb.from_user = self.owner
        self.member.until_date = datetime.fromtimestamp(self.end + 60, timezone.utc)
        await ac.decide(self.bot, cb)
        self.bot.unban_chat_member.assert_not_awaited()

    async def test_trust(self):
        ac.remember(-1, self.player)
        msg = Obj(chat=Obj(id=-1), from_user=self.owner, reply_to_message=None, answer=AsyncMock())
        await ac.command(self.bot, msg, Obj(args="@Player", command="доверенный"), [])
        self.assertIsNone(ac.consume(-2, 11))
        for _ in range(2):
            self.assertEqual(ac.consume(-1, 11), "allow")
            ac.recent.clear()
        await ac.command(self.bot, msg, Obj(args="11", command="убратьдоверие"), [])
        self.assertIsNone(ac.consume(-1, 11))
        self.player.username = "changed"
        with self.assertRaises(ValueError):
            await ac.resolve(self.bot, -1, "@player", None)

    async def test_unban_without_grant(self):
        ac.remember(-1, self.player)
        await ac.apply(self.bot, -1, 11, "разбан")
        self.assertIsNone(ac.consume(-1, 11))
        self.bot.unban_chat_member.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            await ac.apply(self.bot, -1, 11, "допуск")
        self.assertIsNone(ac.consume(-1, 11))
