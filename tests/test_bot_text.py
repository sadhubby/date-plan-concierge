import re
import unittest
from decimal import Decimal

import date_plan_concierge.bot_text as bot_text
from date_plan_concierge.bot_text import (
    EMPTY_TEXT,
    FALLBACK_TEXT,
    HELP_TEXT,
    OTHER_TEXT,
    format_results,
    plain_text,
    shown_candidates,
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
            "<b>Kape Co</b> · BGC\nPHP 100-500 per item\n"
            "<i>Bonifacio High Street</i>\nhttps://maps.example/kape",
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
            "<b>Brew Lab</b> · BGC\n"
            "Might fit: PHP 100-700 per item (price range crosses budget)\n\n"
            "<b>Den</b> · BGC\nCheck price: price not recorded",
        )

    def test_blank_area_location_and_link_are_omitted(self):
        spot = make_spot(name="Nowhere", area="")
        self.assertEqual(
            format_results(SearchResult((match(spot),), ())),
            "<b>Nowhere</b>\nPHP 100-500 per item",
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
        self.assertIn("<b>Fit 9</b>", text)
        self.assertNotIn("<b>Fit 10</b>", text)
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
        self.assertIn("<b>Check 1</b> · BGC\nCheck price:", text)
        self.assertNotIn("<b>Check 2</b>", text)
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
        shown_fits = sum(f"<b>Fit {i}</b>" in text for i in range(7))
        shown_checks = sum(f"<b>Check {i}</b>" in text for i in range(3))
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


class HtmlFormatTests(unittest.TestCase):
    def test_spot_block_html(self):
        spot = make_spot(
            name="Hooga Listening Room & Cafe", area="Makati",
            min_spend_php=Decimal("500"), max_spend_php=Decimal("1000"),
            location_detail="Inside <Jupiter>", address_or_map_link="Jupiter, Makati",
        )
        self.assertEqual(
            format_results(SearchResult((match(spot, "definite"),), ())),
            "<b>Hooga Listening Room &amp; Cafe</b> · Makati\n"
            "PHP 500-1,000 per item\n"
            "<i>Inside &lt;Jupiter&gt;</i>\n"
            "Jupiter, Makati",
        )

    def test_might_fit_label_on_price_line(self):
        spot = make_spot(name="Brew Lab", max_spend_php=Decimal("700"))
        text = format_results(SearchResult((match(spot, "possible", ("price range crosses budget",)),), ()))
        name_line, price_line = text.split("\n")[:2]
        self.assertEqual(name_line, "<b>Brew Lab</b> · BGC")
        self.assertEqual(price_line, "Might fit: PHP 100-700 per item (price range crosses budget)")

    def test_map_link(self):
        linked = make_spot(map_link="https://maps.app.goo.gl/x?a=1&b=2")
        text = format_results(SearchResult((match(linked),), ()))
        self.assertTrue(text.endswith('\n<a href="https://maps.app.goo.gl/x?a=1&amp;b=2">Open in Maps</a>'))
        for bad in ("javascript:alert(1)", "Jupiter St", ""):
            with self.subTest(bad=bad):
                self.assertNotIn("Open in Maps", format_results(SearchResult((match(make_spot(map_link=bad)),), ())))

    def test_sheet_text_is_escaped_everywhere(self):
        spot = make_spot(name="A<b>", area="B&C", spend_basis="per <item>",
                         address_or_map_link="x > y", max_spend_php=Decimal("700"))
        text = format_results(SearchResult((match(spot, "possible", ("note <i>",)),), ()))
        self.assertNotIn("<b>A<b>", text)
        for raw in ("A&lt;b&gt;", "B&amp;C", "per &lt;item&gt;", "x &gt; y", "note &lt;i&gt;"):
            self.assertIn(raw, text)

    def test_plain_text(self):
        self.assertEqual(
            plain_text('<b>A &amp; B</b>\n<a href="https://x">Open in Maps</a>'),
            "A & B\nOpen in Maps: https://x",
        )

    def test_shown_candidates_labels(self):
        fit = match(make_spot(id="F"))
        maybe = match(make_spot(id="M"), "possible", ("n",))
        check = match(make_spot(id="C"), "unknown", ("price not recorded",))
        self.assertEqual(
            shown_candidates(SearchResult((fit, maybe), (check,))),
            [(fit, ""), (maybe, "Might fit"), (check, "Check price")],
        )

    def test_fixed_texts_are_html_safe(self):
        for name, value in vars(bot_text).items():
            if name.isupper() and isinstance(value, str):
                with self.subTest(name=name):
                    self.assertFalse(set(value) & set("<>&"))


class MapLinkValidationTests(unittest.TestCase):
    def test_map_link_with_spaces_or_no_host_is_ignored(self):
        for bad in ("https://maps.app.goo.gl/x (2nd branch)", "https://", "http:///path"):
            with self.subTest(bad=bad):
                self.assertNotIn("<a ", format_results(SearchResult((match(make_spot(map_link=bad)),), ())))
