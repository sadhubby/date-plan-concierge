import unittest
from datetime import date, datetime, timezone

from date_plan_concierge.chat_logic import ChatSearch, ChatState
from date_plan_concierge.cloud_store import (
    UpstashChatMemory,
    UpstashRateLimits,
    UpstashSpotSource,
)
from date_plan_concierge.upstash import StoreUnavailable
from tests.factories import make_spot
from tests.fake_upstash import FakeRedis, client_for


class Clock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


STATE = ChatState(ChatSearch(category="Cafe"), pending="basis")


class UpstashChatMemoryTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.fake = FakeRedis(self.clock)
        self.memory = UpstashChatMemory(client_for(self.fake))

    def test_memory_round_trip_and_expiry(self):
        self.memory.put(1, STATE)
        set_command = [c for c in self.fake.commands if c[0] == "SET"][0]
        self.assertEqual(set_command[0:2], ["SET", "dpc:chat:1"])
        self.assertEqual(set_command[3:], ["EX", "1800"])
        self.clock.now = 1799
        self.assertEqual(self.memory.get(1), STATE)
        self.clock.now = 1800
        self.assertIsNone(self.memory.get(1))
        self.memory.put(2, STATE)
        self.memory.clear(2)
        self.assertIsNone(self.memory.get(2))

    def test_memory_bad_value_is_dropped(self):
        self.fake.values["dpc:chat:1"] = "not json"
        self.assertIsNone(self.memory.get(1))
        self.assertNotIn("dpc:chat:1", self.fake.values)


class UpstashRateLimitsTests(unittest.TestCase):
    def make(self, **limits):
        self.clock = Clock()
        self.today = date(2026, 12, 14)
        self.fake = FakeRedis(self.clock)
        defaults = {"per_chat_per_hour": 100, "per_minute": 100, "per_day": 100}
        return UpstashRateLimits(
            client_for(self.fake),
            **{**defaults, **limits},
            clock=self.clock,
            today_fn=lambda: self.today,
        )

    def test_per_chat_limit_fixed_window(self):
        limits = self.make(per_chat_per_hour=2)
        self.assertEqual([limits.try_acquire(1) for _ in range(3)], [True, True, False])
        self.assertTrue(limits.try_acquire(2))
        self.clock.now = 3600
        self.assertTrue(limits.try_acquire(1))

    def test_minute_and_day_limits(self):
        limits = self.make(per_minute=2)
        self.assertEqual(
            [limits.try_acquire(1), limits.try_acquire(2), limits.try_acquire(3)],
            [True, True, False],
        )
        self.clock.now = 60
        self.assertTrue(limits.try_acquire(3))

        limits = self.make(per_day=2)
        self.assertEqual([limits.try_acquire(i) for i in range(3)], [True, True, False])
        self.today = date(2026, 12, 15)
        self.assertTrue(limits.try_acquire(9))

    def test_refused_attempts_do_not_count(self):
        limits = self.make(per_minute=1)
        self.assertTrue(limits.try_acquire(1))
        incr_before = sum(1 for c in self.fake.commands if c[0] == "INCR")
        self.assertFalse(limits.try_acquire(2))
        incr_after = sum(1 for c in self.fake.commands if c[0] == "INCR")
        self.assertEqual(incr_after, incr_before)
        self.assertEqual(self.fake.values["dpc:rl:min:0"], "1")

    def test_every_counter_gets_an_expiry(self):
        limits = self.make()
        self.assertTrue(limits.try_acquire(7))
        keys = [k for k in self.fake.values if k.startswith("dpc:rl:")]
        self.assertEqual(
            sorted(keys),
            ["dpc:rl:chat:7:0", "dpc:rl:day:2026-12-14", "dpc:rl:min:0"],
        )
        self.assertEqual(self.fake.ttl("dpc:rl:chat:7:0"), 3600)
        self.assertEqual(self.fake.ttl("dpc:rl:min:0"), 60)
        self.assertEqual(self.fake.ttl("dpc:rl:day:2026-12-14"), 172800)


class UpstashSpotSourceTests(unittest.TestCase):
    def test_spot_source_round_trip_and_missing(self):
        fake = FakeRedis()
        source = UpstashSpotSource(client_for(fake))
        with self.assertRaises(StoreUnavailable):
            source.load()
        self.assertIsNone(source.synced_at())
        spots = [make_spot(), make_spot(id="SP-0002")]
        when = datetime(2026, 12, 14, 4, 0, tzinfo=timezone.utc)
        source.save(spots, when)
        self.assertEqual(source.load(), spots)
        self.assertEqual(source.synced_at(), when)
        self.assertEqual([c[0] for c in fake.commands].count("SET"), 1)
        self.assertNotIn("dpc:spots", fake.expires)
        fake.values["dpc:spots"] = "corrupt"
        with self.assertRaises(StoreUnavailable):
            source.load()


class FailClosedTests(unittest.TestCase):
    def test_failures_fail_closed(self):
        fake = FakeRedis()
        fake.fail = "http500"
        client = client_for(fake)
        memory = UpstashChatMemory(client)
        limits = UpstashRateLimits(client, today_fn=lambda: date(2026, 12, 14))
        source = UpstashSpotSource(client)
        calls = {
            "get": lambda: memory.get(1),
            "put": lambda: memory.put(1, STATE),
            "clear": lambda: memory.clear(1),
            "try_acquire": lambda: limits.try_acquire(1),
            "load": source.load,
        }
        for name, call in calls.items():
            with self.subTest(call=name):
                with self.assertRaises(StoreUnavailable):
                    call()


if __name__ == "__main__":
    unittest.main()
