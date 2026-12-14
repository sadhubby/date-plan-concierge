"""Telegram adapter: wires the pure button conversation to python-telegram-bot.

The conversation lives in ``bot_flow``; this module only translates between
Telegram updates and screens, and reads the SQLite snapshot on every update so
a fresh sync is picked up without restarting the bot. Messages are Telegram HTML.
"""

import logging
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, InvalidToken, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    Defaults,
    MessageHandler,
    filters,
)

from . import repository
from .bot_flow import NEW_SEARCH, Screen, handle_tap, start_screen
from .bot_text import AI_DOWN_TEXT, FALLBACK_TEXT, HELP_TEXT, UNAVAILABLE_TEXT
from .chat_service import ChatService
from .models import Spot

logger = logging.getLogger(__name__)


def spot_loader(database: Path) -> Callable[[], list[Spot]]:
    """Return a loader that fails without creating the database when missing."""

    def load() -> list[Spot]:
        if not database.exists():
            raise FileNotFoundError(str(database))
        return repository.load_spots(database)

    return load


def load_screen(
    build: Callable[[list[Spot]], Screen],
    load_spots: Callable[[], list[Spot]],
) -> Screen:
    """Build a screen from the snapshot, or an unavailable notice if unreadable."""
    try:
        spots = load_spots()
    except (OSError, sqlite3.Error, ValueError):
        logger.exception("Could not load the spot snapshot")
        return Screen(UNAVAILABLE_TEXT, ())
    return build(spots)


def to_markup(screen: Screen) -> InlineKeyboardMarkup | None:
    """Convert a screen's button rows to an inline keyboard, or None if empty."""
    if not screen.buttons:
        return None
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(b.label, callback_data=b.data) for b in row]
            for row in screen.buttons
        ]
    )


class BotHandlers:
    """Telegram handlers that read spots and today's date on every update."""

    def __init__(
        self,
        load_spots: Callable[[], list[Spot]],
        today_fn: Callable[[], date],
        chat: ChatService | None = None,
    ) -> None:
        self._load_spots = load_spots
        self._today_fn = today_fn
        self._chat = chat

    def _forget(self, update: Update) -> None:
        if self._chat is None:
            return
        try:
            self._chat.forget(update.effective_chat.id)
        except Exception as exc:
            # Clearing typed memory must never stop /start or New search.
            logger.warning("Could not clear typed chat: %s", type(exc).__name__)

    def _screen(self, build: Callable[[list[Spot], date], Screen]) -> Screen:
        return load_screen(
            lambda spots: build(spots, self._today_fn()), self._load_spots
        )

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /start and /find by showing the first question."""
        self._forget(update)
        screen = self._screen(start_screen)
        await update.message.reply_text(screen.text, reply_markup=to_markup(screen))

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /help."""
        await update.message.reply_text(HELP_TEXT)

    async def tap(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle a button tap by editing the message in place."""
        query = update.callback_query
        try:
            await query.answer()
        except BadRequest as error:
            logger.warning("Could not answer a button tap: %s", error)
        data = query.data
        if data == NEW_SEARCH:
            self._forget(update)
        screen = self._screen(lambda spots, today: handle_tap(data, spots, today))
        try:
            await query.edit_message_text(screen.text, reply_markup=to_markup(screen))
        except BadRequest as error:
            if "not modified" not in str(error).lower():
                raise

    async def text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Answer free text with the chat service, or point to the buttons."""
        if self._chat is None:
            await update.message.reply_text(FALLBACK_TEXT)
            return
        try:
            spots = self._load_spots()
        except (OSError, sqlite3.Error, ValueError):
            logger.exception("Could not load the spot snapshot")
            await update.message.reply_text(UNAVAILABLE_TEXT, reply_markup=None)
            return
        try:
            screen = await self._chat.reply(
                update.effective_chat.id, update.message.text, spots, self._today_fn()
            )
        except Exception:
            logger.exception("Typed chat failed unexpectedly")
            await update.message.reply_text(AI_DOWN_TEXT, reply_markup=None)
            return
        await update.message.reply_text(screen.text, reply_markup=to_markup(screen))


async def _log_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled error while processing an update", exc_info=context.error)


_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class _RedactingFormatter(logging.Formatter):
    """Formatter that removes secrets from the formatted text."""

    def __init__(self, *secrets: str) -> None:
        super().__init__(_LOG_FORMAT)
        self._secrets = [secret for secret in secrets if secret]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, "[redacted]")
        return text


def configure_logging(*secrets: str) -> None:
    """Log at INFO, keeping every secret out of every line, tracebacks included.

    httpx stays at WARNING because its INFO lines include the token, and the
    root handlers redact the secrets from anything else that mentions them.
    """
    logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(_RedactingFormatter(*secrets))


def build_application(
    token: str,
    load_spots: Callable[[], list[Spot]],
    today_fn: Callable[[], date],
    chat: ChatService | None = None,
    *,
    block_text: bool = False,
    updater: bool = True,
) -> Application:
    """Build the bot application without contacting Telegram.

    ``block_text=True`` makes typed replies finish before the update is done,
    which a webhook needs: the platform may freeze the process once the HTTP
    response is sent. ``updater=False`` drops polling support for webhooks.
    """
    handlers = BotHandlers(load_spots, today_fn, chat)
    # Every screen is Telegram HTML (see bot_text).
    builder = ApplicationBuilder().token(token).defaults(Defaults(parse_mode=ParseMode.HTML))
    if not updater:
        builder = builder.updater(None)
    app = builder.build()
    # Edited messages have no ``update.message``; only new messages get replies.
    new_message = filters.UpdateType.MESSAGE
    app.add_handler(
        CommandHandler(["start", "find"], handlers.start, filters=new_message)
    )
    app.add_handler(CommandHandler("help", handlers.help, filters=new_message))
    app.add_handler(CallbackQueryHandler(handlers.tap))
    # Typed replies wait on Gemini, so they must not hold up buttons and
    # commands; ChatService serialises messages within one chat.
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & new_message,
            handlers.text,
            block=block_text,
        )
    )
    app.add_error_handler(_log_error)
    return app


def run(
    token: str,
    database: Path,
    today_fn: Callable[[], date],
    chat: ChatService | None = None,
    secrets: tuple[str, ...] = (),
) -> None:
    """Configure logging and poll Telegram until interrupted.

    Startup failures become a ``RuntimeError`` whose message never includes
    the token or Telegram's error text.
    """
    configure_logging(token, *secrets)
    app = build_application(token, spot_loader(database), today_fn, chat)
    try:
        app.run_polling()
    except InvalidToken:
        raise RuntimeError(
            "Telegram rejected TELEGRAM_BOT_TOKEN; check the token from @BotFather."
        ) from None
    except TelegramError as error:
        raise RuntimeError(
            f"Could not start the Telegram bot: {type(error).__name__}"
        ) from None
