"""Settings read from the environment, shared by the CLI and the webhook."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

_SECRET_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,256}")


def today_in_manila() -> date:
    return datetime.now(ZoneInfo("Asia/Manila")).date()


def positive_int_setting(
    name: str, default: int, environ: Mapping[str, str] = os.environ
) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
        raise ValueError(f"{name} must be a positive whole number.")
    return int(raw)


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str
    model: str
    per_minute: int
    per_day: int


def gemini_settings(environ: Mapping[str, str] = os.environ) -> GeminiSettings | None:
    """Gemini settings, or ``None`` when no key is set (buttons only)."""
    from .chat_service import DEFAULT_GEMINI_MODEL

    key = environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    return GeminiSettings(
        api_key=key,
        model=environ.get("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL,
        per_minute=positive_int_setting("GEMINI_MAX_PER_MINUTE", 10, environ),
        per_day=positive_int_setting("GEMINI_MAX_PER_DAY", 200, environ),
    )


def webhook_secret(environ: Mapping[str, str] = os.environ) -> str | None:
    """Telegram's webhook secret token, or ``None`` when unset."""
    secret = environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not secret:
        return None
    if not _SECRET_PATTERN.fullmatch(secret):
        raise ValueError(
            "TELEGRAM_WEBHOOK_SECRET must be 1-256 letters, digits, _ or -."
        )
    return secret
