"""Answers one typed message: rate limit, read it, update memory, render."""

import logging
from collections.abc import Callable, Sequence
from datetime import date

from .bot_flow import Screen
from .bot_text import AI_DOWN_TEXT, BUSY_TEXT
from .chat_logic import (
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


class ChatService:
    def __init__(
        self, reader: MessageReader, memory: ChatMemory, limits: RateLimits
    ) -> None:
        self._reader = reader
        self._memory = memory
        self._limits = limits

    async def reply(
        self, chat_id: int, message: str, spots: Sequence[Spot], today: date
    ) -> Screen:
        if not self._limits.try_acquire(chat_id):
            return Screen(BUSY_TEXT, ())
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
        if turn.state is None:
            self._memory.clear(chat_id)
        else:
            self._memory.put(chat_id, turn.state)
        return render_turn(turn, spots, today, first=state is None)

    def forget(self, chat_id: int) -> None:
        self._memory.clear(chat_id)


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
