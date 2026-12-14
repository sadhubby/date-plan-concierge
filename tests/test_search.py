import unittest
from datetime import date
from decimal import Decimal

from date_plan_concierge.matching import spot_tags
from date_plan_concierge.search import Match, SpotQuery, search
from tests.factories import make_spot

SAT = date(2026, 12, 5)
SUN = date(2026, 12, 6)


class SearchTests(unittest.TestCase):
    def test_no_filters_returns_active_spots_in_sheet_order(self):
        a, closed, c = make_spot(id="A"), make_spot(id="B", status="Closed"), make_spot(id="C")
        result = search([a, closed, c], SpotQuery())
        self.assertEqual([m.spot for m in result.matches], [a, c])
        self.assertTrue(all(m.price is None and m.notes == () for m in result.matches))
        self.assertEqual(result.needs_check, ())

    def test_spot_tags_ignores_case_spacing_and_empty_fragments(self):
        self.assertEqual(spot_tags(make_spot(tags="Arts , Crafts,")), frozenset({"arts", "crafts"}))
        self.assertEqual(spot_tags(make_spot(tags="")), frozenset())

    def test_tags_match_whole_tags_only(self):
        crafty = make_spot(id="A", tags="Arts , Crafts,")
        untagged = make_spot(id="B", tags="")
        self.assertEqual([m.spot for m in search([crafty, untagged], SpotQuery(tags_any=frozenset({"Crafts"}))).matches], [crafty])
        self.assertEqual(search([crafty], SpotQuery(tags_any=frozenset({"art"}))).matches, ())

    def test_category_area_and_landmark_filters(self):
        cafe_bgc = make_spot(id="A", category="Cafe", area="BGC")
        gift_rockwell = make_spot(id="B", category="Gift Shop", area="Makati", location_detail="Power Plant Mall, Rockwell Center")
        spots = [cafe_bgc, gift_rockwell]
        self.assertEqual([m.spot for m in search(spots, SpotQuery(categories=frozenset({"gift shop", "Food"}))).matches], [gift_rockwell])
        self.assertEqual([m.spot for m in search(spots, SpotQuery(area="bgc")).matches], [cafe_bgc])
        self.assertEqual([m.spot for m in search(spots, SpotQuery(landmark="Rockwell")).matches], [gift_rockwell])

    def test_empty_filter_values_mean_no_filter(self):
        spots = [make_spot(id="A", tags="food"), make_spot(id="B", category="Activity")]
        query = SpotQuery(categories=frozenset(), tags_any=frozenset(), dates=())
        self.assertEqual([m.spot for m in search(spots, query).matches], spots)

    def test_bare_string_collections_raise_type_error(self):
        with self.assertRaises(TypeError):
            SpotQuery(categories="Cafe")
        with self.assertRaises(TypeError):
            SpotQuery(tags_any="food")

    def test_blank_filter_values_mean_no_filter(self):
        spots = [make_spot(id="A", tags="food"), make_spot(id="B", category="Activity")]
        for query in (
            SpotQuery(area="  "),
            SpotQuery(landmark=" "),
            SpotQuery(tags_any=frozenset({"", "  "})),
            SpotQuery(categories=frozenset({" "})),
        ):
            self.assertEqual([m.spot for m in search(spots, query).matches], spots)

    def test_budget_groups_definite_possible_and_needs_check(self):
        possible = make_spot(id="P", max_spend_php=Decimal("900"))
        definite = make_spot(id="D", max_spend_php=Decimal("400"))
        over = make_spot(id="O", min_spend_php=Decimal("600"), max_spend_php=Decimal("900"))
        other_basis = make_spot(id="X", spend_basis="per person")
        unpriced = make_spot(id="U", min_spend_php=None, max_spend_php=None)
        query = SpotQuery(budget=Decimal("500"), basis="Per Item", budget_inclusive=False)
        result = search([possible, definite, over, other_basis, unpriced], query)
        self.assertEqual(result.matches, (
            Match(definite, "definite", ()),
            Match(possible, "possible", ("price range crosses budget",)),
        ))
        self.assertEqual(result.needs_check, (
            Match(other_basis, "incomparable", ("requested basis is Per Item, recorded basis is per person",)),
            Match(unpriced, "unknown", ("price not recorded",)),
        ))

    def test_budget_without_basis_raises(self):
        for basis in (None, "", "   "):
            with self.assertRaises(ValueError):
                SpotQuery(budget=Decimal("500"), basis=basis)

    def test_query_with_minimum_requires_basis(self):
        with self.assertRaises(ValueError):
            SpotQuery(budget_min=Decimal("500"))

    def test_search_minimum_notes(self):
        crosses_min = make_spot(id="A", min_spend_php=Decimal("400"), max_spend_php=Decimal("800"))
        crosses_max = make_spot(id="B", min_spend_php=Decimal("600"), max_spend_php=Decimal("1200"))
        query = SpotQuery(budget=Decimal("1000"), basis="per item", budget_min=Decimal("500"))
        notes = {m.spot.id: m.notes for m in search([crosses_min, crosses_max], query).matches}
        self.assertEqual(notes["A"], ("price range crosses your minimum",))
        self.assertEqual(notes["B"], ("price range crosses budget",))

    def test_dates_filter_popups_but_not_permanent_spots(self):
        permanent = make_spot(id="A")
        covering = make_spot(id="B", is_temporary=True, start_date=SAT, end_date=SAT)
        start_only = make_spot(id="C", is_temporary=True, start_date=SAT)
        outside = make_spot(id="D", category="Market/Pop-up", start_date=date(2026, 12, 7), end_date=date(2026, 12, 8))
        spots = [permanent, covering, start_only, outside]
        self.assertEqual([m.spot for m in search(spots, SpotQuery(dates=(SAT, SUN))).matches], [permanent, covering])
        self.assertEqual([m.spot for m in search(spots, SpotQuery(dates=(SAT, SUN), popups_only=True)).matches], [covering])

    def test_undated_popup_passes_when_no_dates_requested(self):
        popup = make_spot(is_temporary=True)
        self.assertEqual([m.spot for m in search([popup], SpotQuery(popups_only=True)).matches], [popup])
