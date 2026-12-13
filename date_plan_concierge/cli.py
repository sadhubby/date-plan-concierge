"""Command-line entry points for syncing and querying spot listings."""

import argparse
import asyncio
import os
import sqlite3
import sys
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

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


def _today_in_manila() -> date:
    return datetime.now(ZoneInfo("Asia/Manila")).date()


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
    return parser


def _positive_int_setting(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"{name} must be a positive whole number.")
    return int(raw)


def _build_chat(key: str):
    from . import chat_service

    model = (
        os.environ.get("GEMINI_MODEL", "").strip() or chat_service.DEFAULT_GEMINI_MODEL
    )
    per_minute = _positive_int_setting("GEMINI_MAX_PER_MINUTE", 10)
    per_day = _positive_int_setting("GEMINI_MAX_PER_DAY", 200)
    return chat_service.build_chat_service(
        key, model, per_minute, per_day, _today_in_manila
    )


def _run_chat_repl(database: Path) -> None:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError("Set GEMINI_API_KEY to use the chat command.")
    service = _build_chat(key)
    from .bot_text import UNAVAILABLE_TEXT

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
            print(screen.text)
            print()


def main(argv: Sequence[str] | None = None) -> int:
    """Run a CSV benchmark, Sheets sync, or SQLite-backed benchmark command."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] not in {"sync", "benchmarks", "bot", "chat", "-h", "--help"}:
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
            if not args.spreadsheet_id:
                raise ValueError(
                    "Provide --spreadsheet-id or set SPOTS_SPREADSHEET_ID"
                )
            spots = load_spots_from_sheet(args.spreadsheet_id)
            replace_spots(args.database, spots)
            print(f"Synced {len(spots)} listings to {args.database}")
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
