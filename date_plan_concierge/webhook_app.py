"""ASGI entry point that serves Telegram webhook updates (used on Vercel).

Every request builds its own stores and bot application, so nothing is tied
to an event loop from an earlier request, and the reply is sent before the
HTTP response: the platform may freeze the process right after it.
"""

import hmac
import json
import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx
from telegram import Update

from . import settings
from .chat_service import ChatService, MessageReader
from .cloud_store import UpstashChatMemory, UpstashRateLimits, UpstashSpotSource
from .gemini_reader import GeminiReader, GeminiWriter, ReplyWriter
from .telegram_bot import build_application, configure_logging
from .upstash import UpstashClient

logger = logging.getLogger(__name__)

_SECRET_HEADER = b"x-telegram-bot-api-secret-token"

Scope = dict[str, Any]
Receive = Callable[[], Awaitable[dict]]
Send = Callable[[dict], Awaitable[None]]


class _RequestBot:
    """The bot application plus the Upstash connection pool it uses.

    Leaving the ``async with`` block shuts the application down and then
    closes the pool, so one request's connections never outlive it.
    """

    def __init__(self, app, http: httpx.Client | None) -> None:
        self._app = app
        self._http = http

    @property
    def bot(self):
        return self._app.bot

    async def __aenter__(self):
        await self._app.__aenter__()
        return self

    async def __aexit__(self, *exc_info) -> bool:
        try:
            return await self._app.__aexit__(*exc_info)
        finally:
            if self._http is not None:
                self._http.close()

    async def process_update(self, update: Update) -> None:
        await self._app.process_update(update)


def build_bot(
    environ: Mapping[str, str] = os.environ,
    *,
    client: UpstashClient | None = None,
    reader: MessageReader | None = None,
    writer: ReplyWriter | None = None,
) -> _RequestBot:
    """Build a webhook-ready bot backed by Upstash, for one request.

    Without ``client``, every Upstash call in the request shares one
    connection pool, which is closed when the request ends.
    """
    token = environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("bot is not configured")
    http = None
    if client is None:
        http = httpx.Client()
        client = UpstashClient.from_env(environ, http=http)
    try:
        if client is None:
            raise ValueError("bot is not configured")
        chat = None
        gemini = settings.gemini_settings(environ)
        if gemini is not None:
            chat = ChatService(
                reader or GeminiReader(gemini.api_key, gemini.model),
                UpstashChatMemory(client),
                UpstashRateLimits(
                    client,
                    per_minute=gemini.per_minute,
                    per_day=gemini.per_day,
                    today_fn=settings.today_in_manila,
                ),
                writer or GeminiWriter(gemini.api_key, gemini.model),
            )
        source = UpstashSpotSource(client)
        app = build_application(
            token,
            source.load,
            settings.today_in_manila,
            chat,
            block_text=True,
            updater=False,
        )
    except BaseException:
        if http is not None:
            http.close()
        raise
    return _RequestBot(app, http)


def _configuration_problem(environ: Mapping[str, str]) -> str | None:
    """Why the bot cannot run, or ``None``. Never includes a secret."""
    if not environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        return "TELEGRAM_BOT_TOKEN is not set"
    if UpstashClient.from_env(environ) is None:
        return "UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN are not set"
    try:
        settings.gemini_settings(environ)
    except ValueError as error:
        return str(error)
    return None


def _secrets(environ: Mapping[str, str]) -> list[str]:
    names = (
        "TELEGRAM_BOT_TOKEN",
        "GEMINI_API_KEY",
        "UPSTASH_REDIS_REST_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
    )
    return [value for name in names if (value := environ.get(name, "").strip())]


async def _respond(send: Send, status: int, text: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"text/plain; charset=utf-8")],
        }
    )
    await send({"type": "http.response.body", "body": text.encode()})


async def _read_body(receive: Receive) -> bytes:
    chunks = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


async def _lifespan(receive: Receive, send: Send) -> None:
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


def _secret_matches(scope: Scope, expected: str | None) -> bool:
    if expected is None:
        return False
    given = dict(scope.get("headers", [])).get(_SECRET_HEADER)
    if given is None:
        return False
    return hmac.compare_digest(given, expected.encode())


def create_app(
    environ: Mapping[str, str] = os.environ,
    *,
    build: Callable[[], Any] | None = None,
):
    """Return an ASGI app that hands each Telegram update to the bot."""
    build = build or (lambda: build_bot(environ))
    logging_ready = False

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        nonlocal logging_ready
        if scope["type"] == "lifespan":
            await _lifespan(receive, send)
            return
        if scope["type"] != "http":
            return
        if not logging_ready:
            configure_logging(*_secrets(environ))
            logging_ready = True
        if scope.get("method") != "POST":
            await _respond(send, 405, "method not allowed")
            return
        try:
            expected = settings.webhook_secret(environ)
        except ValueError as error:
            logger.error("bot is not configured: %s", error)
            await _respond(send, 500, "not configured")
            return
        if not _secret_matches(scope, expected):
            await _respond(send, 401, "unauthorized")
            return
        problem = _configuration_problem(environ)
        if problem is not None:
            logger.error("bot is not configured: %s", problem)
            await _respond(send, 500, "not configured")
            return
        try:
            body = json.loads(await _read_body(receive))
        except ValueError:
            body = None
        if not isinstance(body, dict) or type(body.get("update_id")) is not int:
            await _respond(send, 400, "bad update")
            return
        try:
            bot_app = build()
            async with bot_app:
                await bot_app.process_update(Update.de_json(body, bot_app.bot))
        except Exception:
            logger.exception("Could not handle a Telegram update")
        await _respond(send, 200, "ok")

    return app
