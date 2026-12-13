import dataclasses
import json
import unittest
from datetime import date
from decimal import Decimal

from date_plan_concierge.chat_logic import (
    READING_SCHEMA,
    ChatSearch,
    Reading,
    BASES,
    SheetOptions,
    budget_phrase,
    describe,
    parse_reading,
    sheet_options,
    to_query,
)
from date_plan_concierge.search import SpotQuery
from tests.factories import make_spot

TODAY = date(2026, 12, 10)
SAT = date(2026, 12, 12)
SUN = date(2026, 12, 13)

SPOTS = [
    make_spot(id="C1", name="Kape Co", category="Cafe", area="BGC", tags="coffee, vinyl"),
    make_spot(id="C2", name="Brew", category="Cafe", area="Makati", tags="Vinyl"),
    make_spot(id="G1", name="Gifts", category="Gift Shop", area="Makati", tags=""),
    make_spot(id="X1", category="Activity", area="Manila", status="Closed", tags="karaoke"),
]


class ChatLogicReadingTests(unittest.TestCase):
    def test_sheet_options_lists_active_values_in_first_seen_order(self):
        self.assertEqual(
            sheet_options(SPOTS),
            SheetOptions(("Cafe", "Gift Shop"), ("BGC", "Makati"), ("coffee", "vinyl")),
        )

    def test_reading_schema_lists_every_reading_field(self):
        self.assertEqual(
            set(READING_SCHEMA["properties"]), {f.name for f in dataclasses.fields(Reading)}
        )
        self.assertEqual(READING_SCHEMA["required"], ["intent"])

    def test_reading_schema_is_plain_json_schema_with_enums(self):
        self.assertNotIn("nullable", json.dumps(READING_SCHEMA))
        props = READING_SCHEMA["properties"]
        self.assertEqual(props["intent"]["enum"], ["search", "reset", "other"])
        self.assertEqual(props["tags_mode"]["enum"], ["add", "replace"])
        self.assertEqual(props["basis"]["enum"], [*BASES, None])
        self.assertEqual(props["comparison"]["enum"], ["under", "up_to", None])
        self.assertEqual(props["when"]["enum"], ["today", "weekend", "date", None])
        self.assertIn("null", props["amount"]["type"])
        self.assertIn("null", props["popups"]["type"])

    def test_budget_phrase_without_basis(self):
        self.assertEqual(budget_phrase(ChatSearch(budget=Decimal("300"))), "up to PHP 300")

    def test_parse_reading_fills_defaults(self):
        self.assertEqual(parse_reading({"intent": "other"}), Reading(intent="other"))

    def test_parse_reading_reads_every_field(self):
        data = {
            "intent": "search", "category": "Cafe", "area": "BGC", "landmark": "Rockwell",
            "tags": ["vinyl"], "tags_mode": "replace", "clear": ["budget"], "amount": 300,
            "basis": "per person", "comparison": "under", "budget_word": False,
            "when": "date", "on_date": "2026-12-20", "popups": True,
        }
        self.assertEqual(
            parse_reading(data),
            Reading(
                intent="search", category="Cafe", area="BGC", landmark="Rockwell",
                tags=("vinyl",), tags_mode="replace", clear=frozenset({"budget"}),
                amount=Decimal("300"), basis="per person", comparison="under",
                budget_word=False, when="date", on_date=date(2026, 12, 20), popups=True,
            ),
        )

    def test_parse_reading_treats_null_and_blank_as_absent(self):
        self.assertEqual(
            parse_reading({"intent": "search", "category": None, "area": "  ", "tags": None}),
            Reading(intent="search"),
        )

    def test_parse_reading_rejects_invalid_shapes(self):
        for data in (
            {}, {"intent": "dance"}, {"intent": "search", "amount": -5},
            {"intent": "search", "amount": "lots"}, {"intent": "search", "amount": True},
            {"intent": "search", "basis": "per hour"}, {"intent": "search", "tags": "vinyl"},
            {"intent": "search", "clear": ["everything"]}, {"intent": "search", "when": "date"},
            {"intent": "search", "when": "date", "on_date": "next friday"},
            {"intent": "search", "popups": "yes"}, ["not", "a", "dict"], None,
        ):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    parse_reading(data)

    def test_to_query_defaults_to_today(self):
        self.assertEqual(to_query(ChatSearch(), TODAY), SpotQuery(dates=(TODAY,)))

    def test_to_query_maps_every_field(self):
        chat_search = ChatSearch(
            category="Cafe", area="BGC", landmark="Rockwell", tags=frozenset({"vinyl"}),
            popups=True, dates=(SAT, SUN), budget=Decimal("300"), basis="per person",
            inclusive=False,
        )
        self.assertEqual(
            to_query(chat_search, TODAY),
            SpotQuery(
                categories=frozenset({"Cafe"}), area="BGC", landmark="Rockwell",
                tags_any=frozenset({"vinyl"}), budget=Decimal("300"), basis="per person",
                budget_inclusive=False, dates=(SAT, SUN), popups_only=True,
            ),
        )

    def test_describe(self):
        self.assertEqual(describe(ChatSearch(), TODAY), "Searching: anything")
        self.assertEqual(
            describe(
                ChatSearch(category="Cafe", area="Makati", tags=frozenset({"vinyl", "coffee"}),
                           budget=Decimal("300"), basis="per person"),
                TODAY,
            ),
            "Searching: Cafe · Makati · up to PHP 300 per person · tagged coffee, vinyl",
        )
        self.assertEqual(
            describe(
                ChatSearch(popups=True, landmark="Rockwell", dates=(SAT, SUN),
                           budget=Decimal("1500"), basis="per item", inclusive=False),
                TODAY,
            ),
            "Searching: pop-ups · near Rockwell · under PHP 1,500 per item · this weekend",
        )
        self.assertEqual(
            describe(ChatSearch(dates=(date(2026, 12, 20),)), TODAY),
            "Searching: anything · on Sun 20 Dec",
        )
        self.assertEqual(describe(ChatSearch(dates=(TODAY,)), TODAY), "Searching: anything")


if __name__ == "__main__":
    unittest.main()
