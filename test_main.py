import unittest
from unittest.mock import AsyncMock, patch, MagicMock

import main


class MainHandlersTest(unittest.IsolatedAsyncioTestCase):
    @patch("main.db")
    async def test_get_notifications_panel_single(self, mock_db):
        mock_db.get_user = AsyncMock(return_value={
            "is_subscribed": True,
            "notify_timing": "1h",
            "notify_sessions": "main",
        })

        text, markup, subscribed = await main.get_notifications_panel(12345)
        self.assertTrue(subscribed)
        self.assertIn("Подписаны", text)
        self.assertIn("За 1 час", text)

        # Check buttons
        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]
        self.assertIn("✓ 1 час", button_texts)
        self.assertIn("1 день", button_texts)
        self.assertIn("15 мин", button_texts)
        self.assertNotIn("1ч + 15мин", button_texts)

    @patch("main.db")
    async def test_get_notifications_panel_multi(self, mock_db):
        mock_db.get_user = AsyncMock(return_value={
            "is_subscribed": True,
            "notify_timing": "1d,15m",
            "notify_sessions": "all",
        })

        text, markup, subscribed = await main.get_notifications_panel(12345)
        self.assertTrue(subscribed)
        self.assertIn("За 1 день, За 15 минут", text)

        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]
        self.assertIn("✓ 1 день", button_texts)
        self.assertIn("1 час", button_texts)
        self.assertIn("✓ 15 мин", button_texts)

    @patch("main.db")
    async def test_set_timing_toggle_on(self, mock_db):
        mock_db.get_user = AsyncMock(return_value={
            "is_subscribed": True,
            "notify_timing": "1h",
            "notify_sessions": "main",
        })
        mock_db.update_user_settings = AsyncMock()

        callback = MagicMock()
        callback.from_user.id = 12345
        callback.data = "set_timing:1d"
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_media = AsyncMock()

        await main.set_timing(callback)

        mock_db.update_user_settings.assert_awaited_once_with(12345, notify_timing="1d,1h")
        callback.answer.assert_awaited_once()
        callback.message.edit_media.assert_awaited_once()

    @patch("main.db")
    async def test_set_timing_toggle_off(self, mock_db):
        mock_db.get_user = AsyncMock(return_value={
            "is_subscribed": True,
            "notify_timing": "1d,1h",
            "notify_sessions": "main",
        })
        mock_db.update_user_settings = AsyncMock()

        callback = MagicMock()
        callback.from_user.id = 12345
        callback.data = "set_timing:1d"
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_media = AsyncMock()

        await main.set_timing(callback)

        mock_db.update_user_settings.assert_awaited_once_with(12345, notify_timing="1h")

    @patch("main.db")
    async def test_set_timing_prevent_empty(self, mock_db):
        mock_db.get_user = AsyncMock(return_value={
            "is_subscribed": True,
            "notify_timing": "1h",
            "notify_sessions": "main",
        })
        mock_db.update_user_settings = AsyncMock()

        callback = MagicMock()
        callback.from_user.id = 12345
        callback.data = "set_timing:1h"
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()

        await main.set_timing(callback)

        mock_db.update_user_settings.assert_not_awaited()
        callback.answer.assert_awaited_once_with("Выберите хотя бы один вариант времени", show_alert=True)

    @patch("main.db")
    @patch("main.api_client")
    async def test_get_race_details_only_qualifying_available(self, mock_api, mock_db):
        mock_db.cache = None
        mock_api.get_race_data = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{
                        "raceName": "Monaco Grand Prix",
                        "date": "2099-05-24",  # Future race
                        "time": "13:00:00Z",
                        "Circuit": {
                            "circuitName": "Circuit de Monaco",
                            "url": "http://circuit.com",
                            "Location": {"locality": "Monte-Carlo", "country": "Monaco"},
                        },
                        "url": "http://race.com",
                        "Qualifying": {"date": "2026-05-23", "time": "14:00:00Z"},  # Past qualifying
                    }]
                }
            }
        })
        mock_api.get_qualifying_results = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{"QualifyingResults": [{"position": "1", "Driver": {"givenName": "Max", "familyName": "Verstappen"}}]}]
                }
            }
        })
        mock_api.get_race_results = AsyncMock(return_value={
            "MRData": {"RaceTable": {"Races": []}}
        })

        callback = MagicMock()
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()

        callback_data = main.RaceCallback(round=6)
        await main.get_race_details(callback, callback_data)

        callback.message.edit_text.assert_awaited_once()
        _, kwargs = callback.message.edit_text.call_args
        markup = kwargs["reply_markup"]
        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]

        self.assertIn("Результаты квалификации", button_texts)
        self.assertNotIn("Результаты гонки", button_texts)
        self.assertIn("Назад", button_texts)

    @patch("main.db")
    @patch("main.api_client")
    async def test_get_race_details_both_available(self, mock_api, mock_db):
        mock_db.cache = None
        mock_api.get_race_data = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{
                        "raceName": "Bahrain Grand Prix",
                        "date": "2026-03-01",  # Past race
                        "time": "15:00:00Z",
                        "Circuit": {
                            "circuitName": "Bahrain International Circuit",
                            "url": "http://circuit.com",
                            "Location": {"locality": "Sakhir", "country": "Bahrain"},
                        },
                        "url": "http://race.com",
                        "Qualifying": {"date": "2026-02-28", "time": "15:00:00Z"},
                    }]
                }
            }
        })
        mock_api.get_qualifying_results = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{"QualifyingResults": [{"position": "1"}]}]
                }
            }
        })
        mock_api.get_race_results = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{"Results": [{"position": "1"}]}]
                }
            }
        })

        callback = MagicMock()
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()

        callback_data = main.RaceCallback(round=1)
        await main.get_race_details(callback, callback_data)

        _, kwargs = callback.message.edit_text.call_args
        markup = kwargs["reply_markup"]
        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]

        self.assertIn("Результаты гонки", button_texts)
        self.assertIn("Результаты квалификации", button_texts)
        self.assertIn("Назад", button_texts)

    @patch("main.db")
    @patch("main.api_client")
    async def test_get_race_details_neither_available_future_race(self, mock_api, mock_db):
        mock_db.cache = None
        mock_api.get_race_data = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{
                        "raceName": "Abu Dhabi Grand Prix",
                        "date": "2099-12-06",  # Far in future
                        "time": "13:00:00Z",
                        "Circuit": {
                            "circuitName": "Yas Marina Circuit",
                            "url": "http://circuit.com",
                            "Location": {"locality": "Abu Dhabi", "country": "UAE"},
                        },
                        "url": "http://race.com",
                        "Qualifying": {"date": "2099-12-05", "time": "14:00:00Z"},  # Far in future
                    }]
                }
            }
        })

        callback = MagicMock()
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()

        callback_data = main.RaceCallback(round=24)
        await main.get_race_details(callback, callback_data)

        # Neither get_race_results nor get_qualifying_results should be called for future sessions
        mock_api.get_race_results.assert_not_called()
        mock_api.get_qualifying_results.assert_not_called()

        _, kwargs = callback.message.edit_text.call_args
        markup = kwargs["reply_markup"]
        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]

        self.assertNotIn("Результаты гонки", button_texts)
        self.assertNotIn("Результаты квалификации", button_texts)
        self.assertEqual(button_texts, ["Назад"])

    @patch("main.db")
    @patch("main.api_client")
    async def test_get_race_details_cached_in_db(self, mock_api, mock_db):
        mock_cache = AsyncMock()
        mock_cache.get = AsyncMock(side_effect=[
            # First call for results_2026_5
            {"MRData": {"RaceTable": {"Races": [{"Results": [{"position": "1"}]}]}}},
            # Second call for qualifying_2026_5
            {"MRData": {"RaceTable": {"Races": [{"QualifyingResults": [{"position": "1"}]}]}}},
        ])
        mock_db.cache = mock_cache

        mock_api.get_race_data = AsyncMock(return_value={
            "MRData": {
                "RaceTable": {
                    "Races": [{
                        "raceName": "Miami Grand Prix",
                        "date": "2099-05-03",  # Even if session dates are future, DB cache hit shows buttons
                        "time": "20:00:00Z",
                        "Circuit": {
                            "circuitName": "Miami International Autodrome",
                            "url": "http://circuit.com",
                            "Location": {"locality": "Miami", "country": "USA"},
                        },
                        "url": "http://race.com",
                    }]
                }
            }
        })

        callback = MagicMock()
        callback.answer = AsyncMock()
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()

        callback_data = main.RaceCallback(round=5)
        await main.get_race_details(callback, callback_data)

        # API calls skipped because results were in DB cache
        mock_api.get_race_results.assert_not_called()
        mock_api.get_qualifying_results.assert_not_called()

        _, kwargs = callback.message.edit_text.call_args
        markup = kwargs["reply_markup"]
        button_texts = [btn.text for row in markup.inline_keyboard for btn in row]

        self.assertIn("Результаты гонки", button_texts)
        self.assertIn("Результаты квалификации", button_texts)


if __name__ == "__main__":
    unittest.main()
