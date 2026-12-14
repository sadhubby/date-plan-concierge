"""Chat memory, rate limits and the spot list kept in Upstash Redis.

These match the in-memory ``ChatMemory``/``RateLimits`` and the SQLite spot
loader so the bot can run as stateless serverless functions. Every failure
surfaces as ``StoreUnavailable`` (an ``OSError``) so callers fail closed.
"""

import json
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime

from .chat_logic import ChatState
from .codec import snapshot_from_json, snapshot_to_json, state_from_dict, state_to_dict
from .models import Spot
from .upstash import StoreUnavailable, UpstashClient

_PREFIX = "dpc:"
_DAY_KEY_TTL = 2 * 24 * 3600


class UpstashChatMemory:
    """Each chat's current search, expiring ``ttl_seconds`` after the last save."""

    def __init__(self, client: UpstashClient, ttl_seconds: int = 1800) -> None:
        self._client = client
        self._ttl = ttl_seconds

    @staticmethod
    def _key(chat_id: int) -> str:
        return f"{_PREFIX}chat:{chat_id}"

    def get(self, chat_id: int) -> ChatState | None:
        (raw,) = self._client.pipeline([["GET", self._key(chat_id)]])
        if raw is None:
            return None
        try:
            return state_from_dict(json.loads(raw))
        except (TypeError, ValueError):
            # A value we can't read is useless; drop it and start fresh.
            self.clear(chat_id)
            return None

    def put(self, chat_id: int, state: ChatState) -> None:
        value = json.dumps(state_to_dict(state))
        self._client.pipeline([["SET", self._key(chat_id), value, "EX", self._ttl]])

    def clear(self, chat_id: int) -> None:
        self._client.pipeline([["DEL", self._key(chat_id)]])


class UpstashRateLimits:
    """Fixed-window limits per chat per hour, and per minute and per day overall.

    An attempt is recorded only when it is allowed. Concurrent serverless
    copies can race between the read and the write; the counts are approximate
    by design.
    """

    def __init__(
        self,
        client: UpstashClient,
        per_chat_per_hour: int = 20,
        per_minute: int = 10,
        per_day: int = 200,
        clock: Callable[[], float] = time.time,
        today_fn: Callable[[], date] = date.today,
    ) -> None:
        self._client = client
        self._per_chat = per_chat_per_hour
        self._per_minute = per_minute
        self._per_day = per_day
        self._clock = clock
        self._today_fn = today_fn

    def try_acquire(self, chat_id: int) -> bool:
        now = self._clock()
        counters = (
            (f"{_PREFIX}rl:chat:{chat_id}:{int(now // 3600)}", self._per_chat, 3600),
            (f"{_PREFIX}rl:min:{int(now // 60)}", self._per_minute, 60),
            (
                f"{_PREFIX}rl:day:{self._today_fn().isoformat()}",
                self._per_day,
                _DAY_KEY_TTL,
            ),
        )
        counts = self._client.pipeline([["GET", key] for key, _, _ in counters])
        for (_, limit, _), count in zip(counters, counts):
            if count is not None and int(count) >= limit:
                return False
        commands: list[list[str | int]] = []
        for key, _, ttl in counters:
            commands.append(["INCR", key])
            commands.append(["EXPIRE", key, ttl])
        self._client.pipeline(commands)
        return True


class UpstashSpotSource:
    """The whole spot list as one value, replaced in a single write."""

    def __init__(self, client: UpstashClient, key: str = f"{_PREFIX}spots") -> None:
        self._client = client
        self._key = key

    def save(self, spots: Sequence[Spot], synced_at: datetime) -> None:
        self._client.pipeline([["SET", self._key, snapshot_to_json(spots, synced_at)]])

    def _read(self) -> tuple[list[Spot], datetime]:
        (raw,) = self._client.pipeline([["GET", self._key]])
        if raw is None:
            raise StoreUnavailable("no spot list")
        try:
            return snapshot_from_json(raw)
        except (TypeError, ValueError):
            raise StoreUnavailable("bad snapshot") from None

    def load(self) -> list[Spot]:
        return self._read()[0]

    def synced_at(self) -> datetime | None:
        try:
            return self._read()[1]
        except StoreUnavailable:
            return None
