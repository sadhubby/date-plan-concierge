"""Focused tests for CSV loading, matching rules, and benchmark output."""

import asyncio
import csv
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Mapping
from unittest.mock import MagicMock, patch

from google.auth.exceptions import RefreshError

from date_plan_concierge.benchmarks import run_benchmarks
from date_plan_concierge.bot_text import NOTICE_TEXT, OTHER_TEXT
from date_plan_concierge.chat_memory import ChatMemory, RateLimits
from date_plan_concierge.chat_service import DEFAULT_GEMINI_MODEL, ChatService
from date_plan_concierge.cli import load_env_file, main
from date_plan_concierge.csv_source import load_spots
from date_plan_concierge.google_sheets import load_spots_from_sheet
from date_plan_concierge.matching import (
    classify_price,
    date_range_covers,
    explicitly_at_landmark,
)
from date_plan_concierge.models import Spot
from date_plan_concierge.spot_parser import HEADERS
from date_plan_concierge.repository import (
    load_spots as load_spots_from_database,
    replace_spots,
)
from tests.factories import make_spot


class FakeRequest:
    def __init__(self, response: Mapping[str, object]) -> None:
        self.response = response

    def execute(self) -> Mapping[str, object]:
        return self.response


class FakeValues:
    def __init__(self, response: Mapping[str, object]) -> None:
        self.response = response
        self.request_arguments: dict[str, str] = {}

    def get(self, **kwargs: str) -> FakeRequest:
        self.request_arguments = kwargs
        return FakeRequest(self.response)


class FakeSpreadsheet:
    def __init__(self, values: FakeValues) -> None:
        self._values = values

    def values(self) -> FakeValues:
        return self._values


class FakeSheetsService:
    def __init__(self, response: Mapping[str, object]) -> None:
        self.values_resource = FakeValues(response)

    def spreadsheets(self) -> FakeSpreadsheet:
        return FakeSpreadsheet(self.values_resource)


class ConciergeTests(unittest.TestCase):
    def make_spot(
        self,
        *,
        id: str = "SP-0001",
        name: str = "Sample",
        category: str = "Cafe",
        area: str = "BGC",
        location_detail: str = "",
        min_spend_php: Decimal | None = Decimal("100"),
        max_spend_php: Decimal | None = Decimal("500"),
        spend_basis: str = "per item",
        is_temporary: bool = False,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Spot:
        return Spot(
            id=id,
            name=name,
            category=category,
            area=area,
            location_detail=location_detail,
            address_or_map_link="",
            min_spend_php=min_spend_php,
            max_spend_php=max_spend_php,
            spend_basis=spend_basis,
            is_temporary=is_temporary,
            start_date=start_date,
            end_date=end_date,
            schedule_notes="",
            tags="",
            notes="",
            source_url="",
            last_verified_on=None,
            status="Active",
        )

    def test_classifies_definite_and_partial_price_ranges(self) -> None:
        definite = self.make_spot(max_spend_php=Decimal("400"))
        possible = self.make_spot(max_spend_php=Decimal("900"))

        self.assertEqual(
            classify_price(definite, Decimal("500"), "per item", inclusive=False),
            "definite",
        )
        self.assertEqual(
            classify_price(possible, Decimal("500"), "per item", inclusive=False),
            "possible",
        )

    def test_budget_basis_mismatch_is_not_compared(self) -> None:
        spot = self.make_spot(spend_basis="per item")

        self.assertEqual(
            classify_price(spot, Decimal("500"), "per person"),
            "incomparable",
        )

    def test_under_budget_excludes_value_equal_to_budget(self) -> None:
        spot = self.make_spot(
            min_spend_php=Decimal("500"), max_spend_php=Decimal("1000")
        )

        self.assertEqual(
            classify_price(spot, Decimal("500"), "per item", inclusive=False),
            "no_match",
        )

    def test_landmark_requires_explicit_location_text(self) -> None:
        at_rockwell = self.make_spot(
            location_detail="Power Plant Mall, Rockwell Center"
        )
        only_same_city = self.make_spot(
            area="Makati", location_detail="Glorietta 4"
        )

        self.assertTrue(explicitly_at_landmark(at_rockwell, "Rockwell"))
        self.assertFalse(explicitly_at_landmark(only_same_city, "Rockwell"))

    def test_popup_dates_include_start_and_end_day(self) -> None:
        popup = self.make_spot(
            is_temporary=True,
            start_date=date(2026, 12, 5),
            end_date=date(2026, 12, 6),
        )

        self.assertTrue(date_range_covers(popup, date(2026, 12, 5)))
        self.assertTrue(date_range_covers(popup, date(2026, 12, 6)))
        self.assertFalse(date_range_covers(popup, date(2026, 12, 7)))

    def test_loads_formatted_numbers_and_skips_empty_sheet_rows(self) -> None:
        row = dict.fromkeys(HEADERS, "")
        row.update(
            {
                "id": "SP-0009",
                "name": "Common Room",
                "category": "Gift Shop",
                "area": "Makati",
                "location_detail": "Power Plant Mall, Rockwell Center",
                "min_spend_php": "150",
                "max_spend_php": "2,499",
                "spend_basis": "per item",
                "is_temporary": "FALSE",
                "last_verified_on": "11/30/2026",
                "status": "Active",
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "spots.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=HEADERS)
                writer.writeheader()
                writer.writerow(row)
                writer.writerow({"is_temporary": "FALSE"})

            spots = load_spots(csv_path)

        self.assertEqual(len(spots), 1)
        self.assertEqual(spots[0].max_spend_php, Decimal("2499"))
        self.assertEqual(spots[0].last_verified_on, date(2026, 11, 30))

    def test_sheets_source_requests_read_only_formatted_values(self) -> None:
        row = dict.fromkeys(HEADERS, "")
        row.update(
            {
                "id": "SP-0001",
                "name": "Temporary market",
                "category": "Market/Pop-up",
                "area": "Makati",
                "min_spend_php": "150",
                "max_spend_php": "1,250",
                "spend_basis": "per item",
                "is_temporary": "TRUE",
                "start_date": "12/05/2026",
                "end_date": "12/06/2026",
                "status": "Active",
            }
        )
        service = FakeSheetsService({"values": [list(HEADERS), list(row.values())]})

        spots = load_spots_from_sheet("spreadsheet-id", service=service)

        self.assertEqual(len(spots), 1)
        self.assertEqual(spots[0].max_spend_php, Decimal("1250"))
        self.assertTrue(spots[0].is_temporary)
        self.assertEqual(spots[0].start_date, date(2026, 12, 5))
        self.assertEqual(
            service.values_resource.request_arguments,
            {
                "spreadsheetId": "spreadsheet-id",
                "range": "'Spot'!A:Z",
                "valueRenderOption": "FORMATTED_VALUE",
            },
        )

    def test_sqlite_snapshot_round_trip_and_failed_sync_is_atomic(self) -> None:
        original = self.make_spot(
            id="SP-0001",
            min_spend_php=Decimal("100.25"),
            start_date=date(2026, 12, 5),
        )
        duplicate = self.make_spot(id="SP-0002")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "data" / "spots.sqlite3"
            replace_spots(database_path, [original])

            self.assertEqual(load_spots_from_database(database_path), [original])
            with self.assertRaises(sqlite3.IntegrityError):
                replace_spots(database_path, [duplicate, duplicate])

            self.assertEqual(load_spots_from_database(database_path), [original])

    def test_sync_command_writes_fetched_records_to_sqlite(self) -> None:
        spot = self.make_spot()
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "spots.sqlite3"
            with (
                patch(
                    "date_plan_concierge.cli.load_spots_from_sheet",
                    return_value=[spot],
                ),
                redirect_stdout(StringIO()),
            ):
                exit_code = main(
                    [
                        "sync",
                        "--spreadsheet-id",
                        "test-sheet",
                        "--database",
                        str(database_path),
                    ]
                )

            self.assertEqual(exit_code, 0)
            self.assertEqual(load_spots_from_database(database_path), [spot])

    def test_benchmarks_report_partial_match_and_no_popups(self) -> None:
        common_room = self.make_spot(
            id="SP-0009",
            name="Common Room",
            category="Gift Shop",
            area="Makati",
            location_detail="Power Plant Mall, Rockwell Center",
            min_spend_php=Decimal("150"),
            max_spend_php=Decimal("2499"),
        )
        output: list[str] = []
        answers = iter(("1", "1"))
        prompts: list[str] = []

        def answer_prompt(prompt: str) -> str:
            self.assertIn("budget basis?", prompt)
            prompts.append(prompt)
            return next(answers)

        run_benchmarks(
            [common_room],
            date(2026, 11, 30),
            input_fn=answer_prompt,
            output_fn=output.append,
        )

        self.assertIn("[1] per item, [2] per person", prompts[0])
        self.assertTrue(any("Possible: Common Room" in line for line in output))
        self.assertTrue(any("No confirmed Rockwell pop-up" in line for line in output))
        self.assertTrue(any("No active, date-confirmed Makati pop-up" in line for line in output))

    def test_makati_popup_benchmark_requires_arts_or_crafts_tag(self) -> None:
        dates = dict(is_temporary=True, start_date=date(2026, 11, 29), end_date=date(2026, 12, 1))
        paper = make_spot(id="A", name="Paper Fair", area="Makati", tags="arts, workshops", **dates)
        food = make_spot(id="B", name="Food Bazaar", area="Makati", tags="food", **dates)
        output: list[str] = []
        answers = iter(("1", "1"))
        run_benchmarks([paper, food], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
        self.assertTrue(any("Match: Paper Fair" in line for line in output))
        self.assertFalse(any("Food Bazaar" in line for line in output))

    def test_makati_popup_benchmark_empty_message_mentions_tags(self) -> None:
        food = make_spot(name="Food Bazaar", area="Makati", tags="food", is_temporary=True,
                         start_date=date(2026, 11, 30), end_date=date(2026, 11, 30))
        output: list[str] = []
        answers = iter(("1", "1"))
        run_benchmarks([food], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
        self.assertIn("  No active, date-confirmed Makati pop-up tagged arts or crafts is recorded for today.", output)
        self.assertFalse(any("Food Bazaar" in line for line in output))

    def test_unpriced_bgc_cafe_reports_price_not_recorded(self) -> None:
        cafe = make_spot(name="Mystery Cafe", min_spend_php=None, max_spend_php=None)
        output: list[str] = []
        answers = iter(("1", "1"))
        run_benchmarks([cafe], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
        self.assertIn("  Cannot compare Mystery Cafe: price not recorded.", output)

    def test_other_gift_options_exclude_rockwell_gift_shops(self) -> None:
        rockwell = make_spot(id="R", name="Rockwell Gifts", category="Gift Shop", area="Makati",
                             location_detail="Rockwell Center")
        elsewhere = make_spot(id="E", name="Elsewhere Gifts", category="Gift Shop", area="BGC")
        output: list[str] = []
        answers = iter(("1", "1"))
        run_benchmarks([rockwell, elsewhere], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
        other = [line for line in output if "Other gift option" in line]
        self.assertEqual(len(other), 1)
        self.assertIn("Elsewhere Gifts", other[0])

    def test_rockwell_gift_over_budget_reports_none_within_budget(self) -> None:
        gift = make_spot(category="Gift Shop", area="Makati", location_detail="Rockwell Center",
                         min_spend_php=Decimal("900"), max_spend_php=Decimal("1200"))
        output: list[str] = []
        answers = iter(("1", "1"))
        run_benchmarks([gift], date(2026, 11, 30), input_fn=lambda _: next(answers), output_fn=output.append)
        self.assertIn("  No active gift shop explicitly located at Rockwell is recorded within PHP 800 on this basis.", output)

    def test_bot_command_requires_token(self) -> None:
        stderr = StringIO()
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "  "}), patch("sys.stderr", stderr):
            self.assertEqual(main(["bot"]), 2)
        self.assertIn("TELEGRAM_BOT_TOKEN", stderr.getvalue())

    def test_bot_command_runs_with_token_and_database(self) -> None:
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "123:abc"}), \
             patch("date_plan_concierge.telegram_bot.run") as run:
            self.assertEqual(main(["bot", "--database", "x.sqlite3"]), 0)
        token, database, today_fn = run.call_args.args
        self.assertEqual((token, database), ("123:abc", Path("x.sqlite3")))
        self.assertTrue(callable(today_fn))

    def test_bot_command_builds_chat_service_when_gemini_key_set(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:abc",
            "GEMINI_API_KEY": " gem ",
            "GEMINI_MAX_PER_MINUTE": "5",
        }
        with patch.dict("os.environ", env, clear=True), \
             patch("date_plan_concierge.telegram_bot.run") as run, \
             patch("date_plan_concierge.chat_service.build_chat_service") as build:
            self.assertEqual(main(["bot"]), 0)
        args = build.call_args.args
        self.assertEqual(args[:4], ("gem", DEFAULT_GEMINI_MODEL, 5, 200))
        self.assertTrue(callable(args[4]))
        self.assertIs(run.call_args.kwargs["chat"], build.return_value)
        self.assertEqual(run.call_args.kwargs["secrets"], ("gem",))

    def test_bot_command_without_gemini_key_notes_buttons_only(self) -> None:
        stderr = StringIO()
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "123:abc"}, clear=True), \
             patch("date_plan_concierge.telegram_bot.run") as run, \
             patch("sys.stderr", stderr):
            self.assertEqual(main(["bot"]), 0)
        self.assertNotIn("chat", run.call_args.kwargs)
        self.assertEqual(len(run.call_args.args), 3)
        self.assertIn("GEMINI_API_KEY is not set", stderr.getvalue())

    def test_bot_command_rejects_bad_gemini_limit(self) -> None:
        env = {
            "TELEGRAM_BOT_TOKEN": "123:abc",
            "GEMINI_API_KEY": "gem",
            "GEMINI_MAX_PER_DAY": "lots",
        }
        stderr = StringIO()
        with patch.dict("os.environ", env, clear=True), \
             patch("date_plan_concierge.telegram_bot.run") as run, \
             patch("sys.stderr", stderr):
            self.assertEqual(main(["bot"]), 2)
        run.assert_not_called()
        self.assertIn(
            "GEMINI_MAX_PER_DAY must be a positive whole number.", stderr.getvalue()
        )

    def test_chat_command_prints_replies_until_eof(self) -> None:
        class FakeReader:
            async def read(self, prompt: str) -> dict:
                return {"intent": "other"}

        service = ChatService(
            FakeReader(),
            ChatMemory(),
            RateLimits(per_minute=10, per_day=100, today_fn=lambda: date(2026, 12, 10)),
        )
        stdout = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "spots.sqlite3"
            replace_spots(database, [make_spot()])
            with patch.dict("os.environ", {"GEMINI_API_KEY": "gem"}, clear=True), \
                 patch("date_plan_concierge.chat_service.build_chat_service",
                       return_value=service), \
                 patch("builtins.input", side_effect=["hello", "", EOFError]), \
                 redirect_stdout(stdout):
                self.assertEqual(main(["chat", "--database", str(database)]), 0)
        self.assertIn(NOTICE_TEXT, stdout.getvalue())
        self.assertIn(OTHER_TEXT, stdout.getvalue())

    def test_chat_command_prints_results_as_plain_text(self) -> None:
        class FakeReader:
            async def read(self, prompt: str) -> dict:
                return {"intent": "search"}

        stdout = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "spots.sqlite3"
            replace_spots(database, [make_spot(name="Kape & Co")])
            with patch.dict("os.environ", {"GEMINI_API_KEY": "gem"}, clear=True), \
                 patch("date_plan_concierge.chat_service.build_chat_service",
                       return_value=self._chat_service(FakeReader())), \
                 patch("builtins.input", side_effect=["cafes", EOFError]), \
                 redirect_stdout(stdout):
                self.assertEqual(main(["chat", "--database", str(database)]), 0)
        self.assertIn("Kape & Co · BGC", stdout.getvalue())
        self.assertNotIn("<b>", stdout.getvalue())

    def _chat_service(self, reader) -> ChatService:
        return ChatService(
            reader,
            ChatMemory(),
            RateLimits(per_minute=10, per_day=100, today_fn=lambda: date(2026, 12, 10)),
        )

    def test_chat_command_runs_every_line_on_one_event_loop(self) -> None:
        loops = []

        class LoopReader:
            async def read(self, prompt: str) -> dict:
                loops.append(asyncio.get_running_loop())
                return {"intent": "other"}

        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "spots.sqlite3"
            replace_spots(database, [make_spot()])
            with patch.dict("os.environ", {"GEMINI_API_KEY": "gem"}, clear=True), \
                 patch("date_plan_concierge.chat_service.build_chat_service",
                       return_value=self._chat_service(LoopReader())), \
                 patch("builtins.input", side_effect=["one", "two", EOFError]), \
                 redirect_stdout(StringIO()):
                self.assertEqual(main(["chat", "--database", str(database)]), 0)
        self.assertEqual(len(loops), 2)
        self.assertIs(loops[0], loops[1])

    def test_chat_command_exits_zero_on_ctrl_c_during_reply(self) -> None:
        class InterruptedReader:
            async def read(self, prompt: str) -> dict:
                raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "spots.sqlite3"
            replace_spots(database, [make_spot()])
            with patch.dict("os.environ", {"GEMINI_API_KEY": "gem"}, clear=True), \
                 patch("date_plan_concierge.chat_service.build_chat_service",
                       return_value=self._chat_service(InterruptedReader())), \
                 patch("builtins.input", side_effect=["hello", EOFError]), \
                 redirect_stdout(StringIO()):
                self.assertEqual(main(["chat", "--database", str(database)]), 0)

    def test_chat_command_exits_zero_on_ctrl_c(self) -> None:
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gem"}, clear=True), \
             patch("date_plan_concierge.chat_service.build_chat_service"), \
             patch("builtins.input", side_effect=KeyboardInterrupt), \
             redirect_stdout(StringIO()):
            self.assertEqual(main(["chat"]), 0)

    def test_chat_command_requires_gemini_key(self) -> None:
        stderr = StringIO()
        with patch.dict("os.environ", {}, clear=True), patch("sys.stderr", stderr):
            self.assertEqual(main(["chat"]), 2)
        self.assertIn("GEMINI_API_KEY", stderr.getvalue())

    def test_sync_with_expired_google_login_prints_one_line_error(self) -> None:
        service = MagicMock()
        service.spreadsheets().values().get().execute.side_effect = RefreshError(
            "invalid_grant: Token has been expired or revoked.",
            {"error": "invalid_grant"},
        )
        stderr = StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch("date_plan_concierge.google_sheets._build_service", return_value=service), \
             patch("sys.stderr", stderr):
            database = Path(directory) / "spots.sqlite3"
            exit_code = main(["sync", "--spreadsheet-id", "sheet-id", "--database", str(database)])
            self.assertFalse(database.exists())
        self.assertEqual(exit_code, 2)
        message = stderr.getvalue()
        self.assertEqual(message.count("\n"), 1)
        self.assertIn("Google login has expired or was revoked", message)
        self.assertIn("gcloud auth application-default login", message)

    def test_env_file_fills_unset_variables_without_overriding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text(
                "TELEGRAM_BOT_TOKEN=from-file\nSPOTS_SPREADSHEET_ID=sheet-from-file\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "from-shell"}, clear=True):
                load_env_file(env_file)
                self.assertEqual(os.environ["TELEGRAM_BOT_TOKEN"], "from-shell")
                self.assertEqual(os.environ["SPOTS_SPREADSHEET_ID"], "sheet-from-file")

    def test_missing_env_file_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {}, clear=True):
            load_env_file(Path(directory) / ".env")
            self.assertEqual(dict(os.environ), {})


if __name__ == "__main__":
    unittest.main()


class PriceRangeTests(unittest.TestCase):
    def classify(self, low, high, budget, minimum, *, min_inclusive=True):
        from tests.factories import make_spot

        spot = make_spot(
            min_spend_php=None if low is None else Decimal(low),
            max_spend_php=None if high is None else Decimal(high),
            spend_basis="per item",
        )
        return classify_price(
            spot,
            None if budget is None else Decimal(budget),
            "per item",
            minimum=None if minimum is None else Decimal(minimum),
            min_inclusive=min_inclusive,
        )

    def test_minimum_worked_example(self) -> None:
        self.assertEqual(self.classify("500", "1000", "1000", "500", min_inclusive=False), "possible")
        self.assertEqual(self.classify("100", "500", "1000", "500", min_inclusive=False), "no_match")
        self.assertEqual(self.classify("625", "1000", "1000", "500", min_inclusive=False), "definite")

    def test_inclusive_minimum_counts_equal_amount(self) -> None:
        self.assertEqual(self.classify("500", "1000", "1000", "500"), "definite")

    def test_minimum_only(self) -> None:
        self.assertEqual(self.classify("2000", "3000", None, "1500"), "definite")
        self.assertEqual(self.classify("1000", "2000", None, "1500"), "possible")
        self.assertEqual(self.classify("500", "1000", None, "1500"), "no_match")

    def test_one_sided_prices_with_minimum(self) -> None:
        self.assertEqual(self.classify(None, "400", None, "500"), "no_match")
        self.assertEqual(self.classify(None, "800", None, "500"), "possible")
        self.assertEqual(self.classify("300", None, None, "500"), "possible")

    def test_maximum_only_unchanged(self) -> None:
        self.assertEqual(self.classify(None, "400", "300", None), "no_match")
        self.assertEqual(self.classify("100", None, "300", None), "possible")
        self.assertEqual(self.classify(None, "200", "300", None), "definite")


class MapLinkTests(unittest.TestCase):
    def rows(self, with_column: bool):
        from date_plan_concierge.spot_parser import parse_spot_rows

        headers = list(HEADERS) + (["map_link"] if with_column else [])
        row = dict.fromkeys(headers, "")
        row.update({"id": "SP-1", "name": "Hooga", "spend_basis": "per item", "status": "Active"})
        if with_column:
            row["map_link"] = "https://maps.app.goo.gl/abc"
        return parse_spot_rows([headers, [row[h] for h in headers]])

    def test_parser_reads_optional_map_link(self) -> None:
        self.assertEqual(self.rows(True)[0].map_link, "https://maps.app.goo.gl/abc")

    def test_parser_without_map_link_column(self) -> None:
        self.assertEqual(self.rows(False)[0].map_link, "")

    def test_replace_spots_upgrades_old_table(self) -> None:
        from tests.factories import make_spot

        spot = make_spot(map_link="https://maps.app.goo.gl/abc")
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "spots.sqlite3"
            connection = sqlite3.connect(database)
            connection.execute("CREATE TABLE spots (id TEXT PRIMARY KEY, name TEXT NOT NULL)")
            connection.commit()
            connection.close()
            replace_spots(database, [spot])
            self.assertEqual(load_spots_from_database(database), [spot])
