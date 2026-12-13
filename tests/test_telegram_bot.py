"""Tests for the Telegram adapter; no network calls are made."""

import logging
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock

from telegram.error import BadRequest
from telegram.ext import CommandHandler

from date_plan_concierge.bot_flow import Button, Screen, handle_tap, start_screen
from date_plan_concierge.bot_text import FALLBACK_TEXT, HELP_TEXT, UNAVAILABLE_TEXT
from date_plan_concierge.repository import replace_spots
from date_plan_concierge.telegram_bot import (
    BotHandlers,
    build_application,
    configure_logging,
    spot_loader,
    to_markup,
)
from tests.factories import make_spot

TODAY = date(2026, 12, 10)
SPOTS = [make_spot(name="Kape Co", category="Cafe", area="BGC")]


def flat(markup):
    return [[(b.text, b.callback_data) for b in row] for row in markup.inline_keyboard]


def make_update():
    update = MagicMock()
    update.message.reply_text = AsyncMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    return update


def make_handlers(spots=SPOTS):
    return BotHandlers(lambda: spots, lambda: TODAY)


class MarkupAndLoaderTests(unittest.TestCase):
    def test_to_markup_preserves_rows_labels_and_data(self):
        screen = Screen("t", ((Button("A", "a"), Button("B", "b")), (Button("C", "c"),)))
        self.assertEqual(flat(to_markup(screen)), [[("A", "a"), ("B", "b")], [("C", "c")]])
        self.assertIsNone(to_markup(Screen("t", ())))

    def test_spot_loader_does_not_create_missing_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.sqlite3"
            with self.assertRaises(FileNotFoundError):
                spot_loader(path)()
            self.assertFalse(path.exists())

    def test_spot_loader_reads_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spots.sqlite3"
            replace_spots(path, SPOTS)
            self.assertEqual(spot_loader(path)(), SPOTS)

    def test_configure_logging_silences_httpx(self):
        root = logging.getLogger()
        httpx_logger = logging.getLogger("httpx")
        saved = (root.handlers[:], root.level, httpx_logger.level)
        try:
            configure_logging()
            self.assertGreaterEqual(httpx_logger.getEffectiveLevel(), logging.WARNING)
        finally:
            root.handlers[:] = saved[0]
            root.setLevel(saved[1])
            httpx_logger.setLevel(saved[2])

    def test_build_application_registers_commands(self):
        app = build_application("123456:TEST", Path("x.sqlite3"), lambda: TODAY)
        commands = set()
        for handler in app.handlers[0]:
            if isinstance(handler, CommandHandler):
                commands |= set(handler.commands)
        self.assertEqual(commands, {"start", "find", "help"})


class HandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_replies_with_start_screen(self):
        update = make_update()
        await make_handlers().start(update, MagicMock())
        screen = start_screen(SPOTS, TODAY)
        update.message.reply_text.assert_awaited_once()
        args, kwargs = update.message.reply_text.await_args
        self.assertEqual(args, (screen.text,))
        self.assertEqual(flat(kwargs["reply_markup"]), flat(to_markup(screen)))

    async def test_help_replies_with_help_text(self):
        update = make_update()
        await make_handlers().help(update, MagicMock())
        update.message.reply_text.assert_awaited_once_with(HELP_TEXT)

    async def test_text_message_gets_fallback(self):
        update = make_update()
        await make_handlers().text(update, MagicMock())
        update.message.reply_text.assert_awaited_once_with(FALLBACK_TEXT)

    async def test_tap_answers_and_edits_message(self):
        data = next(
            b.data
            for row in start_screen(SPOTS, TODAY).buttons
            for b in row
            if b.label == "Cafe"
        )
        update = make_update()
        update.callback_query.data = data
        await make_handlers().tap(update, MagicMock())
        screen = handle_tap(data, SPOTS, TODAY)
        update.callback_query.answer.assert_awaited_once()
        update.callback_query.edit_message_text.assert_awaited_once()
        args, kwargs = update.callback_query.edit_message_text.await_args
        self.assertEqual(args, (screen.text,))
        self.assertEqual(flat(kwargs["reply_markup"]), flat(to_markup(screen)))

    async def test_tap_ignores_message_not_modified(self):
        update = make_update()
        update.callback_query.data = "1.new"
        edit = update.callback_query.edit_message_text
        edit.side_effect = BadRequest(
            "Message is not modified: specified new message content and "
            "reply markup are exactly the same"
        )
        await make_handlers().tap(update, MagicMock())
        edit.side_effect = BadRequest("Chat not found")
        with self.assertRaises(BadRequest):
            await make_handlers().tap(update, MagicMock())

    async def test_spots_and_today_are_read_on_every_update(self):
        load_spots = Mock(return_value=SPOTS)
        today_fn = Mock(return_value=TODAY)
        handlers = BotHandlers(load_spots, today_fn)
        update = make_update()
        await handlers.start(update, MagicMock())
        await handlers.start(update, MagicMock())
        self.assertEqual(load_spots.call_count, 2)
        self.assertEqual(today_fn.call_count, 2)

    async def test_unavailable_snapshot_replies_and_logs(self):
        handlers = BotHandlers(
            Mock(side_effect=FileNotFoundError("data/spots.sqlite3")), lambda: TODAY
        )
        update = make_update()
        with self.assertLogs("date_plan_concierge.telegram_bot", "ERROR"):
            await handlers.start(update, MagicMock())
        update.message.reply_text.assert_awaited_once_with(
            UNAVAILABLE_TEXT, reply_markup=None
        )


if __name__ == "__main__":
    unittest.main()
