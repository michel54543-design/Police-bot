import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import sys
import aiogram.types as real_types
import watch_reports as reports
import stats
import join_manager as joins
import access_control


class Reports(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(sys.modules, {"aiogram.types": real_types}))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(stats, "STATS_PATH", root / "stats.json"))
        self.enterContext(patch.object(joins, "STATE_PATH", root / "pending.json"))
        self.enterContext(patch.object(joins, "raid_bot", None))
        self.enterContext(patch.object(joins, "raid_mode", False))
        self.day = stats._today()
        self.bot = AsyncMock()
        self.bot.get_chat_administrators.return_value = [Obj(user=Obj(id=77, username=access_control.OWNER))]

    async def test_real_kick_paths(self):
        for i, delivery in enumerate(["waiting_private", "private", "private"], 1):
            joins.pending[-5, i] = dict(delivery=delivery, label="Тест @name", message_id=0)
            reports.record(-5, "attempt")
            await joins.kick_user(self.bot, -5, i, "wrong_answer" if i == 3 else "timeout")
        reports.record(-5, "attempt")
        reports.record(-5, "passed")
        msg = stats.daily_report_text(-5, self.day)
        self.assertIn("Сводка Вахтёра", msg)
        self.assertIn("25,00%", msg)
        self.assertNotIn("@name", msg)
        self.assertEqual(reports.totals(self.day, -5), dict(attempt=4, passed=1, late=1,
                         wrong=1, unopened=1, day_ban=1))
        self.assertEqual(reports.private_text(self.day, -5).count("@name"), 3)

    async def test_private_file_and_no_duplicates(self):
        for i in range(191):
            reports.record(-1, "unopened", i, "Участник")
        await reports.deliver(self.bot, self.day)
        await reports.deliver(self.bot, self.day)
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.await_args.args[0], -1)
        self.bot.send_document.assert_awaited_once()
        self.assertIn("panel:open:", self.bot.send_document.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)
        owner, file = self.bot.send_document.await_args.args
        self.assertEqual(owner, 77)
        self.assertEqual(file.data.decode("utf-8-sig").count("| ID "), 191)

    async def test_isolation(self):
        reports.record(-1, "wrong", 90, "Игрок")
        reports.record(-2, "passed")
        self.assertNotIn("Игрок", reports.private_text(self.day, -2))
        self.bot.get_chat_administrators.return_value = []
        await reports.deliver(self.bot, self.day)
        self.assertTrue(all(c.args[0] < 0 and "Игрок" not in c.args[1]
                            for c in self.bot.send_message.await_args_list))
        msg = Obj(chat=Obj(id=33), from_user=Obj(id=33, username="other"))
        self.bot.reset_mock()
        await reports.requested(self.bot, msg, False)
        self.bot.send_message.assert_not_awaited()

    async def test_owner_request(self):
        reports.cleanup()
        reports.record(-5, "late", 123, "Иван")
        owner = Obj(id=77, username=access_control.OWNER)
        msg = Obj(chat=Obj(id=77), from_user=owner, answer=AsyncMock())
        await reports.requested(self.bot, msg, False)
        self.bot.send_message.assert_awaited_once()
        uid, body = self.bot.send_message.await_args.args
        self.assertEqual(uid, 77)
        self.assertIn("Иван", body)
        self.assertIn("учёт с", body)
        msg.chat.id = -5
        await reports.requested(self.bot, msg, False)
        self.bot.send_message.assert_awaited_once()
