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
    Turn,
    apply_reading,
    build_prompt,
    parse_reading,
    render_turn,
    sheet_options,
    to_query,
    turn_search,
)
from .chat_memory import ChatMemory, RateLimits
from .chat_reply import build_writer_prompt, clean_line
from .gemini_reader import (
    GeminiReader,
    GeminiWriter,
    MessageReader,
    ReaderUnavailable,
    ReplyWriter,
)
from .models import Spot
from .search import search

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

logger = logging.getLogger(__name__)

# Reply kinds that get Gemini's line; questions to the user stay fixed text.
_WRITTEN_KINDS = ("results", "question", "other")


class ChatStore(Protocol):
    def get(self, chat_id: int) -> ChatState | None: ...
    def put(self, chat_id: int, state: ChatState) -> None: ...
    def clear(self, chat_id: int) -> None: ...


class Limiter(Protocol):
    def try_acquire(self, chat_id: int) -> bool: ...


class ChatService:
    def __init__(
        self,
        reader: MessageReader,
        memory: ChatStore,
        limits: Limiter,
        writer: ReplyWriter | None = None,
    ) -> None:
        self._reader = reader
        self._writer = writer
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
        line = None
        if self._writer is not None and turn.kind in _WRITTEN_KINDS:
            line = await self._line(chat_id, message, turn, spots, today)
        return render_turn(turn, spots, today, first=state is None, line=line)

    async def _line(
        self,
        chat_id: int,
        message: str,
        turn: Turn,
        spots: Sequence[Spot],
        today: date,
    ) -> str | None:
        """Gemini's line for this reply, or ``None``; the reply works without it."""
        about = turn_search(turn)
        result = search(spots, to_query(about, today)) if about is not None else None
        try:
            if not self._limits.try_acquire(chat_id):
                return None
            text = await self._writer.write(
                build_writer_prompt(message, turn.kind, about, result, today)
            )
            return clean_line(text)
        except Exception as exc:
            # Nothing here may cost the user their results. Log only the
            # short reason: never the message, prompt or reply.
            reason = exc if isinstance(exc, ReaderUnavailable) else type(exc).__name__
            logger.warning("Chat writer unavailable: %s", reason)
            return None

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
        GeminiWriter(api_key, model),
    )
