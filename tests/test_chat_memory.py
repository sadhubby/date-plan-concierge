import unittest
from datetime import date, timedelta

from date_plan_concierge.chat_logic import ChatState
from date_plan_concierge.chat_memory import ChatMemory, RateLimits


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ChatMemoryTests(unittest.TestCase):
    def test_memory_expires_after_ttl(self) -> None:
        clock = Clock()
        memory = ChatMemory(clock=clock)
        state = ChatState(pending="basis")
        memory.put(1, state)
        clock.now = 1799
        self.assertEqual(memory.get(1), state)
        clock.now = 1800
        self.assertIsNone(memory.get(1))

    def test_clear_and_separate_chats(self) -> None:
        memory = ChatMemory(clock=Clock())
        first, second = ChatState(pending="basis"), ChatState(pending="amount")
        memory.put(1, first)
        memory.put(2, second)
        self.assertEqual(memory.get(1), first)
        self.assertEqual(memory.get(2), second)
        memory.clear(1)
        self.assertIsNone(memory.get(1))
        self.assertEqual(memory.get(2), second)

    def test_expired_entries_are_purged_on_put(self) -> None:
        clock = Clock()
        memory = ChatMemory(clock=clock)
        for chat_id in (1, 2, 3):
            memory.put(chat_id, ChatState(pending="basis"))
        clock.now = 1800
        memory.put(4, ChatState(pending="basis"))
        self.assertEqual(len(memory), 1)


class RateLimitsTests(unittest.TestCase):
    def test_per_chat_limit(self) -> None:
        clock = Clock()
        limits = RateLimits(
            per_chat_per_hour=2, per_minute=100, per_day=100, clock=clock
        )
        self.assertTrue(limits.try_acquire(1))
        self.assertTrue(limits.try_acquire(1))
        self.assertFalse(limits.try_acquire(1))
        self.assertTrue(limits.try_acquire(2))
        clock.now = 3599
        self.assertFalse(limits.try_acquire(1))
        clock.now = 3600
        self.assertTrue(limits.try_acquire(1))

    def test_stale_and_refused_chats_are_not_tracked(self) -> None:
        clock = Clock()
        limits = RateLimits(per_minute=100, per_day=100, clock=clock)
        for chat_id in (1, 2, 3):
            limits.try_acquire(chat_id)
        self.assertEqual(len(limits), 3)
        clock.now = 3600
        limits.try_acquire(4)
        self.assertEqual(len(limits), 1)
        refusing = RateLimits(per_minute=1, clock=Clock())
        refusing.try_acquire(1)
        self.assertFalse(refusing.try_acquire(2))
        self.assertEqual(len(refusing), 1)

    def test_global_per_minute_limit(self) -> None:
        clock = Clock()
        limits = RateLimits(per_minute=2, clock=clock)
        self.assertTrue(limits.try_acquire(1))
        self.assertTrue(limits.try_acquire(2))
        self.assertFalse(limits.try_acquire(3))
        clock.now = 60
        self.assertTrue(limits.try_acquire(3))

    def test_global_per_day_limit_resets_on_new_day(self) -> None:
        today = [date(2026, 12, 14)]
        limits = RateLimits(
            per_minute=100, per_day=2, clock=Clock(), today_fn=lambda: today[0]
        )
        self.assertTrue(limits.try_acquire(1))
        self.assertTrue(limits.try_acquire(2))
        self.assertFalse(limits.try_acquire(3))
        today[0] += timedelta(days=1)
        self.assertTrue(limits.try_acquire(3))

    def test_refused_attempts_do_not_count(self) -> None:
        clock = Clock()
        limits = RateLimits(per_minute=1, clock=clock)
        self.assertTrue(limits.try_acquire(1))
        self.assertFalse(limits.try_acquire(2))
        clock.now = 60
        self.assertTrue(limits.try_acquire(2))
        self.assertFalse(limits.try_acquire(3))


if __name__ == "__main__":
    unittest.main()
