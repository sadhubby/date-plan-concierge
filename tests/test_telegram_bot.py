"""Tests for the Telegram adapter; no network calls are made."""

import asyncio
import logging
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from telegram import Bot, Chat, Message, MessageEntity, Update
from telegram.error import BadRequest, InvalidToken
from telegram.ext import CommandHandler

from date_plan_concierge.bot_flow import (
    NEW_SEARCH,
    Button,
    Screen,
    handle_tap,
    start_screen,
)
from date_plan_concierge.bot_text import AI_DOWN_TEXT, FALLBACK_TEXT, HELP_TEXT, UNAVAILABLE_TEXT
from date_plan_concierge.repository import replace_spots
from date_plan_concierge.telegram_bot import (
    BotHandlers,
    _log_error,
    build_application,
    configure_logging,
    load_screen,
    run,
    spot_loader,
    to_markup,
)
from tests.factories import make_spot

TODAY = date(2026, 12, 10)
TOKEN = "123456:SECRET-TEST-TOKEN"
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


def make_message(text):
    entities = [MessageEntity(MessageEntity.BOT_COMMAND, 0, len(text.split()[0]))]
    message = Message(
        message_id=1,
        date=datetime(2026, 12, 10, tzinfo=timezone.utc),
        chat=Chat(id=1, type=Chat.PRIVATE),
        text=text,
        entities=entities if text.startswith("/") else None,
    )
    message.set_bot(Mock(username="date_spots_bot"))
    return message


class RestoreLogging(unittest.TestCase):
    """Restore the root and httpx logger state that ``configure_logging`` changes."""

    def setUp(self):
        root = logging.getLogger()
        httpx_logger = logging.getLogger("httpx")
        httpx2_logger = logging.getLogger("httpx2")
        saved = (root.handlers[:], root.level, httpx_logger.level, httpx2_logger.level)
        formatters = [(handler, handler.formatter) for handler in root.handlers]

        def restore():
            root.handlers[:] = saved[0]
            root.setLevel(saved[1])
            httpx_logger.setLevel(saved[2])
            httpx2_logger.setLevel(saved[3])
            for handler, formatter in formatters:
                handler.setFormatter(formatter)

        self.addCleanup(restore)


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

    def test_application_defaults_to_html(self):
        from telegram.constants import ParseMode

        app = build_application("123456:TEST", lambda: SPOTS, lambda: TODAY)
        self.assertEqual(app.bot.defaults.parse_mode, ParseMode.HTML)

    def test_build_application_registers_commands(self):
        app = build_application("123456:TEST", lambda: SPOTS, lambda: TODAY)
        commands = set()
        for handler in app.handlers[0]:
            if isinstance(handler, CommandHandler):
                commands |= set(handler.commands)
        self.assertEqual(commands, {"start", "find", "help"})

    def test_text_handler_does_not_block_other_updates(self):
        app = build_application("123456:TEST", lambda: SPOTS, lambda: TODAY)
        blocking = {type(h).__name__: h.block for h in app.handlers[0]}
        self.assertFalse(blocking["MessageHandler"])
        self.assertTrue(blocking["CommandHandler"])
        self.assertTrue(blocking["CallbackQueryHandler"])

    def test_build_application_blocking_text_handler(self):
        def text_block(app):
            return next(
                h.block for h in app.handlers[0] if type(h).__name__ == "MessageHandler"
            )

        default = build_application("123456:TEST", lambda: SPOTS, lambda: TODAY)
        self.assertIs(text_block(default), False)
        self.assertIsNotNone(default.updater)
        webhook = build_application(
            "123456:TEST", lambda: SPOTS, lambda: TODAY, block_text=True, updater=False
        )
        self.assertIs(text_block(webhook), True)
        self.assertIsNone(webhook.updater)

    def test_handlers_ignore_edited_messages(self):
        app = build_application("123456:TEST", lambda: SPOTS, lambda: TODAY)
        handlers = app.handlers[0]
        for text in ("/start", "/find", "/help", "hello"):
            with self.subTest(text=text):
                new = Update(update_id=1, message=make_message(text))
                edited = Update(update_id=2, edited_message=make_message(text))
                self.assertTrue(any(h.check_update(new) for h in handlers))
                self.assertFalse(any(h.check_update(edited) for h in handlers))

    def test_load_screen_lets_build_errors_propagate(self):
        def build(spots):
            raise ValueError("bug in build")

        with self.assertRaises(ValueError):
            load_screen(build, lambda: SPOTS)


class LoggingAndStartupTests(RestoreLogging):
    def test_configure_logging_silences_httpx(self):
        configure_logging(TOKEN)
        self.assertGreaterEqual(
            logging.getLogger("httpx").getEffectiveLevel(), logging.WARNING
        )

    def test_configure_logging_redacts_every_secret(self):
        logging.getLogger().handlers[:] = []
        configure_logging("TOKEN", "GEMKEY", "")
        record = logging.LogRecord(
            "x", logging.ERROR, __file__, 1, "a TOKEN and GEMKEY here", None, None
        )
        handlers = logging.getLogger().handlers
        self.assertTrue(handlers)
        for handler in handlers:
            text = handler.format(record)
            self.assertNotIn("TOKEN", text)
            self.assertNotIn("GEMKEY", text)
        self.assertGreaterEqual(
            logging.getLogger("httpx2").getEffectiveLevel(), logging.WARNING
        )

    def test_configure_logging_redacts_token_including_tracebacks(self):
        logging.getLogger().handlers[:] = []
        configure_logging(TOKEN)
        try:
            raise InvalidToken(f"The token `{TOKEN}` was rejected by the server.")
        except InvalidToken:
            exc_info = sys.exc_info()
        record = logging.LogRecord(
            "telegram.ext.Application", logging.ERROR, __file__, 1,
            "Bot %s failed", (TOKEN,), exc_info,
        )
        handlers = logging.getLogger().handlers
        self.assertTrue(handlers)
        for handler in handlers:
            text = handler.format(record)
            self.assertNotIn(TOKEN, text)
            self.assertIn("[redacted]", text)
            self.assertIn("InvalidToken", text)

    def test_rejected_token_raises_clean_error_without_token(self):
        self.addCleanup(asyncio.set_event_loop, None)
        rejected = InvalidToken(f"The token `{TOKEN}` was rejected by the server.")
        with patch.object(Bot, "get_me", AsyncMock(side_effect=rejected)), \
             self.assertLogs(level="DEBUG") as logs:
            with self.assertRaises(RuntimeError) as raised:
                run(TOKEN, Path("x.sqlite3"), lambda: TODAY)
        self.assertEqual(
            str(raised.exception),
            "Telegram rejected TELEGRAM_BOT_TOKEN; check the token from @BotFather.",
        )
        self.assertIsNone(raised.exception.__cause__)
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertNotIn(TOKEN, "\n".join(logs.output))
        self.assertIn("[redacted]", "\n".join(logs.output))

    def test_other_startup_error_hides_its_message(self):
        self.addCleanup(asyncio.set_event_loop, None)
        failure = BadRequest(f"Something about {TOKEN}")
        with patch.object(Bot, "get_me", AsyncMock(side_effect=failure)), \
             self.assertLogs(level="DEBUG") as logs:
            with self.assertRaises(RuntimeError) as raised:
                run(TOKEN, Path("x.sqlite3"), lambda: TODAY)
        self.assertEqual(
            str(raised.exception), "Could not start the Telegram bot: BadRequest"
        )
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertNotIn(TOKEN, "\n".join(logs.output))

    async def _error_handler_logs(self, update, error):
        context = MagicMock()
        context.error = error
        with self.assertLogs("date_plan_concierge.telegram_bot", "ERROR") as logs:
            await _log_error(update, context)
        return logs

    def test_error_handler_logs_exception_without_update_contents(self):
        class PrivateUpdate:
            def __repr__(self):
                return "PRIVATE-USER-TEXT"

            __str__ = __repr__

        try:
            raise KeyError("boom")
        except KeyError as caught:
            error = caught
        logs = asyncio.run(self._error_handler_logs(PrivateUpdate(), error))
        output = "\n".join(logs.output)
        self.assertIs(logs.records[0].exc_info[1], error)
        self.assertIn("KeyError: 'boom'", output)
        self.assertNotIn("PRIVATE-USER-TEXT", output)


def make_chat():
    chat = Mock()
    chat.reply = AsyncMock(
        return_value=Screen("typed reply", ((Button("New search", NEW_SEARCH),),))
    )
    chat.forget = Mock()
    return chat


class TypedChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_uses_chat_service_when_configured(self):
        chat = make_chat()
        update = make_update()
        update.effective_chat.id = 42
        update.message.text = "cheap cafe"
        await BotHandlers(lambda: SPOTS, lambda: TODAY, chat).text(update, MagicMock())
        chat.reply.assert_awaited_once_with(42, "cheap cafe", SPOTS, TODAY)
        args, kwargs = update.message.reply_text.await_args
        self.assertEqual(args, ("typed reply",))
        self.assertEqual(
            flat(kwargs["reply_markup"]), [[("New search", NEW_SEARCH)]]
        )

    async def test_text_replies_ai_down_when_chat_raises(self):
        chat = make_chat()
        chat.reply.side_effect = RuntimeError("boom")
        update = make_update()
        update.effective_chat.id = 42
        update.message.text = "secret words"
        with self.assertLogs("date_plan_concierge.telegram_bot", "ERROR") as logs:
            await BotHandlers(lambda: SPOTS, lambda: TODAY, chat).text(
                update, MagicMock()
            )
        update.message.reply_text.assert_awaited_once_with(
            AI_DOWN_TEXT, reply_markup=None
        )
        self.assertNotIn("secret words", logs.output[0])

    async def test_text_without_chat_keeps_fallback(self):
        update = make_update()
        await make_handlers().text(update, MagicMock())
        update.message.reply_text.assert_awaited_once_with(FALLBACK_TEXT)

    async def test_text_with_unavailable_snapshot_skips_chat(self):
        chat = make_chat()
        handlers = BotHandlers(
            Mock(side_effect=FileNotFoundError("x")), lambda: TODAY, chat
        )
        update = make_update()
        update.effective_chat.id = 42
        with self.assertLogs("date_plan_concierge.telegram_bot", "ERROR"):
            await handlers.text(update, MagicMock())
        args, _ = update.message.reply_text.await_args
        self.assertEqual(args, (UNAVAILABLE_TEXT,))
        chat.reply.assert_not_awaited()

    async def test_start_and_new_search_tap_forget_typed_chat(self):
        chat = make_chat()
        handlers = BotHandlers(lambda: SPOTS, lambda: TODAY, chat)
        update = make_update()
        update.effective_chat.id = 42
        await handlers.start(update, MagicMock())
        chat.forget.assert_called_once_with(42)
        chat.forget.reset_mock()
        update.callback_query.data = NEW_SEARCH
        await handlers.tap(update, MagicMock())
        chat.forget.assert_called_once_with(42)
        chat.forget.reset_mock()
        update.callback_query.data = next(
            b.data
            for row in start_screen(SPOTS, TODAY).buttons
            for b in row
            if b.label == "Cafe"
        )
        await handlers.tap(update, MagicMock())
        chat.forget.assert_not_called()


class ForgetFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_replies_even_if_forget_fails(self):
        from date_plan_concierge.upstash import StoreUnavailable

        chat = make_chat()
        chat.forget.side_effect = StoreUnavailable("HTTP 500")
        update = make_update()
        update.effective_chat.id = 42
        with self.assertLogs("date_plan_concierge.telegram_bot", "WARNING"):
            await BotHandlers(lambda: SPOTS, lambda: TODAY, chat).start(
                update, MagicMock()
            )
        args, _ = update.message.reply_text.await_args
        self.assertEqual(args, (start_screen(SPOTS, TODAY).text,))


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

    async def test_tap_edits_even_when_query_is_too_old(self):
        update = make_update()
        update.callback_query.data = "1.new"
        update.callback_query.answer.side_effect = BadRequest(
            "Query is too old and response timeout expired or query id is invalid"
        )
        with self.assertLogs("date_plan_concierge.telegram_bot", "WARNING"):
            await make_handlers().tap(update, MagicMock())
        screen = start_screen(SPOTS, TODAY)
        update.callback_query.edit_message_text.assert_awaited_once()
        args, _ = update.callback_query.edit_message_text.await_args
        self.assertEqual(args, (screen.text,))

    async def test_tap_with_unavailable_snapshot_answers_edits_and_logs(self):
        handlers = BotHandlers(
            Mock(side_effect=FileNotFoundError("data/spots.sqlite3")), lambda: TODAY
        )
        update = make_update()
        update.callback_query.data = "1.new"
        with self.assertLogs("date_plan_concierge.telegram_bot", "ERROR"):
            await handlers.tap(update, MagicMock())
        update.callback_query.answer.assert_awaited_once()
        update.callback_query.edit_message_text.assert_awaited_once_with(
            UNAVAILABLE_TEXT, reply_markup=None
        )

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
