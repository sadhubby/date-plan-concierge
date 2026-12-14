"""Answers one typed message: rate limit, read it, update memory, render."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import date
from typing import Protocol

from .bot_flow import Screen
from .bot_text import AI_DOWN_TEXT, BUSY_TEXT
from .chat_logic import (
    ChatState,
    apply_reading,
    build_prompt,
    parse_reading,
    render_turn,
    sheet_options,
)
from .chat_memory import ChatMemory, RateLimits
from .gemini_reader import GeminiReader, MessageReader, ReaderUnavailable
from .models import Spot

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

logger = logging.getLogger(__name__)


class ChatStore(Protocol):
    def get(self, chat_id: int) -> ChatState | None: ...
    def put(self, chat_id: int, state: ChatState) -> None: ...
    def clear(self, chat_id: int) -> None: ...


class Limiter(Protocol):
    def try_acquire(self, chat_id: int) -> bool: ...


class ChatService:
    def __init__(
        self, reader: MessageReader, memory: ChatStore, limits: Limiter
    ) -> None:
        self._reader = reader
        self._memory = memory
        self._limits = limits
        # chat_id -> [lock, users]; an entry exists only while someone holds
        # or waits for the lock, so the dict stays bounded.
        self._locks: dict[int, list] = {}

    async def reply(
        self, chat_id: int, message: str, spots: Sequence[Spot], today: date
    ) -> Screen:
        if not self._limits.try_acquire(chat_id):
            return Screen(BUSY_TEXT, ())
        # The limit check is above the lock so a refusal never waits behind a
        # slow Gemini call. Queued messages already hold their slot.
        entry = self._locks.setdefault(chat_id, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                return await self._reply_locked(chat_id, message, spots, today)
        finally:
            entry[1] -= 1
            if entry[1] == 0 and self._locks.get(chat_id) is entry:
                del self._locks[chat_id]

    async def _reply_locked(
        self, chat_id: int, message: str, spots: Sequence[Spot], today: date
    ) -> Screen:
        state = self._memory.get(chat_id)
        options = sheet_options(spots)
        try:
            data = await self._reader.read(build_prompt(message, state, options, today))
            reading = parse_reading(data)
        except ReaderUnavailable as exc:
            # Log only the short reason: never the message, prompt or exc_info.
            logger.warning("Chat reader unavailable: %s", exc)
            return Screen(AI_DOWN_TEXT, ())
        except ValueError:
            logger.warning("Chat reader unavailable: invalid reading")
            return Screen(AI_DOWN_TEXT, ())
        turn = apply_reading(state, reading, options, today)
        try:
            if turn.state is None:
                self._memory.clear(chat_id)
            else:
                self._memory.put(chat_id, turn.state)
        except OSError as exc:
            # The reply is still worth sending; the chat just won't remember it.
            logger.warning("Could not save chat state: %s", type(exc).__name__)
        return render_turn(turn, spots, today, first=state is None)

    def forget(self, chat_id: int) -> None:
        try:
            self._memory.clear(chat_id)
        except OSError as exc:
            logger.warning("Could not clear chat state: %s", type(exc).__name__)


def build_chat_service(
    api_key: str,
    model: str,
    per_minute: int,
    per_day: int,
    today_fn: Callable[[], date],
) -> ChatService:
    return ChatService(
        GeminiReader(api_key, model),
        ChatMemory(),
        RateLimits(per_minute=per_minute, per_day=per_day, today_fn=today_fn),
    )
