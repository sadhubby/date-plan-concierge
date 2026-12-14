"""Command-line entry points for syncing and querying spot listings."""

import argparse
import asyncio
import os
import sqlite3
import sys
from collections.abc import Sequence
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from . import settings

from .benchmarks import run_benchmarks
from .csv_source import load_spots as load_spots_from_csv
from .google_sheets import load_spots_from_sheet
from .repository import load_spots as load_spots_from_database
from .repository import replace_spots

DEFAULT_DATABASE = Path("data/spots.sqlite3")
DEFAULT_ENV_FILE = Path(".env")


def load_env_file(path: Path = DEFAULT_ENV_FILE) -> None:
    """Load ``KEY=value`` settings from a local env file into ``os.environ``.

    Variables already set in the environment win, and a missing file is ignored.
    """
    load_dotenv(path, override=False)


_today_in_manila = settings.today_in_manila


def _add_today_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=_today_in_manila(),
        help="override today's date in YYYY-MM-DD format (default: Asia/Manila)",
    )


def _run_csv_command(arguments: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Run benchmark checks against a CSV export of the Spot tab."
    )
    parser.add_argument("csv_file", type=Path, help="CSV export of the Spot sheet")
    _add_today_argument(parser)
    args = parser.parse_args(arguments)

    spots = load_spots_from_csv(args.csv_file)
    run_benchmarks(spots, args.today)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sync Google Sheets listings to SQLite and run benchmark checks."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    sync_parser = commands.add_parser(
        "sync", help="read the Spot tab and atomically replace the SQLite snapshot"
    )
    sync_parser.add_argument(
        "--spreadsheet-id",
        default=os.environ.get("SPOTS_SPREADSHEET_ID"),
        help="Google spreadsheet ID (or set SPOTS_SPREADSHEET_ID)",
    )
    sync_parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"SQLite database path (default: {DEFAULT_DATABASE})",
    )
    sync_parser.add_argument(
        "--to",
        choices=("sqlite", "upstash"),
        default="sqlite",
        help="where to write the snapshot (upstash needs UPSTASH_REDIS_REST_URL "
        "and UPSTASH_REDIS_REST_TOKEN)",
    )

    benchmark_parser = commands.add_parser(
        "benchmarks", help="run the benchmark checks from the SQLite snapshot"
    )
    benchmark_parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"SQLite database path (default: {DEFAULT_DATABASE})",
    )
    _add_today_argument(benchmark_parser)

    bot_parser = commands.add_parser(
        "bot", help="run the Telegram bot (token from TELEGRAM_BOT_TOKEN)"
    )
    bot_parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"SQLite database path (default: {DEFAULT_DATABASE})",
    )

    chat_parser = commands.add_parser(
        "chat", help="try typed chat in the terminal (needs GEMINI_API_KEY)"
    )
    chat_parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"SQLite database path (default: {DEFAULT_DATABASE})",
    )
    webhook_parser = commands.add_parser(
        "webhook",
        help="point Telegram at the hosted bot, or back to local polling",
    )
    webhook_actions = webhook_parser.add_subparsers(dest="action", required=True)
    set_parser = webhook_actions.add_parser(
        "set", help="send updates to URL (needs TELEGRAM_WEBHOOK_SECRET)"
    )
    set_parser.add_argument("url", help="https URL of the hosted bot")
    webhook_actions.add_parser("delete", help="stop the webhook to run `bot` locally")
    webhook_actions.add_parser("info", help="show where Telegram sends updates")
    return parser


def _build_chat(key: str):
    from . import chat_service

    gemini = settings.gemini_settings({**os.environ, "GEMINI_API_KEY": key})
    return chat_service.build_chat_service(
        gemini.api_key, gemini.model, gemini.per_minute, gemini.per_day, _today_in_manila
    )


def _sync(args: argparse.Namespace) -> None:
    if not args.spreadsheet_id:
        raise ValueError("Provide --spreadsheet-id or set SPOTS_SPREADSHEET_ID")
    if args.to == "upstash":
        from .cloud_store import UpstashSpotSource
        from .upstash import StoreUnavailable, UpstashClient

        client = UpstashClient.from_env()
        if client is None:
            raise ValueError(
                "Set UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN to sync to Upstash."
            )
        # Read the whole sheet before writing, so a failed read changes nothing.
        spots = load_spots_from_sheet(args.spreadsheet_id)
        try:
            UpstashSpotSource(client).save(spots, datetime.now(timezone.utc))
        except StoreUnavailable as error:
            raise RuntimeError(f"Upstash unavailable ({error})") from None
        print(f"Synced {len(spots)} listings to Upstash")
        return
    spots = load_spots_from_sheet(args.spreadsheet_id)
    replace_spots(args.database, spots)
    print(f"Synced {len(spots)} listings to {args.database}")


async def _webhook_call(token: str, args: argparse.Namespace, secret: str | None) -> str:
    from telegram import Bot

    async with Bot(token) as bot:
        if args.action == "set":
            await bot.set_webhook(
                args.url,
                secret_token=secret,
                allowed_updates=["message", "callback_query"],
            )
            return f"Webhook set to {args.url}"
        if args.action == "delete":
            await bot.delete_webhook()
            return "Webhook removed; you can run the bot locally again."
        info = await bot.get_webhook_info()
        return "\n".join(
            (
                f"URL: {info.url or '(none: local polling)'}",
                f"Pending updates: {info.pending_update_count}",
                f"Last error: {info.last_error_message or '(none)'}",
            )
        )


def _webhook(args: argparse.Namespace) -> None:
    from telegram.error import TelegramError

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("Set TELEGRAM_BOT_TOKEN to the token from @BotFather.")
    secret = None
    if args.action == "set":
        secret = settings.webhook_secret()
        if secret is None:
            raise ValueError(
                "Set TELEGRAM_WEBHOOK_SECRET (the same value as on Vercel) first."
            )
        if not args.url.startswith("https://"):
            raise ValueError("The webhook URL must start with https://")
    try:
        message = asyncio.run(_webhook_call(token, args, secret))
    except TelegramError as error:
        raise RuntimeError(f"Telegram request failed: {type(error).__name__}") from None
    print(message)


def _run_chat_repl(database: Path) -> None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError("Set GEMINI_API_KEY to use the chat command.")
    service = _build_chat(key)
    from .bot_text import UNAVAILABLE_TEXT, plain_text

    with asyncio.Runner() as runner:
        while True:
            try:
                line = input("> ")
            except (EOFError, KeyboardInterrupt):
                return
            if not line.strip():
                continue
            try:
                spots = load_spots_from_database(database)
            except (OSError, sqlite3.Error, ValueError):
                print(UNAVAILABLE_TEXT)
                print()
                continue
            try:
                screen = runner.run(
                    service.reply(0, line, spots, _today_in_manila())
                )
            except KeyboardInterrupt:
                return
            print(plain_text(screen.text))
            print()


def main(argv: Sequence[str] | None = None) -> int:
    """Run a CSV benchmark, Sheets sync, or SQLite-backed benchmark command."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] not in {"sync", "benchmarks", "bot", "chat", "webhook", "-h", "--help"}:
        try:
            return _run_csv_command(arguments)
        except (OSError, ValueError, sqlite3.Error, RuntimeError) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 2
        except EOFError:
            print(
                "Error: budget basis input ended before the checks completed.",
                file=sys.stderr,
            )
            return 2

    parser = _build_parser()
    args = parser.parse_args(arguments)
    try:
        if args.command == "sync":
            _sync(args)
            return 0

        if args.command == "webhook":
            _webhook(args)
            return 0

        if args.command == "bot":
            token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
            if not token:
                raise ValueError("Set TELEGRAM_BOT_TOKEN to the token from @BotFather.")
            from . import telegram_bot

            key = os.environ.get("GEMINI_API_KEY", "").strip()
            if key:
                service = _build_chat(key)
                telegram_bot.run(
                    token,
                    args.database,
                    _today_in_manila,
                    chat=service,
                    secrets=(key,),
                )
            else:
                print(
                    "Note: GEMINI_API_KEY is not set, so typed messages will "
                    "point to /find.",
                    file=sys.stderr,
                )
                telegram_bot.run(token, args.database, _today_in_manila)
            return 0

        if args.command == "chat":
            _run_chat_repl(args.database)
            return 0

        spots = load_spots_from_database(args.database)
        run_benchmarks(spots, args.today)
    except (OSError, ValueError, sqlite3.Error, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    except EOFError:
        print("Error: budget basis input ended before the checks completed.", file=sys.stderr)
        return 2
    return 0
