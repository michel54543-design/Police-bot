import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import access_control as ac
import access_panel as panel
import stats
import watch_reports as reports


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(stats, "STATS_PATH", root / "stats.json"))
        self.enterContext(patch.object(ac, "DB", root / "access.db"))
        self.enterContext(patch.object(ac, "recent", {}))
        self.bot = AsyncMock()
        self.owner = Obj(id=77, username=ac.OWNER)
        self.bot.get_chat_administrators.return_value = [Obj(user=self.owner)]
        self.member = Obj(user=Obj(id=11, username="player", is_bot=False), status="left")
        self.bot.get_chat_member.return_value = self.member
        self.msg = Obj(chat=Obj(id=77), edit_text=AsyncMock())
        self.day = stats._today()

    async def click(self, button):
        self.assertLessEqual(len(button.callback_data.encode()), 64)
        cb = Obj(message=self.msg, from_user=self.owner, data=button.callback_data, answer=AsyncMock())
        await panel.handle(self.bot, cb)
        return cb

    def keys(self):
        return self.msg.edit_text.await_args.kwargs["reply_markup"].inline_keyboard

    async def start(self, kind="late"):
        reports.record(-1, kind, 11, "Игрок @player")
        await self.click(panel.menu(self.day, -1).inline_keyboard[0][0])
        return self.bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard

    async def test_pages(self):
        for i in range(12, 202):
            reports.record(-1, "late", i, "Имя")
        reports.record(-1, "unopened", 11, "Имя")
        first = await self.start()
        self.assertEqual(len(first), 11)
        self.assertIn("1/20", self.bot.send_message.await_args.args[1])
        await self.click(first[-1][0])
        self.assertIn("2/20", self.msg.edit_text.await_args.args[0])
        await self.click(self.keys()[-1][0])
        self.assertIn("1/20", self.msg.edit_text.await_args.args[0])

    async def test_once(self):
        await self.click((await self.start())[0][0])
        button = self.keys()[0][0]
        await self.click(button)
        self.assertEqual(ac.consume(-1, 11), "allow")
        ac.recent.clear()
        await self.click(button)
        self.assertIsNone(ac.consume(-1, 11))

    async def test_changed_ban(self):
        await self.click((await self.start("wrong"))[0][0])
        self.member.status = "kicked"
        self.member.until_date = datetime.fromtimestamp(12345, timezone.utc)
        ac.remember(-1, self.member.user)
        ac.sql("UPDATE access SET ticket='active', expiry=12346")
        button = self.keys()[1][0]
        await self.click(button)
        self.bot.unban_chat_member.assert_not_awaited()
        ac.sql("UPDATE access SET expiry=12345")
        await self.click(button)
        self.bot.unban_chat_member.assert_awaited_once_with(chat_id=-1,user_id=11,only_if_banned=True)
        self.assertEqual(ac.sql("SELECT grant_type FROM access"), [("trusted",)])

    async def test_confirm_and_owner(self):
        await self.click((await self.start())[0][0])
        await self.click(self.keys()[2][0])
        self.bot.ban_chat_member.assert_not_awaited()
        confirm = self.keys()[0][0]
        self.msg.chat.id = -1
        await self.click(confirm)
        self.bot.ban_chat_member.assert_not_awaited()
        self.msg.chat.id = 77
        await self.click(confirm)
        self.bot.ban_chat_member.assert_awaited_once_with(chat_id=-1, user_id=11)

    async def test_later_attempt_invalidates_card(self):
        await self.click((await self.start())[0][0])
        reports.record(-1, "attempt", 11)
        await self.click(self.keys()[1][0])
        self.bot.unban_chat_member.assert_not_awaited()

    async def test_rejoined(self):
        await self.click((await self.start())[0][0])
        self.member.status = "member"
        await self.click(self.keys()[0][0])
        self.bot.unban_chat_member.assert_not_awaited()
