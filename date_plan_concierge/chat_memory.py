"""In-memory per-chat state and the rate limits that guard model calls.

Pure: no I/O, and clocks are injected. Runs in one event loop, so no locking.
"""

import time
from collections import deque
from collections.abc import Callable
from datetime import date

from .chat_logic import ChatState

_HOUR = 3600
_MINUTE = 60


class ChatMemory:
    """Per-chat ``ChatState`` that expires ``ttl_seconds`` after it was stored."""

    def __init__(
        self,
        ttl_seconds: float = 1800,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[int, tuple[float, ChatState]] = {}

    def _expired(self, stored_at: float) -> bool:
        return self._clock() - stored_at >= self._ttl

    def get(self, chat_id: int) -> ChatState | None:
        """Return the live state for a chat; reading does not refresh it."""
        entry = self._entries.get(chat_id)
        if entry is None or self._expired(entry[0]):
            return None
        return entry[1]

    def put(self, chat_id: int, state: ChatState) -> None:
        """Store a chat's state and drop every expired entry."""
        self._entries = {
            key: entry
            for key, entry in self._entries.items()
            if not self._expired(entry[0])
        }
        self._entries[chat_id] = (self._clock(), state)

    def clear(self, chat_id: int) -> None:
        """Forget a chat's state."""
        self._entries.pop(chat_id, None)

    def __len__(self) -> int:
        return len(self._entries)


def _trim(attempts: deque[float], now: float, window: float) -> None:
    while attempts and now - attempts[0] >= window:
        attempts.popleft()


class RateLimits:
    """Per-chat hourly, whole-bot per-minute and whole-bot daily limits."""

    def __init__(
        self,
        per_chat_per_hour: int = 20,
        per_minute: int = 10,
        per_day: int = 200,
        clock: Callable[[], float] = time.monotonic,
        today_fn: Callable[[], date] = date.today,
    ) -> None:
        self._per_chat = per_chat_per_hour
        self._per_minute = per_minute
        self._per_day = per_day
        self._clock = clock
        self._today_fn = today_fn
        self._chats: dict[int, deque[float]] = {}
        self._minute: deque[float] = deque()
        self._day: date | None = None
        self._day_count = 0

    def try_acquire(self, chat_id: int) -> bool:
        """Record and allow an attempt, or refuse it without recording."""
        now = self._clock()
        today = self._today_fn()
        if today != self._day:
            self._day, self._day_count = today, 0
        for stale_id in list(self._chats):
            _trim(self._chats[stale_id], now, _HOUR)
            if not self._chats[stale_id]:
                del self._chats[stale_id]
        chat = self._chats.get(chat_id, deque())
        _trim(self._minute, now, _MINUTE)
        if (
            len(chat) >= self._per_chat
            or len(self._minute) >= self._per_minute
            or self._day_count >= self._per_day
        ):
            return False
        chat.append(now)
        self._chats[chat_id] = chat
        self._minute.append(now)
        self._day_count += 1
        return True

    def __len__(self) -> int:
        """Number of chats currently tracked (those with an attempt in the window)."""
        return len(self._chats)
