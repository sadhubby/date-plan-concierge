import json
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

from date_plan_concierge.chat_logic import ChatSearch, ChatState
from date_plan_concierge.codec import (
    snapshot_from_json,
    snapshot_to_json,
    spot_from_dict,
    spot_to_dict,
    state_from_dict,
    state_to_dict,
)
from tests.factories import make_spot

SPOTS = [
    make_spot(),
    make_spot(
        id="SP-0002",
        min_spend_php=Decimal("150.50"),
        max_spend_php=Decimal("900"),
        is_temporary=True,
        start_date=date(2026, 12, 19),
        end_date=date(2026, 12, 20),
        last_verified_on=date(2026, 12, 1),
        tags="vinyl, coffee",
    ),
    make_spot(id="SP-0003", min_spend_php=None, max_spend_php=None),
]


class CodecTests(unittest.TestCase):
    def test_spot_round_trip(self):
        for spot in SPOTS:
            with self.subTest(spot=spot.id):
                data = spot_to_dict(spot)
                json.dumps(data)  # must be JSON-serialisable
                self.assertEqual(spot_from_dict(data), spot)

    def test_state_round_trip(self):
        full = ChatState(
            ChatSearch(
                category="Cafe",
                area="BGC",
                landmark="Rockwell",
                tags=frozenset({"vinyl", "coffee"}),
                popups=True,
                dates=(date(2026, 12, 19), date(2026, 12, 20)),
                budget=Decimal("300"),
                basis="per person",
                inclusive=False,
            ),
            pending="basis",
        )
        for state in (full, ChatState()):
            with self.subTest(state=state):
                data = state_to_dict(state)
                json.dumps(data)
                self.assertEqual(state_from_dict(data), state)
        self.assertEqual(state_to_dict(full)["search"]["tags"], ["coffee", "vinyl"])

    def test_snapshot_round_trip(self):
        synced_at = datetime(2026, 12, 14, 3, 30, tzinfo=timezone.utc)
        spots, when = snapshot_from_json(snapshot_to_json(SPOTS, synced_at))
        self.assertEqual((spots, when), (SPOTS, synced_at))

    def test_invalid_shapes_raise_value_error(self):
        good_spot = spot_to_dict(SPOTS[0])
        missing_id = {k: v for k, v in good_spot.items() if k != "id"}
        good_state = state_to_dict(ChatState())
        cases = [
            ("snapshot", "not json"),
            ("snapshot", "[]"),
            ("snapshot", json.dumps({"synced_at": "2026-12-14T00:00:00+00:00"})),
            ("spot", missing_id),
            ("state", {**good_state, "search": {**good_state["search"], "budget": "lots"}}),
            ("state", {**good_state, "search": {**good_state["search"], "dates": "today"}}),
            ("state", {**good_state, "search": {**good_state["search"], "tags": "vinyl"}}),
        ]
        decoders = {
            "snapshot": snapshot_from_json,
            "spot": spot_from_dict,
            "state": state_from_dict,
        }
        for kind, value in cases:
            with self.subTest(kind=kind, value=value):
                with self.assertRaises(ValueError):
                    decoders[kind](value)


if __name__ == "__main__":
    unittest.main()


class CodecMinimumTests(unittest.TestCase):
    def test_state_round_trips_minimum(self):
        state = ChatState(ChatSearch(budget_min=Decimal("500"), min_inclusive=False, basis="per item"))
        self.assertEqual(state_from_dict(json.loads(json.dumps(state_to_dict(state)))), state)

    def test_old_state_without_minimum_loads(self):
        data = state_to_dict(ChatState(ChatSearch(budget=Decimal("300"), basis="per person")))
        del data["search"]["budget_min"]
        del data["search"]["min_inclusive"]
        loaded = state_from_dict(data)
        self.assertEqual((loaded.search.budget_min, loaded.search.min_inclusive), (None, True))


class CodecMapLinkTests(unittest.TestCase):
    def test_snapshot_without_map_link_loads(self):
        data = spot_to_dict(make_spot(map_link="https://x"))
        del data["map_link"]
        self.assertEqual(spot_from_dict(data).map_link, "")

    def test_spot_round_trips_map_link(self):
        spot = make_spot(map_link="https://x")
        self.assertEqual(spot_from_dict(spot_to_dict(spot)), spot)

    def test_snapshot_with_unknown_field_rejected(self):
        data = spot_to_dict(make_spot())
        data["surprise"] = "x"
        with self.assertRaises(ValueError):
            spot_from_dict(data)


class CodecShownTests(unittest.TestCase):
    def test_state_round_trips_shown(self):
        state = ChatState(ChatSearch(budget=Decimal("800")), pending="basis",
                          shown=ChatSearch(category="Cafe", budget_min=Decimal("500"), basis="per item"))
        self.assertEqual(state_from_dict(json.loads(json.dumps(state_to_dict(state)))), state)

    def test_old_state_without_shown_loads(self):
        data = state_to_dict(ChatState(ChatSearch(category="Cafe")))
        del data["shown"]
        self.assertIsNone(state_from_dict(data).shown)
