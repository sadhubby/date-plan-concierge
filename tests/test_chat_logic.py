import dataclasses
import json
import unittest
from datetime import date, timedelta
from decimal import Decimal

from date_plan_concierge.bot_flow import NEW_SEARCH, Button, Screen
from date_plan_concierge.bot_text import (
    ASK_AMOUNT_TEXT,
    ASK_BASIS_TEXT,
    NOTICE_TEXT,
    OTHER_TEXT,
    QUESTION_DOWN_TEXT,
    RESET_TEXT,
    format_results,
)
from date_plan_concierge.chat_logic import (
    turn_search,
    SYSTEM_INSTRUCTION,
    ChatState,
    Turn,
    apply_reading,
    build_prompt,
    render_turn,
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
from date_plan_concierge.search import SpotQuery, search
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
        self.assertEqual(props["intent"]["enum"], ["search", "reset", "other", "question"])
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


OPTIONS = sheet_options(SPOTS)


def read(**fields):
    return Reading(intent="search", **fields)


class ChatLogicTurnTests(unittest.TestCase):
    def test_first_request_sets_sheet_labels_and_shows_results(self):
        turn = apply_reading(None, read(category="cafe", area="bgc", landmark=" Rockwell Center "), OPTIONS, TODAY)
        found = ChatSearch(category="Cafe", area="BGC", landmark="Rockwell Center")
        self.assertEqual(turn, Turn(ChatState(found, shown=found), "results", ()))

    def test_follow_up_changes_only_named_fields(self):
        state = ChatState(ChatSearch(category="Cafe", area="BGC", budget=Decimal("300"), basis="per person"))
        turn = apply_reading(state, read(area="Makati"), OPTIONS, TODAY)
        self.assertEqual(turn.state.search, ChatSearch(category="Cafe", area="Makati", budget=Decimal("300"), basis="per person"))

    def test_new_amount_keeps_previous_basis_and_comparison_sets_inclusive(self):
        state = ChatState(ChatSearch(budget=Decimal("300"), basis="per person"))
        turn = apply_reading(state, read(amount=Decimal("200"), comparison="under"), OPTIONS, TODAY)
        self.assertEqual((turn.kind, turn.state.search), ("results", ChatSearch(budget=Decimal("200"), basis="per person", inclusive=False)))

    def test_amount_without_basis_asks_for_basis_then_answer_completes(self):
        asked = apply_reading(None, read(category="Cafe", amount=Decimal("300")), OPTIONS, TODAY)
        self.assertEqual((asked.kind, asked.state.pending), ("ask_basis", "basis"))
        done = apply_reading(asked.state, read(basis="per person"), OPTIONS, TODAY)
        found = ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person")
        self.assertEqual(done, Turn(ChatState(found, shown=found), "results", ()))

    def test_budget_word_without_amount_asks_for_amount(self):
        state = ChatState(ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person"))
        turn = apply_reading(state, read(budget_word=True), OPTIONS, TODAY)
        self.assertEqual((turn.kind, turn.state.pending, turn.state.search.budget), ("ask_amount", "amount", Decimal("300")))

    def test_clear_and_tag_modes(self):
        state = ChatState(ChatSearch(area="BGC", tags=frozenset({"coffee"}), budget=Decimal("300"), basis="per item", inclusive=False))
        self.assertEqual(apply_reading(state, read(tags=("vinyl",)), OPTIONS, TODAY).state.search.tags, frozenset({"coffee", "vinyl"}))
        self.assertEqual(apply_reading(state, read(tags=("Vinyl",), tags_mode="replace"), OPTIONS, TODAY).state.search.tags, frozenset({"vinyl"}))
        cleared = apply_reading(state, read(clear=frozenset({"area", "tags", "budget"})), OPTIONS, TODAY)
        self.assertEqual(cleared.state.search, ChatSearch())

    def test_unknown_values_are_dropped_with_notes(self):
        turn = apply_reading(None, read(category="Bar", area="Cebu", tags=("romantic", "vinyl")), OPTIONS, TODAY)
        self.assertEqual(turn.state.search, ChatSearch(tags=frozenset({"vinyl"})))
        self.assertEqual(turn.dropped, ('The sheet has no category "Bar".', 'The sheet has no area "Cebu".', 'No spot in the sheet is tagged "romantic".'))

    def test_dates(self):
        weekend = apply_reading(None, read(when="weekend", popups=True), OPTIONS, TODAY)
        self.assertEqual(weekend.state.search, ChatSearch(popups=True, dates=(SAT, SUN)))
        self.assertEqual(apply_reading(weekend.state, read(when="today"), OPTIONS, TODAY).state.search.dates, None)
        for day in (TODAY + timedelta(days=61), TODAY - timedelta(days=1)):
            with self.subTest(day=day):
                turn = apply_reading(None, read(when="date", on_date=day), OPTIONS, TODAY)
                self.assertEqual((turn.state.search.dates, turn.dropped), (None, ("I can only check dates in the next 60 days.",)))

    def test_reset_and_other(self):
        state = ChatState(ChatSearch(category="Cafe"))
        self.assertEqual(apply_reading(state, Reading(intent="reset"), OPTIONS, TODAY), Turn(None, "reset", ()))
        self.assertEqual(apply_reading(state, Reading(intent="other"), OPTIONS, TODAY), Turn(state, "other", ()))
        self.assertEqual(apply_reading(None, Reading(intent="other"), OPTIONS, TODAY), Turn(ChatState(), "other", ()))

    def test_render_results_with_notice_notes_and_summary(self):
        turn = Turn(ChatState(ChatSearch(category="Cafe", area="BGC")), "results", ('The sheet has no area "Cebu".',))
        expected = format_results(search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,))))
        self.assertEqual(render_turn(turn, SPOTS, TODAY, first=True), Screen(
            "\n\n".join((NOTICE_TEXT, 'The sheet has no area "Cebu".', "<i>Searching: Cafe · BGC</i>", expected)),
            ((Button("New search", NEW_SEARCH),),)))

    def test_render_other_kinds_without_notice(self):
        budgeted = ChatState(ChatSearch(budget=Decimal("300"), basis="per person"), pending="amount")
        cases = [
            (Turn(budgeted, "ask_amount", ()), "Under how much? Right now it's up to PHP 300 per person."),
            (Turn(ChatState(ChatSearch(budget=Decimal("300")), pending="amount"), "ask_amount", ()), "Under how much? Right now it's up to PHP 300."),
            (Turn(ChatState(pending="amount"), "ask_amount", ()), ASK_AMOUNT_TEXT),
            (Turn(ChatState(pending="basis"), "ask_basis", ()), ASK_BASIS_TEXT),
            (Turn(None, "reset", ()), RESET_TEXT),
            (Turn(ChatState(), "other", ()), OTHER_TEXT),
        ]
        for turn, text in cases:
            with self.subTest(kind=turn.kind, text=text):
                self.assertEqual(render_turn(turn, SPOTS, TODAY, first=False), Screen(text, ()))

    def test_build_prompt_carries_context_but_no_user_identity(self):
        state = ChatState(ChatSearch(category="Cafe", budget=Decimal("300"), basis="per person"), pending="basis")
        data = json.loads(build_prompt("what about Makati", state, OPTIONS, TODAY))
        self.assertEqual(set(data), {"message", "today", "current_search", "pending_question", "categories", "areas", "tags"})
        self.assertEqual((data["message"], data["today"], data["pending_question"]), ("what about Makati", "2026-12-10 (Thursday)", "basis"))
        self.assertEqual((data["current_search"]["category"], data["current_search"]["budget"]), ("Cafe", "300"))
        self.assertEqual((data["categories"], data["areas"], data["tags"]), (["Cafe", "Gift Shop"], ["BGC", "Makati"], ["coffee", "vinyl"]))
        self.assertIn("on_date", SYSTEM_INSTRUCTION)
        self.assertIn("YYYY-MM-DD", SYSTEM_INSTRUCTION)

    def test_replace_with_only_unknown_tags_keeps_existing_tags(self):
        state = ChatState(ChatSearch(tags=frozenset({"coffee"})))
        turn = apply_reading(state, read(tags=("romantic",), tags_mode="replace"), OPTIONS, TODAY)
        self.assertEqual(turn.state.search.tags, frozenset({"coffee"}))
        self.assertEqual(turn.dropped, ('No spot in the sheet is tagged "romantic".',))

    def test_first_results_reply_fits_telegram_limit(self):
        spots = [make_spot(id=f"S{i}", name=f"Spot {i} " + "x" * 120, category="Cafe", area="BGC",
                           location_detail="y" * 100) for i in range(30)]
        long = "z" * 100
        turn = Turn(ChatState(ChatSearch(category="Cafe")), "results",
                    tuple(f'The sheet has no area "{long}".' for _ in range(3)))
        text = render_turn(turn, spots, TODAY, first=True).text
        self.assertIn("more that fit", text)
        self.assertLessEqual(len(text), 4096)

    def test_parse_reading_rejects_huge_amounts(self):
        for value in (10_000_001, "1e5000", "10000000.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_reading({"intent": "search", "amount": value})
        self.assertEqual(parse_reading({"intent": "search", "amount": 10_000_000}).amount, Decimal(10_000_000))

    def test_render_with_largest_amount_fits_telegram_limit(self):
        spots = [make_spot(id=f"S{i}", name=f"Spot {i}", category="Cafe", area="BGC") for i in range(5)]
        search = ChatSearch(category="Cafe", budget=Decimal(10_000_000), basis="per person")
        turn = Turn(ChatState(search), "results", ("x" * 3000,))
        text = render_turn(turn, spots, TODAY, first=True).text
        self.assertLessEqual(len(text), 4096)

    def test_system_instruction_maps_for_two_to_per_group(self):
        self.assertIn('"for two" or "for both of us" means "per group"', SYSTEM_INSTRUCTION)

    def test_parse_reading_bounds_string_and_tag_lengths(self):
        with self.assertRaises(ValueError):
            parse_reading({"intent": "search", "landmark": "a" * 101})
        with self.assertRaises(ValueError):
            parse_reading({"intent": "search", "tags": [f"t{i}" for i in range(11)]})
        with self.assertRaises(ValueError):
            parse_reading({"intent": "search", "tags": ["a" * 101]})
        parse_reading({"intent": "search", "landmark": "a" * 100})


if __name__ == "__main__":
    unittest.main()


class PriceRangeChatTests(unittest.TestCase):
    def test_parse_min_amount(self):
        reading = parse_reading({"intent": "search", "min_amount": 500, "min_comparison": "over"})
        self.assertEqual((reading.min_amount, reading.min_comparison), (Decimal("500"), "over"))
        for bad in ({"min_amount": -1}, {"min_amount": 10_000_001}, {"min_comparison": "above"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_reading({"intent": "search", **bad})

    def test_apply_range(self):
        turn = apply_reading(
            None,
            read(amount=Decimal("1000"), comparison="up_to", min_amount=Decimal("500"),
                 min_comparison="over", basis="per item"),
            OPTIONS, TODAY,
        )
        self.assertEqual(turn.kind, "results")
        self.assertEqual(
            turn.state.search,
            ChatSearch(budget=Decimal("1000"), inclusive=True, budget_min=Decimal("500"),
                       min_inclusive=False, basis="per item"),
        )

    def test_apply_min_without_basis_asks_basis(self):
        turn = apply_reading(None, read(min_amount=Decimal("500")), OPTIONS, TODAY)
        self.assertEqual((turn.kind, turn.state.pending), ("ask_basis", "basis"))

    def test_new_max_keeps_min(self):
        state = ChatState(ChatSearch(budget_min=Decimal("500"), budget=Decimal("1000"), basis="per item"))
        turn = apply_reading(state, read(amount=Decimal("800")), OPTIONS, TODAY)
        self.assertEqual((turn.state.search.budget, turn.state.search.budget_min), (Decimal("800"), Decimal("500")))

    def test_clear_budget_clears_both_ends(self):
        state = ChatState(ChatSearch(budget=Decimal("1000"), inclusive=False, budget_min=Decimal("500"),
                                     min_inclusive=False, basis="per item"))
        turn = apply_reading(state, read(clear=frozenset({"budget"})), OPTIONS, TODAY)
        self.assertEqual(turn.state.search, ChatSearch())

    def test_budget_word_with_min_only_does_not_ask_amount(self):
        turn = apply_reading(None, read(budget_word=True, min_amount=Decimal("500"), basis="per item"), OPTIONS, TODAY)
        self.assertEqual(turn.kind, "results")

    def test_budget_phrase_ranges(self):
        cases = [
            (ChatSearch(budget_min=Decimal("500"), budget=Decimal("1000"), basis="per item"), "PHP 500–1,000 per item"),
            (ChatSearch(budget_min=Decimal("500"), min_inclusive=False, budget=Decimal("1000"), basis="per item"),
             "over PHP 500, up to PHP 1,000 per item"),
            (ChatSearch(budget_min=Decimal("1500"), basis="per person"), "from PHP 1,500 per person"),
            (ChatSearch(budget_min=Decimal("500"), min_inclusive=False, basis="per item"), "over PHP 500 per item"),
            (ChatSearch(budget=Decimal("1000"), basis="per item"), "up to PHP 1,000 per item"),
        ]
        for search_, phrase in cases:
            with self.subTest(phrase=phrase):
                self.assertEqual(budget_phrase(search_), phrase)

    def test_describe_shows_minimum_only_budget(self):
        self.assertIn("from PHP 1,500 per person", describe(ChatSearch(budget_min=Decimal("1500"), basis="per person"), TODAY))

    def test_to_query_passes_minimum(self):
        query = to_query(ChatSearch(budget_min=Decimal("500"), min_inclusive=False, basis="per item"), TODAY)
        self.assertEqual((query.budget_min, query.min_inclusive), (Decimal("500"), False))

    def test_build_prompt_includes_minimum(self):
        state = ChatState(ChatSearch(budget_min=Decimal("500"), min_inclusive=False, basis="per item"))
        current = json.loads(build_prompt("hi", state, OPTIONS, TODAY))["current_search"]
        self.assertEqual((current["budget_min"], current["min_inclusive"]), ("500", False))
        empty = json.loads(build_prompt("hi", None, OPTIONS, TODAY))["current_search"]
        self.assertIsNone(empty["budget_min"])

    def test_instruction_mentions_min_amount(self):
        for word in ("min_amount", '"over"', '"from"', "1000 but above 500"):
            self.assertIn(word, SYSTEM_INSTRUCTION)


class RenderEscapingTests(unittest.TestCase):
    def test_render_escapes_user_text(self):
        turn = Turn(ChatState(ChatSearch(landmark="<b>x</b>")), "results", ('The sheet has no category "a&b".',))
        text = render_turn(turn, SPOTS, TODAY, first=False).text
        self.assertIn("<i>Searching: anything · near &lt;b&gt;x&lt;/b&gt;</i>", text)
        self.assertIn("a&amp;b", text)


S0 = ChatSearch(category="Cafe", area="Makati")
S1 = ChatSearch(category="Cafe", area="Makati", budget=Decimal("800"))


class QuestionTests(unittest.TestCase):
    def test_question_keeps_state_and_pending(self):
        state = ChatState(S1, pending="basis", shown=S0)
        turn = apply_reading(state, Reading(intent="question"), OPTIONS, TODAY)
        self.assertEqual(turn, Turn(state, "question", ()))
        self.assertEqual(apply_reading(None, Reading(intent="question"), OPTIONS, TODAY), Turn(ChatState(), "question", ()))

    def test_results_set_shown(self):
        turn = apply_reading(None, read(category="Cafe"), OPTIONS, TODAY)
        self.assertEqual(turn.state.shown, turn.state.search)

    def test_ask_basis_keeps_previous_shown(self):
        state = ChatState(S0, shown=S0)
        turn = apply_reading(state, read(amount=Decimal("800")), OPTIONS, TODAY)
        self.assertEqual((turn.kind, turn.state.shown), ("ask_basis", S0))

    def test_turn_search(self):
        state = ChatState(S1, shown=S0)
        self.assertEqual(turn_search(Turn(state, "results", ())), S1)
        self.assertEqual(turn_search(Turn(state, "question", ())), S0)
        self.assertIsNone(turn_search(Turn(ChatState(S1), "question", ())))
        for kind in ("other", "ask_basis", "ask_amount"):
            self.assertIsNone(turn_search(Turn(state, kind, ())))
        self.assertIsNone(turn_search(Turn(None, "reset", ())))

    def test_render_question_without_line(self):
        shown = render_turn(Turn(ChatState(shown=S0), "question", ()), SPOTS, TODAY, first=False)
        self.assertEqual(shown, Screen(QUESTION_DOWN_TEXT, ()))
        none = render_turn(Turn(ChatState(), "question", ()), SPOTS, TODAY, first=False)
        self.assertEqual(none, Screen(OTHER_TEXT, ()))

    def test_render_question_with_line(self):
        screen = render_turn(Turn(ChatState(shown=S0), "question", ()), SPOTS, TODAY, first=False, line="Because <it> fits.")
        self.assertEqual(screen, Screen("Because &lt;it&gt; fits.", ()))

    def test_instruction_defines_question(self):
        self.assertIn('"question"', SYSTEM_INSTRUCTION)
        self.assertIn("why is", SYSTEM_INSTRUCTION)


class RenderLineTests(unittest.TestCase):
    def test_render_results_with_line(self):
        turn = Turn(ChatState(ChatSearch(category="Cafe")), "results", ('The sheet has no area "Cebu".',))
        screen = render_turn(turn, SPOTS, TODAY, first=True, line="Two cafes for you!")
        expected = format_results(search(SPOTS, SpotQuery(categories=frozenset({"Cafe"}), dates=(TODAY,))))
        self.assertEqual(screen.text, "\n\n".join((
            NOTICE_TEXT, 'The sheet has no area "Cebu".', "Two cafes for you!",
            "<i>Searching: Cafe</i>", expected)))
        self.assertEqual(screen.buttons, ((Button("New search", NEW_SEARCH),),))

    def test_render_line_is_escaped(self):
        turn = Turn(ChatState(ChatSearch()), "results", ())
        text = render_turn(turn, SPOTS, TODAY, first=False, line="<a href='x'>y</a> & z").text
        self.assertTrue(text.startswith("&lt;a href='x'&gt;y&lt;/a&gt; &amp; z\n\n<i>Searching"))

    def test_render_other_with_line(self):
        self.assertEqual(render_turn(Turn(ChatState(), "other", ()), SPOTS, TODAY, first=False, line="Hi there!"),
                         Screen("Hi there!", ()))

    def test_line_ignored_for_fixed_kinds(self):
        turn = Turn(ChatState(pending="basis"), "ask_basis", ())
        self.assertEqual(render_turn(turn, SPOTS, TODAY, first=False, line="x").text, ASK_BASIS_TEXT)


class FreshBudgetTests(unittest.TestCase):
    def test_fresh_budget_keeps_basis_unless_restated(self):
        state = ChatState(ChatSearch(budget=Decimal("1000"), budget_min=Decimal("500"), basis="per item"))
        turn = apply_reading(state, read(clear=frozenset({"budget"}), amount=Decimal("500")), OPTIONS, TODAY)
        self.assertEqual(turn.kind, "results")
        self.assertEqual((turn.state.search.budget, turn.state.search.budget_min, turn.state.search.basis),
                         (Decimal("500"), None, "per item"))

    def test_clearing_budget_alone_still_clears_basis(self):
        state = ChatState(ChatSearch(budget=Decimal("1000"), basis="per item"))
        turn = apply_reading(state, read(clear=frozenset({"budget"})), OPTIONS, TODAY)
        self.assertIsNone(turn.state.search.basis)
