"""Resilient JSON fetching: timeouts, retries with exponential backoff, and a small on-disk cache.

Upstream quirks handled here (found while probing the real APIs):

* INE answers most GET requests with a `301` to a `/jsCache/` mirror, so redirects must be followed.
* INE signals "not found" with `200 OK` and an *empty* body, and some errors with `200 OK` and a
  plain-text message (e.g. "La operación indicada no existe"). Neither is valid JSON.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_S = 10.0


class UpstreamError(Exception):
    """The upstream API failed or answered with something unusable. Message is safe to show an LLM."""


class NotFoundError(UpstreamError):
    """The upstream API has no data for the requested identifier."""


class DiskCache:
    """Tiny JSON file cache keyed by request URL. One file per entry, written atomically.

    Deliberately simple: entries expire by age (checked on read) and the directory can be
    deleted at any time. Only successful, parsed JSON payloads are cached.
    """

    def __init__(self, directory: Path | None) -> None:
        self.directory = directory
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        assert self.directory is not None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.directory / f"{digest}.json"

    def get(self, key: str, ttl_s: float) -> Any | None:
        if self.directory is None or ttl_s <= 0:
            return None
        path = self._path(key)
        try:
            with path.open("r", encoding="utf-8") as fh:
                entry = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        if time.time() - float(entry.get("stored_at", 0)) > ttl_s:
            return None
        return entry.get("payload")

    def set(self, key: str, payload: Any) -> None:
        if self.directory is None:
            return
        path = self._path(key)
        try:
            fd, tmp = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"stored_at": time.time(), "key": key, "payload": payload}, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as exc:  # a broken cache must never break a tool call
            logger.warning("Could not write cache entry: %s", exc)


class JsonFetcher:
    """GET JSON with retries/backoff and caching. One instance per upstream service."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        cache: DiskCache,
        *,
        service_name: str,
        max_retries: int = 3,
        backoff_base_s: float = 0.5,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._cache = cache
        self._service = service_name
        self._max_retries = max(0, max_retries)
        self._backoff_base_s = backoff_base_s
        self._sleep = sleep

    def _backoff(self, attempt: int, response: httpx.Response | None) -> float:
        if response is not None:
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                return min(float(retry_after), MAX_RETRY_AFTER_S)
        # Exponential backoff with full jitter: 0.5s, 1s, 2s ... scaled by a random factor.
        return self._backoff_base_s * (2**attempt) * (0.5 + random.random() / 2)

    async def get_json(self, url: str, *, params: Mapping[str, Any] | None = None, ttl_s: float = 0) -> Any:
        request = self._client.build_request("GET", url, params=params)
        cache_key = str(request.url)
        cached = self._cache.get(cache_key, ttl_s)
        if cached is not None:
            logger.debug("cache hit %s", cache_key)
            return cached

        last_error: str = "unknown error"
        for attempt in range(self._max_retries + 1):
            response: httpx.Response | None = None
            try:
                response = await self._client.send(request, follow_redirects=True)
            except httpx.TimeoutException:
                last_error = "the request timed out"
            except httpx.TransportError as exc:
                last_error = f"network error ({type(exc).__name__})"
            else:
                if response.status_code not in RETRYABLE_STATUS:
                    payload = self._parse(response)
                    self._cache.set(cache_key, payload)
                    return payload
                last_error = f"HTTP {response.status_code}"

            if attempt < self._max_retries:
                delay = self._backoff(attempt, response)
                logger.info("%s: %s, retrying in %.1fs (%s)", self._service, last_error, delay, cache_key)
                await self._sleep(delay)

        raise UpstreamError(
            f"{self._service} is not responding ({last_error}) after {self._max_retries + 1} attempts. Try again later."
        )

    def _parse(self, response: httpx.Response) -> Any:
        if response.status_code == 404:
            raise NotFoundError(f"{self._service} returned 404 Not Found for this request.")
        if response.status_code >= 400:
            raise UpstreamError(f"{self._service} rejected the request (HTTP {response.status_code}).")
        body = response.text.strip()
        if not body:
            raise NotFoundError(f"{self._service} returned no data for this request (unknown identifier?).")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            # INE reports some errors as a 200 with a short plain-text message.
            raise UpstreamError(f"{self._service} answered with an error: {body[:200]}") from None
        if isinstance(payload, dict) and set(payload) <= {"status", "Status"}:
            raise UpstreamError(f"{self._service} answered with an error: {str(payload)[:200]}")
        return payload
