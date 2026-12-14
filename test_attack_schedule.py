import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import attack_alerts as alerts


class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    now = datetime(2026, 12, 14, 22, 4, tzinfo=alerts.LOCAL_TZ)

    def event(self, text):
        return alerts._event_from_text(text, "Дракон", self.now)

    def test_stale_and_unrelated(self):
        for text in ("Дракон в 01:45", "Дракон ушёл. Обновление через 01:45",
                     "Дракон Морской Змей через 01:45", "Дракон через 03:00",
                     "01:45 Дракон", "Дракон в 22:04"):
            self.assertIsNone(self.event(text), text)

    def test_current(self):
        self.assertEqual(self.event("Дракон нападёт через 01:20:01"),
                         self.now + timedelta(hours=1, minutes=20, seconds=1))
        self.assertEqual(self.event("Дракон в 23:15"), self.now.replace(hour=23, minute=15))

    async def test_stale_cache(self):
        data = dict(date="2026-12-14", dragon_at="2026-12-14T23:45:00+00:00",
                    serpent_at="2026-12-14T23:45:00+00:00")
        with patch.object(alerts, "_load_json", return_value=data), patch.object(alerts, "datetime", wraps=datetime) as dt:
            dt.now.return_value = self.now
            self.assertEqual(alerts._today_schedule(), {})
            self.assertNotIn("через", await alerts.schedule_status_text())

    async def test_partial(self):
        data = dict(date="2026-12-14", dragon_at="2026-12-14T10:42:59+00:00",
                    serpent_at="2026-12-14T19:34:00+00:00")
        with patch.object(alerts, "_load_json", return_value=data), patch.object(alerts, "datetime", wraps=datetime) as dt:
            dt.now.return_value = self.now
            result = await alerts.schedule_status_text()
            self.assertIn("Дракон: время следующей атаки пока неизвестно", result)
            self.assertIn("Морской Змей: через 30 мин.", result)

    def test_moscow_reset(self):
        self.assertEqual(alerts.FETCH_TIMES, ((0, 1), (0, 2), (0, 5), (0, 10)))
        for month in (1, 7):
            now = datetime.fromisoformat(f"2026-{month:02d}-14T21:01:00+00:00").astimezone(alerts.LOCAL_TZ)
            self.assertEqual((now.day, now.hour, now.minute), (15, 0, 1))
            self.assertEqual(alerts._event_from_text("Дракон в 00:31", "Дракон", now),
                             now + timedelta(minutes=30))
            yesterday = {"date": f"2026-{month:02d}-14"}
            with patch.object(alerts, "_load_json", return_value=yesterday), patch.object(alerts, "datetime", wraps=datetime) as dt:
                dt.now.return_value = now
                self.assertEqual(alerts._today_schedule(), {})
