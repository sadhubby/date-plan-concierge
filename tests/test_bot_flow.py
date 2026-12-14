import unittest
from datetime import date
from decimal import Decimal

from date_plan_concierge.bot_flow import (
    NEW_SEARCH,
    Button,
    Choices,
    Screen,
    build_query,
    handle_tap,
    start_screen,
)
from date_plan_concierge.bot_text import STALE_TEXT, WELCOME_TEXT, format_results
from date_plan_concierge.search import SpotQuery, search
from tests.factories import make_spot

TODAY = date(2026, 12, 10)  # Thursday
SAT = date(2026, 12, 12)
SUN = date(2026, 12, 13)

cafe_bgc = make_spot(id="C1", name="Kape Co", category="Cafe", area="BGC")
food_mak = make_spot(id="F1", name="Grill", category="Food", area="Makati")
cafe_mak = make_spot(id="C2", name="Brew", category="Cafe", area="Makati")
gift_mak = make_spot(id="G1", name="Gifts", category="Gift Shop", area="Makati")
closed = make_spot(id="A1", category="Activity", status="Closed")
SPOTS = [cafe_bgc, food_mak, cafe_mak, gift_mak, closed]


def labels(screen):
    return [b.label for row in screen.buttons for b in row]


def button(screen, label):
    for row in screen.buttons:
        for b in row:
            if b.label == label:
                return b
    raise AssertionError(f"no button {label!r} in {labels(screen)}")


def tap(screen, label, spots, today=TODAY):
    return handle_tap(button(screen, label).data, spots, today)


def stale(spots, today=TODAY):
    return Screen(STALE_TEXT + "\n\n" + WELCOME_TEXT, start_screen(spots, today).buttons)


today_fair = make_spot(
    id="P1",
    name="Paper Fair",
    category="Market/Pop-up",
    area="Makati",
    start_date=TODAY,
    end_date=TODAY,
)
weekend_market = make_spot(
    id="P2",
    name="Night Market",
    category="Market/Pop-up",
    area="Manila",
    start_date=SAT,
    end_date=SUN,
)


class BotFlowTests(unittest.TestCase):
    def test_start_screen_lists_categories_in_sheet_order_then_anything(self):
        screen = start_screen(SPOTS, TODAY)
        self.assertEqual(screen.text, WELCOME_TEXT)
        self.assertEqual(labels(screen), ["Cafe", "Food", "Gift Shop", "Anything"])

    def test_popups_button_replaces_the_sheet_popup_category(self):
        fair = make_spot(
            id="P1",
            name="Paper Fair",
            category="Market/Pop-up",
            area="Makati",
            start_date=TODAY,
            end_date=TODAY,
        )
        self.assertEqual(
            labels(start_screen(SPOTS + [fair], TODAY)),
            ["Cafe", "Food", "Gift Shop", "Pop-ups", "Anything"],
        )

    def test_category_with_only_expired_popups_gets_no_button(self):
        old = make_spot(
            id="W1",
            category="Workshop",
            is_temporary=True,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 2),
        )
        self.assertNotIn("Workshop", labels(start_screen(SPOTS + [old], TODAY)))

    def test_no_limit_flow_lists_category_areas_then_results(self):
        where = tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS)
        self.assertEqual(
            (where.text, labels(where)), ("Where?", ["BGC", "Makati", "Anywhere"])
        )
        budget = tap(where, "BGC", SPOTS)
        self.assertEqual(
            (budget.text, labels(budget)),
            ("Budget?", ["No limit", "Per person", "Per item", "Per group"]),
        )
        results = tap(budget, "No limit", SPOTS)
        expected = search(
            SPOTS,
            SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,)),
        )
        self.assertEqual(results.text, format_results(expected))
        self.assertEqual(results.buttons, ((Button("New search", NEW_SEARCH),),))

    def test_budget_flow_uses_basis_and_amount(self):
        budget = tap(tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS), "Anywhere", SPOTS)
        amount = tap(budget, "Per item", SPOTS)
        self.assertEqual(
            (amount.text, labels(amount)),
            (
                "Up to how much, per item?",
                ["Up to 300", "Up to 500", "Up to 1,000", "Up to 2,000"],
            ),
        )
        results = tap(amount, "Up to 500", SPOTS)
        expected = search(
            SPOTS,
            SpotQuery(
                categories=frozenset({"Cafe"}),
                dates=(TODAY,),
                basis="per item",
                budget=Decimal("500"),
            ),
        )
        self.assertEqual(results.text, format_results(expected))

    def test_popups_flow_asks_when_and_filters_by_weekend(self):
        today_fair = make_spot(
            id="P1",
            name="Paper Fair",
            category="Market/Pop-up",
            area="Makati",
            start_date=TODAY,
            end_date=TODAY,
        )
        night = make_spot(
            id="P2",
            name="Night Market",
            category="Market/Pop-up",
            area="Manila",
            start_date=SAT,
            end_date=SUN,
        )
        spots = SPOTS + [today_fair, night]
        when = tap(start_screen(spots, TODAY), "Pop-ups", spots)
        self.assertEqual((when.text, labels(when)), ("When?", ["Today", "This weekend"]))
        where = tap(when, "This weekend", spots)
        self.assertEqual(labels(where), ["Manila", "Anywhere"])
        results = tap(tap(where, "Anywhere", spots), "No limit", spots)
        self.assertIn("Night Market", results.text)
        self.assertNotIn("Paper Fair", results.text)

    def test_popups_button_hidden_without_a_current_popup(self):
        expired = make_spot(
            id="P5",
            category="Market/Pop-up",
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 2),
        )
        undated = make_spot(id="P6", category="Workshop", is_temporary=True)
        self.assertNotIn("Pop-ups", labels(start_screen(SPOTS + [expired, undated], TODAY)))

    def test_when_step_offers_only_dates_with_popups(self):
        spots = SPOTS + [weekend_market]
        when = tap(start_screen(spots, TODAY), "Pop-ups", spots)
        self.assertEqual((when.text, labels(when)), ("When?", ["This weekend"]))
        both = SPOTS + [today_fair, weekend_market]
        today_data = button(tap(start_screen(both, TODAY), "Pop-ups", both), "Today").data
        self.assertEqual(handle_tap(today_data, spots, TODAY), stale(spots))

    def test_build_query_passes_today_outside_popups(self):
        self.assertEqual(build_query(Choices(), TODAY), SpotQuery(dates=(TODAY,)))
        self.assertEqual(
            build_query(Choices(category="Cafe", area="BGC"), TODAY),
            SpotQuery(categories=frozenset({"Cafe"}), area="BGC", dates=(TODAY,)),
        )
        self.assertEqual(
            build_query(Choices(popups=True, when="today"), TODAY),
            SpotQuery(popups_only=True, dates=(TODAY,)),
        )
        self.assertEqual(
            build_query(Choices(popups=True, when="weekend"), TODAY),
            SpotQuery(popups_only=True, dates=(SAT, SUN)),
        )
        self.assertEqual(
            build_query(Choices(basis="per item", budget=Decimal("500")), TODAY),
            SpotQuery(dates=(TODAY,), basis="per item", budget=Decimal("500")),
        )

    def test_expired_popup_hidden_under_category_running_one_shown(self):
        expired = make_spot(
            id="P3",
            name="Old Cafe Popup",
            category="Cafe",
            is_temporary=True,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 2),
        )
        running = make_spot(
            id="P4",
            name="Cafe Popup",
            category="Cafe",
            is_temporary=True,
            start_date=TODAY,
            end_date=TODAY,
        )
        spots = [expired, running]
        results = tap(
            tap(tap(start_screen(spots, TODAY), "Cafe", spots), "Anywhere", spots),
            "No limit",
            spots,
        )
        self.assertIn("<b>Cafe Popup</b> · BGC", results.text)
        self.assertNotIn("Old Cafe Popup", results.text)

    def test_new_search_returns_start_screen(self):
        self.assertEqual(handle_tap(NEW_SEARCH, SPOTS, TODAY), start_screen(SPOTS, TODAY))

    def test_stale_category_tap_restarts(self):
        cafe_data = button(start_screen([cafe_bgc], TODAY), "Cafe").data
        screen = handle_tap(cafe_data, [food_mak], TODAY)
        self.assertEqual(
            screen,
            Screen(
                STALE_TEXT + "\n\n" + WELCOME_TEXT,
                start_screen([food_mak], TODAY).buttons,
            ),
        )

    def test_area_no_longer_in_snapshot_restarts(self):
        where = tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS)
        spots = [food_mak, cafe_mak]
        self.assertEqual(handle_tap(button(where, "BGC").data, spots, TODAY), stale(spots))

    def test_popups_token_without_popups_restarts(self):
        spots = SPOTS + [today_fair]
        data = button(start_screen(spots, TODAY), "Pop-ups").data
        self.assertEqual(handle_tap(data, SPOTS, TODAY), stale(SPOTS))

    def test_amount_after_no_limit_restarts(self):
        budget = tap(tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS), "Anywhere", SPOTS)
        data = button(budget, "No limit").data + ".500"
        self.assertEqual(handle_tap(data, SPOTS, TODAY), stale(SPOTS))

    def test_wrong_version_restarts(self):
        data = button(start_screen(SPOTS, TODAY), "Cafe").data
        self.assertTrue(data.startswith("1."))
        self.assertEqual(handle_tap("2" + data[1:], SPOTS, TODAY), stale(SPOTS))

    def test_extra_token_after_complete_search_restarts(self):
        budget = tap(tap(start_screen(SPOTS, TODAY), "Cafe", SPOTS), "Anywhere", SPOTS)
        data = button(tap(budget, "Per item", SPOTS), "Up to 500").data + ".a"
        self.assertEqual(handle_tap(data, SPOTS, TODAY), stale(SPOTS))

    def test_malformed_data_restarts(self):
        cafe_data = button(start_screen(SPOTS, TODAY), "Cafe").data
        for data in ("", "garbage", "x" * 64, "\x00", cafe_data + "junk"):
            with self.subTest(data=data):
                self.assertEqual(
                    handle_tap(data, SPOTS, TODAY).text,
                    STALE_TEXT + "\n\n" + WELCOME_TEXT,
                )

    def test_callback_data_fits_64_bytes_for_long_names(self):
        spot = make_spot(
            name="Clay Corner",
            min_spend_php=Decimal("100"),
            max_spend_php=Decimal("500"),
            spend_basis="per group",
            category="Handmade Ceramics & Pottery Studios — Weekend Édition Ñ" * 2,
            area="Parañaque City South Coastal Road District Área Ñ" * 2,
        )
        spots = [spot]
        screens = [start_screen(spots, TODAY)]
        for label in (spot.category, spot.area, "Per group", "Up to 2,000"):
            screens.append(tap(screens[-1], label, spots))
        for screen in screens:
            for b in (b for row in screen.buttons for b in row):
                self.assertLessEqual(len(b.data.encode("utf-8")), 64, b.label)
        self.assertIn("Clay Corner", screens[-1].text)  # the round trip reached the results
        self.assertEqual(screens[-1].buttons, ((Button("New search", NEW_SEARCH),),))


if __name__ == "__main__":
    unittest.main()
