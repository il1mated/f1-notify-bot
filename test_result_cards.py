from datetime import datetime
from io import BytesIO
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

import main


class ResultCardsTest(unittest.IsolatedAsyncioTestCase):
    async def test_notification_photo_changes_with_saved_subscription(self):
        call = AsyncMock()
        call.from_user.id = 123
        state = {"is_subscribed": False}

        async def set_subscription(user_id, enabled):
            self.assertEqual(user_id, 123)
            state["is_subscribed"] = enabled
            return enabled

        with (
            patch.object(main.db, "get_user", side_effect=lambda _: state.copy()),
            patch.object(main.db, "set_subscription", side_effect=set_subscription),
        ):
            await main.user_notifications(call)
            await main.subscribe(call)
            await main.unsubscribe(call)

        updates = [entry.kwargs for entry in call.message.edit_media.await_args_list]
        self.assertEqual(len(updates), 3)
        self.assertEqual(
            [update["reply_markup"].inline_keyboard[0][0].callback_data for update in updates],
            ["subscribe", "unsubscribe", "subscribe"],
        )
        images = [update["media"].media.data for update in updates]
        self.assertNotEqual(images[0], images[1])
        self.assertEqual(images[0], images[2])
        self.assertIn("<b>Подписаны</b>", updates[1]["media"].caption)

    async def test_start_sends_menu_photo_for_next_race(self):
        message = AsyncMock()
        message.from_user = None
        race = {
            "round": "6",
            "raceName": "Monaco Grand Prix",
            "date": "2099-06-07",
            "time": "13:00:00Z",
            "Circuit": {"circuitId": "monaco", "circuitName": "Circuit de Monaco"},
        }
        response = {"MRData": {"RaceTable": {"Races": [race]}}}
        with patch.object(main.api_client, "get_races_data", return_value=response):
            await main.cmd_start(message)
        message.answer_photo.assert_awaited_once()
        message.edit_media.assert_not_awaited()
        kwargs = message.answer_photo.call_args.kwargs
        self.assertIn("Ближайший этап", kwargs["caption"])
        self.assertEqual(
            [row[0].callback_data for row in kwargs["reply_markup"].inline_keyboard],
            ["races", "notifications", "help"],
        )

    async def test_results_buttons_attach_png_and_keep_caption(self):
        for qualifying in (False, True):
            with self.subTest(qualifying=qualifying):
                fields = {"Q1": "1:30.000", "Q2": "1:29.000", "Q3": "1:28.000"} if qualifying else {
                    "Time": {"time": "1:27:36.635"},
                }
                result = {
                    "position": "1",
                    "Driver": {"givenName": "Max", "familyName": "Verstappen"},
                    "Constructor": {"name": "Red Bull Racing"},
                    **fields,
                }
                key = "QualifyingResults" if qualifying else "Results"
                race = {"raceName": "Abu Dhabi Grand Prix", key: [result]}
                response = {"MRData": {"RaceTable": {"Races": [race]}}}
                call = AsyncMock()
                handler = main.get_qualifying_results_handler if qualifying else main.get_race_results_handler
                callback_type = main.QualiResultsCallback if qualifying else main.RaceResultsCallback
                endpoint = "get_qualifying_results" if qualifying else "get_race_results"
                with patch.object(main.api_client, endpoint, return_value=response):
                    await handler(call, callback_type(round=23))

                call.answer.assert_awaited_once()
                call.message.edit_media.assert_awaited_once()
                call.message.edit_text.assert_not_awaited()
                kwargs = call.message.edit_media.call_args.kwargs
                media = kwargs["media"]
                with Image.open(BytesIO(media.media.data)) as png:
                    png.load()
                    self.assertEqual(png.format, "PNG")
                    self.assertEqual(png.width, 960)
                self.assertIn("Max Verstappen", media.caption)
                self.assertIn("1:28.000" if qualifying else "1:27:36.635", media.caption)
                self.assertEqual(kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "race:23")

    async def test_back_from_photo_restores_text_for_circuit_without_outline(self):
        call = AsyncMock()
        call.message = main.types.Message(
            message_id=1,
            date=datetime.now(),
            chat=main.types.Chat(id=1, type="private"),
            photo=[main.types.PhotoSize(file_id="photo", file_unique_id="1", width=960, height=996)],
        )
        race = {
            "raceName": "Abu Dhabi Grand Prix",
            "date": "2026-12-06",
            "url": "https://example.com/race",
            "Circuit": {
                "circuitName": "Yas Marina",
                "url": "https://example.com/circuit",
                "Location": {"locality": "Abu Dhabi", "country": "UAE"},
            },
        }
        response = {"MRData": {"RaceTable": {"Races": [race]}}}
        with (
            patch.object(main.api_client, "get_race_data", return_value=response),
            patch.object(main, "check_race_results_available", return_value=True),
            patch.object(main, "check_quali_results_available", return_value=True),
            patch.object(main.types.Message, "answer", new_callable=AsyncMock) as answer,
            patch.object(main.types.Message, "delete", new_callable=AsyncMock) as delete,
        ):
            await main.get_race_details(call, main.RaceCallback(round=23))

        answer.assert_awaited_once()
        self.assertIn("Yas Marina", answer.call_args.args[0])
        delete.assert_awaited_once()

    async def test_race_details_attach_circuit_cover_with_navigation(self):
        call = AsyncMock()
        race = {
            "raceName": "Abu Dhabi Grand Prix",
            "season": "2026",
            "date": "2026-12-06",
            "time": "13:00:00Z",
            "url": "https://example.com/race",
            "Circuit": {
                "circuitId": "yas_marina",
                "circuitName": "Yas Marina Circuit",
                "url": "https://example.com/circuit",
                "Location": {"locality": "Abu Dhabi", "country": "UAE"},
            },
        }
        response = {"MRData": {"RaceTable": {"Races": [race]}}}
        with (
            patch.object(main.api_client, "get_race_data", return_value=response),
            patch.object(main, "check_race_results_available", return_value=True),
            patch.object(main, "check_quali_results_available", return_value=True),
        ):
            await main.get_race_details(call, main.RaceCallback(round=23))

        call.message.edit_media.assert_awaited_once()
        kwargs = call.message.edit_media.call_args.kwargs
        media = kwargs["media"]
        with Image.open(BytesIO(media.media.data)) as cover:
            cover.load()
            self.assertEqual(cover.size, (960, 720))
        self.assertIn("16:00 МСК", media.caption)
        buttons = [row[0].callback_data for row in kwargs["reply_markup"].inline_keyboard]
        self.assertEqual(buttons, ["race_res:23", "quali_res:23", "races"])
