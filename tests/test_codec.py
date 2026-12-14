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
