import re
import unittest
from decimal import Decimal

from date_plan_concierge.bot_text import (
    EMPTY_TEXT,
    FALLBACK_TEXT,
    HELP_TEXT,
    OTHER_TEXT,
    format_results,
)
from date_plan_concierge.search import Match, SearchResult
from tests.factories import make_spot


def match(spot, price=None, notes=()):
    return Match(spot, price, notes)


class FormatResultsTests(unittest.TestCase):
    def test_definite_match_lists_name_area_price_location_and_link(self):
        spot = make_spot(
            name="Kape Co",
            area="BGC",
            location_detail="Bonifacio High Street",
            address_or_map_link="https://maps.example/kape",
        )
        text = format_results(SearchResult((match(spot, "definite"),), ()))
        self.assertEqual(
            text,
            "Kape Co (BGC) — PHP 100-500 per item\n"
            "Bonifacio High Street\nhttps://maps.example/kape",
        )

    def test_possible_and_needs_check_are_labeled_with_their_note(self):
        brew = make_spot(id="B", name="Brew Lab", max_spend_php=Decimal("700"))
        den = make_spot(id="D", name="Den", min_spend_php=None, max_spend_php=None)
        result = SearchResult(
            (match(brew, "possible", ("price range crosses budget",)),),
            (match(den, "unknown", ("price not recorded",)),),
        )
        self.assertEqual(
            format_results(result),
            "Might fit: Brew Lab (BGC) — PHP 100-700 per item (price range crosses budget)\n\n"
            "Check price: Den (BGC) — price not recorded",
        )

    def test_blank_area_location_and_link_are_omitted(self):
        spot = make_spot(name="Nowhere", area="")
        self.assertEqual(
            format_results(SearchResult((match(spot),), ())),
            "Nowhere — PHP 100-500 per item",
        )

    def test_empty_result_message(self):
        self.assertEqual(format_results(SearchResult((), ())), EMPTY_TEXT)

    def test_results_capped_at_ten_matches_first(self):
        fits = tuple(match(make_spot(id=f"M{i}", name=f"Fit {i}")) for i in range(12))
        checks = tuple(
            match(make_spot(id=f"C{i}", name=f"Check {i}"), "unknown", ("price not recorded",))
            for i in range(3)
        )
        text = format_results(SearchResult(fits, checks))
        self.assertIn("Fit 9 (BGC)", text)
        self.assertNotIn("Fit 10 (BGC)", text)
        self.assertNotIn("Check 0", text)
        self.assertTrue(
            text.endswith(
                "\n\n…and 2 more that fit and 3 more that need a price check. "
                "Narrow your search to see them."
            )
        )

    def test_cut_line_omits_zero_counts(self):
        fits = tuple(match(make_spot(id=f"M{i}", name=f"Fit {i}")) for i in range(8))
        checks = tuple(
            match(make_spot(id=f"C{i}", name=f"Check {i}"), "unknown", ("price not recorded",))
            for i in range(5)
        )
        text = format_results(SearchResult(fits, checks))
        self.assertIn("Check price: Check 1 (BGC)", text)
        self.assertNotIn("Check 2 (BGC)", text)
        self.assertTrue(
            text.endswith(
                "\n\n…and 3 more that need a price check. Narrow your search to see them."
            )
        )

    def test_long_links_are_cut_to_fit_one_message(self):
        link = "https://maps.example/" + "x" * 579
        self.assertEqual(len(link), 600)
        fits = tuple(
            match(make_spot(id=f"M{i}", name=f"Fit {i}", address_or_map_link=link))
            for i in range(7)
        )
        checks = tuple(
            match(
                make_spot(id=f"C{i}", name=f"Check {i}", address_or_map_link=link),
                "unknown",
                ("price not recorded",),
            )
            for i in range(3)
        )
        text = format_results(SearchResult(fits, checks))
        self.assertLessEqual(len(text), 4096)
        cut = re.search(
            r"\n\n…and (?:(\d+) more that fit)?(?: and )?"
            r"(?:(\d+) more that need a price check)?\. "
            r"Narrow your search to see them\.$",
            text,
        )
        self.assertIsNotNone(cut)
        shown_fits = sum(f"Fit {i} (BGC)" in text for i in range(7))
        shown_checks = sum(f"Check {i} (BGC)" in text for i in range(3))
        self.assertLess(shown_fits + shown_checks, 10)
        self.assertEqual(shown_fits + int(cut.group(1) or 0), 7)
        self.assertEqual(shown_checks + int(cut.group(2) or 0), 3)

    def test_help_and_fallback_point_to_find(self):
        self.assertIn("/find", HELP_TEXT)
        self.assertIn("/find", FALLBACK_TEXT)

    def test_help_mentions_typing_gemini_and_adults(self):
        for part in ("Gemini", "18", "/find"):
            self.assertIn(part, HELP_TEXT)
        self.assertIn("/find", OTHER_TEXT)
