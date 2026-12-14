"""An in-memory stand-in for Upstash's REST ``/pipeline`` endpoint."""

import json
from collections.abc import Callable

import httpx

TOKEN = "SECRET-TOKEN"
URL = "https://fake-db.upstash.io"


class FakeRedis:
    """Implements GET, SET [EX n], DEL, INCR, EXPIRE and TTL against a clock."""

    def __init__(self, clock: Callable[[], float] = lambda: 0.0) -> None:
        self.clock = clock
        self.values: dict[str, str] = {}
        self.expires: dict[str, float] = {}
        self.commands: list[list[str]] = []
        self.fail: str | None = None  # "http500", "timeout", "garbage", "short", "error", "http401"

    def _purge(self, key: str) -> None:
        if key in self.expires and self.clock() >= self.expires[key]:
            self.values.pop(key, None)
            self.expires.pop(key, None)

    def ttl(self, key: str) -> float | None:
        self._purge(key)
        if key not in self.expires:
            return None
        return self.expires[key] - self.clock()

    def run(self, command: list[str]) -> object:
        name, *args = command
        name = name.upper()
        if args:
            self._purge(args[0])
        if name == "GET":
            return self.values.get(args[0])
        if name == "SET":
            key, value, *rest = args
            self.values[key] = value
            self.expires.pop(key, None)
            if rest:
                assert rest[0].upper() == "EX", rest
                self.expires[key] = self.clock() + int(rest[1])
            return "OK"
        if name == "DEL":
            existed = args[0] in self.values
            self.values.pop(args[0], None)
            self.expires.pop(args[0], None)
            return int(existed)
        if name == "INCR":
            value = int(self.values.get(args[0], "0")) + 1
            self.values[args[0]] = str(value)
            return value
        if name == "EXPIRE":
            if args[0] not in self.values:
                return 0
            self.expires[args[0]] = self.clock() + int(args[1])
            return 1
        raise AssertionError(f"unsupported command {name}")

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.fail == "timeout":
            raise httpx.ConnectTimeout("timed out", request=request)
        if request.headers.get("authorization") != f"Bearer {TOKEN}" or self.fail == "http401":
            return httpx.Response(401, json={"error": f"Unauthorized {TOKEN}"})
        if self.fail == "http500":
            return httpx.Response(500, text=f"boom {TOKEN}")
        if self.fail == "garbage":
            return httpx.Response(200, text="<html>not json</html>")
        assert request.url.path == "/pipeline", request.url.path
        commands = json.loads(request.content)
        if self.fail == "short":
            return httpx.Response(200, json=[])
        results = []
        for command in commands:
            command = [str(part) for part in command]
            self.commands.append(command)
            if self.fail == "error":
                results.append({"error": "WRONGTYPE Operation against a key"})
            else:
                results.append({"result": self.run(command)})
        return httpx.Response(200, json=results)


def transport(fake: FakeRedis) -> httpx.MockTransport:
    return httpx.MockTransport(fake.handle)


def client_for(fake: FakeRedis):
    """An ``UpstashClient`` wired to ``fake``."""
    from date_plan_concierge.upstash import UpstashClient

    return UpstashClient(URL, TOKEN, http=httpx.Client(transport=transport(fake)))
