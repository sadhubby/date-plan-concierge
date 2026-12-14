"""The only module that talks to Google's Gemini API."""

import asyncio
import json
from typing import Protocol

from google import genai
from google.genai import types

from date_plan_concierge.chat_logic import READING_SCHEMA, SYSTEM_INSTRUCTION


class ReaderUnavailable(Exception):
    """The message could not be read. The message is only a short reason."""


class MessageReader(Protocol):
    async def read(self, prompt: str) -> dict: ...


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
            # Never include the error text: it could carry the API key.
            reason = type(exc).__name__
            code = getattr(exc, "code", None)
            if isinstance(code, int) and not isinstance(code, bool):
                reason = f"{reason} {code}"
            raise ReaderUnavailable(reason) from None
        if not isinstance(data, dict):
            raise ReaderUnavailable("NotAnObject")
        return data
