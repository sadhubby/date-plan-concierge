"""The only module that talks to Google's Gemini API."""

import asyncio
import json
from typing import Protocol

from google import genai
from google.genai import types

from date_plan_concierge.chat_logic import READING_SCHEMA, SYSTEM_INSTRUCTION
from date_plan_concierge.chat_reply import WRITER_INSTRUCTION


class ReaderUnavailable(Exception):
    """The message could not be read. The message is only a short reason."""


class MessageReader(Protocol):
    async def read(self, prompt: str) -> dict: ...


class ReplyWriter(Protocol):
    async def write(self, prompt: str) -> str: ...


def _reason(exc: Exception) -> str:
    """A short failure reason; never the error text, which could carry the key."""
    reason = type(exc).__name__
    code = getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool):
        reason = f"{reason} {code}"
    return reason


class GeminiReader:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 15.0,
        client: object | None = None,
    ) -> None:
        self._model = model
        self._timeout = timeout
        self._client = client if client is not None else genai.Client(api_key=api_key)

    async def read(self, prompt: str) -> dict:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_json_schema=READING_SCHEMA,
        )
        try:
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model, contents=prompt, config=config
                ),
                self._timeout,
            )
            data = json.loads(response.text)
        except Exception as exc:
            raise ReaderUnavailable(_reason(exc)) from None
        if not isinstance(data, dict):
            raise ReaderUnavailable("NotAnObject")
        return data


class GeminiWriter:
    """Writes the short plain-text line above a reply."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float = 10.0,
        client: object | None = None,
    ) -> None:
        self._model = model
        self._timeout = timeout
        self._client = client if client is not None else genai.Client(api_key=api_key)

    async def write(self, prompt: str) -> str:
        config = types.GenerateContentConfig(system_instruction=WRITER_INSTRUCTION)
        try:
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model, contents=prompt, config=config
                ),
                self._timeout,
            )
            text = response.text
        except Exception as exc:
            raise ReaderUnavailable(_reason(exc)) from None
        if not isinstance(text, str):
            raise ReaderUnavailable("NoText")
        return text
