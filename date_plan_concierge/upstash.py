"""A minimal client for Upstash Redis's REST ``/pipeline`` endpoint."""

import os
from collections.abc import Mapping, Sequence

import httpx


class StoreUnavailable(OSError):
    """The shared store could not be used.

    The message is a short reason only: never the URL, token or response body.
    """


class UpstashClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout: float = 5.0,
        http: httpx.Client | None = None,
    ) -> None:
        self._endpoint = f"{url.rstrip('/')}/pipeline"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._timeout = timeout
        self._http = http

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] = os.environ,
        *,
        http: httpx.Client | None = None,
    ) -> "UpstashClient | None":
        """A client from the environment, or ``None`` when a setting is blank.

        Without ``http`` each call opens its own connection; pass a shared
        ``httpx.Client`` (and close it yourself) to reuse one.
        """
        url = environ.get("UPSTASH_REDIS_REST_URL", "").strip()
        token = environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
        if not url or not token:
            return None
        return cls(url, token, http=http)

    def _post(self, commands: list[list[str]]) -> httpx.Response:
        if self._http is not None:
            return self._http.post(
                self._endpoint, json=commands, headers=self._headers, timeout=self._timeout
            )
        with httpx.Client(timeout=self._timeout) as http:
            return http.post(self._endpoint, json=commands, headers=self._headers)

    def pipeline(self, commands: Sequence[Sequence[str | int]]) -> list[object]:
        """Run ``commands`` in order and return each one's result."""
        payload = [[str(part) for part in command] for command in commands]
        try:
            response = self._post(payload)
        except httpx.HTTPError as exc:
            raise StoreUnavailable(type(exc).__name__) from None
        if response.status_code != 200:
            raise StoreUnavailable(f"HTTP {response.status_code}") from None
        try:
            body = response.json()
        except ValueError:
            raise StoreUnavailable("invalid response") from None
        if not isinstance(body, list) or len(body) != len(payload):
            raise StoreUnavailable("invalid response") from None
        results = []
        for entry in body:
            if not isinstance(entry, dict) or "error" in entry or "result" not in entry:
                raise StoreUnavailable("command error") from None
            results.append(entry["result"])
        return results
