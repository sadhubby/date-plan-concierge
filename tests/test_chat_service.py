import asyncio
import json
import unittest
from datetime import date
from decimal import Decimal
from unittest import mock

from date_plan_concierge.bot_flow import Screen
from date_plan_concierge.bot_text import (
    AI_DOWN_TEXT,
    ASK_AMOUNT_TEXT,
    BUSY_TEXT,
    NOTICE_TEXT,
    OTHER_TEXT,
    QUESTION_DOWN_TEXT,
    RESET_TEXT,
    format_results,
)
from date_plan_concierge.chat_logic import ChatSearch, ChatState
from date_plan_concierge.chat_memory import ChatMemory, RateLimits
from date_plan_concierge.cloud_store import UpstashRateLimits
from date_plan_concierge.chat_service import (
    DEFAULT_GEMINI_MODEL,
    ChatService,
    build_chat_service,
)
from date_plan_concierge.gemini_reader import ReaderUnavailable
from date_plan_concierge.search import SpotQuery, search
from tests.factories import make_spot

TODAY = date(2026, 12, 10)

SPOTS = [
    make_spot(id="C1", name="Kape Co", category="Cafe", area="BGC", tags="coffee, vinyl"),
    make_spot(id="C2", name="Brew", category="Cafe", area="Makati", tags="Vinyl"),
    make_spot(id="G1", name="Gifts", category="Gift Shop", area="Makati", tags=""),
    make_spot(id="X1", category="Activity", area="Manila", status="Closed", tags="karaoke"),
]


class FakeReader:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.prompts = []

    async def read(self, prompt):
        self.prompts.append(prompt)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class ChatServiceTests(unittest.IsolatedAsyncioTestCase):
    def make(self, *outcomes, **limit_args):
        self.reader = FakeReader(*outcomes)
        self.memory = ChatMemory(clock=lambda: 0.0)
        limits = RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY, **limit_args)
        return ChatService(self.reader, self.memory, limits)

    async def test_conversation_asks_then_searches_with_notice_only_first(self):
        service = self.make(
            {"intent": "search", "category": "Cafe", "area": "BGC", "budget_word": True},
            {"intent": "search", "amount": 300, "basis": "per person"},
        )
        first = await service.reply(1, "cheap cafe in BGC", SPOTS, TODAY)
        self.assertTrue(first.text.startswith(NOTICE_TEXT))
        self.assertTrue(first.text.endswith(ASK_AMOUNT_TEXT))
        second = await service.reply(1, "300 per person", SPOTS, TODAY)
        expected = search(
            SPOTS,
            SpotQuery(
                categories=frozenset({"Cafe"}),
                area="BGC",
                budget=Decimal("300"),
                basis="per person",
                dates=(TODAY,),
            ),
        )
        self.assertEqual(
            second.text,
            "<i>Searching: Cafe · BGC · up to PHP 300 per person</i>\n\n" + format_results(expected),
        )
        self.assertEqual(json.loads(self.reader.prompts[1])["current_search"]["category"], "Cafe")

    async def test_reader_failure_replies_ai_down_keeps_state_and_logs_without_text(self):
        service = self.make(ReaderUnavailable("TimeoutError"))
        state = ChatState(ChatSearch(category="Cafe"))
        self.memory.put(1, state)
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING") as logs:
            reply = await service.reply(1, "secret plans with Ana", SPOTS, TODAY)
        self.assertEqual(reply, Screen(AI_DOWN_TEXT, ()))
        self.assertEqual(self.memory.get(1), state)
        self.assertNotIn("secret plans with Ana", "\n".join(logs.output))
        self.assertIn("TimeoutError", "\n".join(logs.output))

    async def test_put_failure_still_replies(self):
        from date_plan_concierge.upstash import StoreUnavailable

        class FailingPut(ChatMemory):
            def put(self, chat_id, state):
                raise StoreUnavailable("HTTP 500")

        reader = FakeReader({"intent": "search", "category": "Cafe"})
        limits = RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY)
        service = ChatService(reader, FailingPut(clock=lambda: 0.0), limits)
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING") as logs:
            reply = await service.reply(1, "cafe please, secret words", SPOTS, TODAY)
        self.assertTrue(reply.text.startswith(NOTICE_TEXT))
        self.assertIn("Searching: Cafe", reply.text)
        self.assertNotIn("secret words", "\n".join(logs.output))
        self.assertIn("Could not save chat state", "\n".join(logs.output))

    async def test_forget_failure_is_ignored(self):
        from date_plan_concierge.upstash import StoreUnavailable

        class FailingClear(ChatMemory):
            def clear(self, chat_id):
                raise StoreUnavailable("HTTP 500")

        limits = RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY)
        service = ChatService(FakeReader(), FailingClear(clock=lambda: 0.0), limits)
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING"):
            service.forget(1)

    async def test_invalid_reading_replies_ai_down(self):
        service = self.make({"intent": "dance"})
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING"):
            reply = await service.reply(1, "hi", SPOTS, TODAY)
        self.assertEqual(reply, Screen(AI_DOWN_TEXT, ()))
        self.assertIsNone(self.memory.get(1))

    async def test_same_chat_messages_apply_in_order_and_lock_is_released(self):
        gate = asyncio.Event()
        started = asyncio.Event()

        class GatedReader:
            def __init__(self):
                self.prompts = []

            async def read(self, prompt):
                self.prompts.append(prompt)
                if len(self.prompts) == 1:
                    started.set()
                    await gate.wait()
                    return {"intent": "search", "category": "Cafe"}
                return {"intent": "search", "area": "BGC"}

        self.reader = GatedReader()
        self.memory = ChatMemory(clock=lambda: 0.0)
        service = ChatService(
            self.reader, self.memory, RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY)
        )
        first = asyncio.create_task(service.reply(1, "cafe", SPOTS, TODAY))
        await started.wait()
        second = asyncio.create_task(service.reply(1, "bgc", SPOTS, TODAY))
        await asyncio.sleep(0)
        self.assertEqual(len(self.reader.prompts), 1)
        self.assertEqual(len(service._locks), 1)
        gate.set()
        one, two = await asyncio.gather(first, second)
        self.assertIn(NOTICE_TEXT, one.text)
        self.assertNotIn(NOTICE_TEXT, two.text)
        self.assertIn('"category": "Cafe"', self.reader.prompts[1])
        state = self.memory.get(1)
        self.assertEqual((state.search.category, state.search.area), ("Cafe", "BGC"))
        self.assertEqual(service._locks, {})

    async def test_lock_is_released_when_reader_fails(self):
        service = self.make(ReaderUnavailable("x"))
        await service.reply(1, "hi", SPOTS, TODAY)
        self.assertEqual(service._locks, {})

    async def test_limits_reply_busy_without_calling_reader(self):
        service = self.make({"intent": "other"}, per_chat_per_hour=1)
        await service.reply(1, "hi", SPOTS, TODAY)
        reply = await service.reply(1, "hi again", SPOTS, TODAY)
        self.assertEqual(reply, Screen(BUSY_TEXT, ()))
        self.assertEqual(len(self.reader.prompts), 1)

    async def test_forget_clears_memory_so_notice_shows_again(self):
        service = self.make({"intent": "other"}, {"intent": "other"})
        await service.reply(1, "hi", SPOTS, TODAY)
        service.forget(1)
        reply = await service.reply(1, "hi", SPOTS, TODAY)
        self.assertTrue(reply.text.startswith(NOTICE_TEXT))

    async def test_reset_clears_memory(self):
        service = self.make({"intent": "reset"})
        self.memory.put(1, ChatState(ChatSearch(category="Cafe")))
        reply = await service.reply(1, "start over", SPOTS, TODAY)
        self.assertEqual(reply, Screen(RESET_TEXT, ()))
        self.assertIsNone(self.memory.get(1))


class FakeWriter:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.prompts = []

    async def write(self, prompt):
        self.prompts.append(json.loads(prompt))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class OneThenNo:
    """Allows the first call only."""

    def __init__(self):
        self.calls = 0

    def try_acquire(self, chat_id):
        self.calls += 1
        return self.calls == 1


class WriterServiceTests(unittest.IsolatedAsyncioTestCase):
    def make(self, reads, writes, limits=None):
        self.reader = FakeReader(*reads)
        self.writer = FakeWriter(*writes)
        self.memory = ChatMemory(clock=lambda: 0.0)
        limits = limits or RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY)
        return ChatService(self.reader, self.memory, limits, self.writer)

    async def test_results_get_line_from_writer(self):
        service = self.make([{"intent": "search", "category": "Cafe"}], ["Two cafes for you!"])
        reply = await service.reply(1, "cafes", SPOTS, TODAY)
        (prompt,) = self.writer.prompts
        self.assertEqual((prompt["kind"], prompt["message"], prompt["total"]), ("results", "cafes", 2))
        self.assertIn("Two cafes for you!\n\n<i>Searching: Cafe</i>", reply.text)

    async def test_question_uses_shown_search(self):
        service = self.make(
            [{"intent": "search", "category": "Cafe", "area": "BGC"},
             {"intent": "search", "amount": 800},
             {"intent": "question"}],
            ["Here.", "Kape Co is in BGC."],
        )
        await service.reply(1, "cafes in bgc", SPOTS, TODAY)
        asked = await service.reply(1, "under 800", SPOTS, TODAY)
        self.assertEqual(asked.text, "Is that per person, per item or per group?")
        reply = await service.reply(1, "why is kape co there?", SPOTS, TODAY)
        self.assertEqual(reply.text, "Kape Co is in BGC.")
        self.assertEqual(reply.buttons, ())
        prompt = self.writer.prompts[-1]
        self.assertEqual(prompt["kind"], "question")
        self.assertEqual([s["name"] for s in prompt["spots"]], ["Kape Co"])
        self.assertEqual(self.memory.get(1).pending, "basis")

    async def test_writer_failure_leaves_results_unchanged(self):
        plain = ChatService(FakeReader({"intent": "search", "category": "Cafe"}), ChatMemory(clock=lambda: 0.0),
                            RateLimits(clock=lambda: 0.0, today_fn=lambda: TODAY))
        expected = await plain.reply(1, "cafes", SPOTS, TODAY)
        service = self.make([{"intent": "search", "category": "Cafe"}], [ReaderUnavailable("ApiError 403")])
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING") as logs:
            reply = await service.reply(1, "secret words", SPOTS, TODAY)
        self.assertEqual(reply, expected)
        self.assertEqual(logs.output, ["WARNING:date_plan_concierge.chat_service:Chat writer unavailable: ApiError 403"])

    async def test_invalid_writer_text_is_dropped(self):
        service = self.make([{"intent": "other"}], ["see https://evil.example"])
        reply = await service.reply(1, "hi", SPOTS, TODAY)
        self.assertTrue(reply.text.endswith(OTHER_TEXT))

    async def test_writer_refused_slot_skips_line(self):
        service = self.make([{"intent": "search", "category": "Cafe"}], [], limits=OneThenNo())
        reply = await service.reply(1, "cafes", SPOTS, TODAY)
        self.assertEqual(self.writer.prompts, [])
        self.assertNotEqual(reply.text, BUSY_TEXT)
        self.assertIn("<i>Searching: Cafe</i>", reply.text)

    async def test_ask_and_reset_do_not_call_writer(self):
        service = self.make([{"intent": "search", "amount": 300}, {"intent": "reset"}], [])
        await service.reply(1, "300", SPOTS, TODAY)
        await service.reply(1, "start over", SPOTS, TODAY)
        self.assertEqual(self.writer.prompts, [])

    async def test_question_writer_failure_replies_question_down(self):
        service = self.make([{"intent": "search", "category": "Cafe"}, {"intent": "question"}],
                            ["Here.", ReaderUnavailable("TimeoutError")])
        await service.reply(1, "cafes", SPOTS, TODAY)
        reply = await service.reply(1, "which is cheapest?", SPOTS, TODAY)
        self.assertEqual(reply, Screen(QUESTION_DOWN_TEXT, ()))

    def test_default_per_chat_limit_is_40(self):
        limits = RateLimits(clock=lambda: 0.0, per_minute=1000, per_day=1000, today_fn=lambda: TODAY)
        self.assertEqual(sum(limits.try_acquire(1) for _ in range(50)), 40)
        self.assertEqual(UpstashRateLimits(object())._per_chat, 40)


class BuildChatServiceTests(unittest.TestCase):
    def test_builds_service_around_gemini_reader(self):
        with mock.patch("date_plan_concierge.chat_service.GeminiReader") as reader:
            service = build_chat_service("key", DEFAULT_GEMINI_MODEL, 5, 50, lambda: TODAY)
        reader.assert_called_once_with("key", DEFAULT_GEMINI_MODEL)
        self.assertIsInstance(service, ChatService)

    def test_builds_service_with_gemini_writer(self):
        with mock.patch("date_plan_concierge.chat_service.GeminiWriter") as writer:
            service = build_chat_service("key", DEFAULT_GEMINI_MODEL, 5, 50, lambda: TODAY)
        writer.assert_called_once_with("key", DEFAULT_GEMINI_MODEL)
        self.assertIs(service._writer, writer.return_value)


class BrokenLimits:
    def __init__(self):
        self.calls = 0

    def try_acquire(self, chat_id):
        self.calls += 1
        if self.calls > 1:
            raise ValueError("bad counter")
        return True


class WriterUnexpectedErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_unexpected_writer_error_keeps_results(self):
        service = ChatService(FakeReader({"intent": "search", "category": "Cafe"}), ChatMemory(clock=lambda: 0.0),
                              BrokenLimits(), FakeWriter())
        with self.assertLogs("date_plan_concierge.chat_service", "WARNING") as logs:
            reply = await service.reply(1, "cafes", SPOTS, TODAY)
        self.assertIn("<i>Searching: Cafe</i>", reply.text)
        self.assertEqual(logs.output, ["WARNING:date_plan_concierge.chat_service:Chat writer unavailable: ValueError"])
