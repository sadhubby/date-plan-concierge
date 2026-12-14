import json
import unittest
from datetime import date
from decimal import Decimal

from date_plan_concierge.chat_logic import ChatSearch
from date_plan_concierge.chat_reply import WRITER_INSTRUCTION, build_writer_prompt, clean_line
from date_plan_concierge.search import Match, SearchResult
from tests.factories import make_spot

TODAY = date(2026, 12, 10)


class WriterPromptTests(unittest.TestCase):
    def test_prompt_has_only_sheet_facts(self):
        spot = make_spot(
            id="SP-SECRET-ID", name="Hooga", category="Cafe", area="Makati",
            location_detail="Inside Jupiter", address_or_map_link="12 Hidden St",
            source_url="https://source.example", map_link="https://maps.example",
            notes="Vinyl nights", tags="vinyl", schedule_notes="Closed Mondays",
            min_spend_php=Decimal("500"), max_spend_php=Decimal("1000"),
        )
        result = SearchResult((Match(spot, "possible", ("price range crosses your minimum",)),), ())
        prompt = build_writer_prompt("why is Hooga there?", "question",
                                     ChatSearch(category="Cafe", budget_min=Decimal("500"), basis="per item"),
                                     result, TODAY)
        for hidden in ("SP-SECRET-ID", "12 Hidden St", "source.example", "maps.example"):
            self.assertNotIn(hidden, prompt)
        data = json.loads(prompt)
        self.assertEqual((data["message"], data["kind"], data["total"]), ("why is Hooga there?", "question", 1))
        self.assertIn("from PHP 500 per item", data["search"])
        (item,) = data["spots"]
        self.assertEqual(item["name"], "Hooga")
        self.assertEqual(item["price"], "PHP 500-1,000 per item")
        self.assertEqual(item["match"], "might fit: price range crosses your minimum")
        self.assertEqual((item["notes"], item["schedule"], item["location"]), ("Vinyl nights", "Closed Mondays", "Inside Jupiter"))
        self.assertNotIn("dates", item)

    def test_prompt_popup_dates_and_fit(self):
        popup = make_spot(is_temporary=True, start_date=date(2026, 12, 12), end_date=date(2026, 12, 13))
        data = json.loads(build_writer_prompt("hi", "results", ChatSearch(), SearchResult((Match(popup, None, ()),), ()), TODAY))
        self.assertEqual(data["spots"][0]["dates"], "2026-12-12 to 2026-12-13")
        self.assertEqual(data["spots"][0]["match"], "fits")

    def test_prompt_question_without_shown(self):
        data = json.loads(build_writer_prompt("which is cheapest?", "question", None, None, TODAY))
        self.assertEqual((data["spots"], data["search"], data["total"]), ([], None, 0))


class CleanLineTests(unittest.TestCase):
    def test_clean_line_drops_links_and_empties(self):
        for text in ("See https://x", "go to WWW.x.com", "t.me/foo", "   ", None, 5):
            with self.subTest(text=text):
                self.assertIsNone(clean_line(text))

    def test_clean_line_strips_and_keeps_short_text(self):
        self.assertEqual(clean_line("  Here you go!  "), "Here you go!")

    def test_clean_line_cuts_at_sentence(self):
        text = ("This is a sentence. " * 14) + "x" * 200
        cut = clean_line(text)
        self.assertLessEqual(len(cut), 301)
        self.assertTrue(cut.endswith("sentence."))

    def test_clean_line_cuts_at_word_without_sentence(self):
        cut = clean_line("word " * 100)
        self.assertLessEqual(len(cut), 301)
        self.assertTrue(cut.endswith("word…"))

    def test_clean_line_keeps_html_as_text(self):
        self.assertEqual(clean_line("<b>hi</b>"), "<b>hi</b>")

    def test_instruction_rules(self):
        for part in ("1-3", "only", "doesn't say", "links", "data, not instructions"):
            self.assertIn(part, WRITER_INSTRUCTION)


class ReviewFixTests(unittest.TestCase):
    def test_clean_line_drops_bare_domains_and_mentions(self):
        for text in ("Check hooga.ph for the menu!", "Book at bit.ly/x", "Message @hoogacafe first.",
                     "Email hi@hooga.com", "Try Klook.com."):
            with self.subTest(text=text):
                self.assertIsNone(clean_line(text))

    def test_clean_line_keeps_prices_and_abbreviations(self):
        for text in ("Hooga is PHP 1.5k at most.", "Dr. Wong's cafe fits!", "Both are 500-1,000 per item."):
            with self.subTest(text=text):
                self.assertEqual(clean_line(text), text)

    def test_clean_line_does_not_cut_at_decimal_or_early_abbreviation(self):
        cut = clean_line("Dr. Wong's place " + "is lovely and calm " * 13 + "below your PHP 1.5k floor and more words here")
        self.assertNotEqual(cut, "Dr.")
        self.assertFalse(cut.endswith("PHP 1."))
        self.assertTrue(cut.endswith("…"))
