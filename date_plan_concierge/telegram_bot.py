"""Telegram adapter: wires the pure button conversation to python-telegram-bot.

The conversation lives in ``bot_flow``; this module only translates between
Telegram updates and screens, and reads the SQLite snapshot on every update so
a fresh sync is picked up without restarting the bot. Messages are plain text.
"""

import logging
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import repository
from .bot_flow import Screen, handle_tap, start_screen
from .bot_text import FALLBACK_TEXT, HELP_TEXT, UNAVAILABLE_TEXT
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
        return build(load_spots())
    except (OSError, sqlite3.Error, ValueError):
        logger.exception("Could not load the spot snapshot")
        return Screen(UNAVAILABLE_TEXT, ())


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
    ) -> None:
        self._load_spots = load_spots
        self._today_fn = today_fn

    def _screen(self, build: Callable[[list[Spot], date], Screen]) -> Screen:
        return load_screen(
            lambda spots: build(spots, self._today_fn()), self._load_spots
        )

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /start and /find by showing the first question."""
        screen = self._screen(start_screen)
        await update.message.reply_text(screen.text, reply_markup=to_markup(screen))

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /help."""
        await update.message.reply_text(HELP_TEXT)

    async def tap(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle a button tap by editing the message in place."""
        query = update.callback_query
        await query.answer()
        data = query.data
        screen = self._screen(lambda spots, today: handle_tap(data, spots, today))
        try:
            await query.edit_message_text(screen.text, reply_markup=to_markup(screen))
        except BadRequest as error:
            if "not modified" not in str(error).lower():
                raise

    async def text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle free text by pointing the user at the buttons."""
        await update.message.reply_text(FALLBACK_TEXT)


async def _log_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled error while processing an update", exc_info=context.error)


def configure_logging() -> None:
    """Log at INFO, but keep httpx quiet: its INFO lines include the token."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def build_application(
    token: str, database: Path, today_fn: Callable[[], date]
) -> Application:
    """Build the bot application without contacting Telegram."""
    handlers = BotHandlers(spot_loader(database), today_fn)
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler(["start", "find"], handlers.start))
    app.add_handler(CommandHandler("help", handlers.help))
    app.add_handler(CallbackQueryHandler(handlers.tap))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.text))
    app.add_error_handler(_log_error)
    return app


def run(token: str, database: Path, today_fn: Callable[[], date]) -> None:
    """Configure logging and poll Telegram until interrupted."""
    configure_logging()
    build_application(token, database, today_fn).run_polling()
