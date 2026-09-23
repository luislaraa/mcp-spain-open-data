from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from mcp_spain_open_data.http_client import DiskCache, JsonFetcher, NotFoundError, UpstreamError

URL = "https://example.test/api/thing"


class SleepRecorder:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_fetcher(
    client: httpx.AsyncClient, cache_dir: Path | None, *, retries: int = 2
) -> tuple[JsonFetcher, SleepRecorder]:
    sleeper = SleepRecorder()
    fetcher = JsonFetcher(client, DiskCache(cache_dir), service_name="TestAPI", max_retries=retries, sleep=sleeper)
    return fetcher, sleeper


@respx.mock
async def test_retries_on_503_then_succeeds(tmp_path: Path) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(503), httpx.Response(200, json=[1])])
    async with httpx.AsyncClient() as client:
        fetcher, sleeper = make_fetcher(client, tmp_path)
        assert await fetcher.get_json(URL) == [1]
    assert route.call_count == 3
    assert len(sleeper.calls) == 2
    assert sleeper.calls[1] > sleeper.calls[0] * 0.9  # exponential-ish growth despite jitter


@respx.mock
async def test_gives_up_with_clear_message(tmp_path: Path) -> None:
    respx.get(URL).mock(return_value=httpx.Response(502))
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path, retries=1)
        with pytest.raises(UpstreamError, match=r"TestAPI is not responding \(HTTP 502\) after 2 attempts"):
            await fetcher.get_json(URL)


@respx.mock
async def test_retries_timeouts(tmp_path: Path) -> None:
    respx.get(URL).mock(side_effect=[httpx.ReadTimeout("slow"), httpx.Response(200, json={"ok": True})])
    async with httpx.AsyncClient() as client:
        fetcher, sleeper = make_fetcher(client, tmp_path)
        assert await fetcher.get_json(URL) == {"ok": True}
    assert len(sleeper.calls) == 1


@respx.mock
async def test_timeout_exhaustion_message(tmp_path: Path) -> None:
    respx.get(URL).mock(side_effect=httpx.ConnectTimeout("down"))
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path, retries=0)
        with pytest.raises(UpstreamError, match="timed out"):
            await fetcher.get_json(URL)


@respx.mock
async def test_retry_after_header_is_respected_and_capped(tmp_path: Path) -> None:
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(429, headers={"Retry-After": "999"}),
            httpx.Response(200, json=[]),
        ]
    )
    async with httpx.AsyncClient() as client:
        fetcher, sleeper = make_fetcher(client, tmp_path)
        assert await fetcher.get_json(URL) == []
    assert sleeper.calls == [3.0, 10.0]


@respx.mock
async def test_empty_body_means_not_found(tmp_path: Path) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, content=b""))
    async with httpx.AsyncClient() as client:
        fetcher, sleeper = make_fetcher(client, tmp_path)
        with pytest.raises(NotFoundError):
            await fetcher.get_json(URL)
    assert sleeper.calls == []  # not retried


@respx.mock
async def test_plain_text_error_is_surfaced(tmp_path: Path) -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, text="La operación indicada no existe (PERIODOS)"))
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path)
        with pytest.raises(UpstreamError, match="no existe"):
            await fetcher.get_json(URL)


@respx.mock
async def test_404_and_400(tmp_path: Path) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(404), httpx.Response(400)])
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path)
        with pytest.raises(NotFoundError):
            await fetcher.get_json(URL)
        with pytest.raises(UpstreamError, match="HTTP 400"):
            await fetcher.get_json(URL)


@respx.mock
async def test_follows_redirects(tmp_path: Path) -> None:
    respx.get(URL).mock(return_value=httpx.Response(301, headers={"Location": "/api/cached"}))
    respx.get("https://example.test/api/cached").mock(return_value=httpx.Response(200, json={"a": 1}))
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path)
        assert await fetcher.get_json(URL) == {"a": 1}


@respx.mock
async def test_disk_cache_hit_and_ttl(tmp_path: Path) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json={"v": 1}))
    async with httpx.AsyncClient() as client:
        fetcher, _ = make_fetcher(client, tmp_path)
        assert await fetcher.get_json(URL, params={"x": 1}, ttl_s=60) == {"v": 1}
        assert await fetcher.get_json(URL, params={"x": 1}, ttl_s=60) == {"v": 1}
        assert route.call_count == 1
        # ttl 0 bypasses the cache; different params are a different key
        await fetcher.get_json(URL, params={"x": 1}, ttl_s=0)
        await fetcher.get_json(URL, params={"x": 2}, ttl_s=60)
        assert route.call_count == 3
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_disk_cache_expiry_and_corruption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = DiskCache(tmp_path)
    cache.set("k", [1, 2])
    assert cache.get("k", ttl_s=10) == [1, 2]
    import mcp_spain_open_data.http_client as mod

    real_time = mod.time.time
    monkeypatch.setattr(mod.time, "time", lambda: real_time() + 11)
    assert cache.get("k", ttl_s=10) is None
    # a corrupted file is treated as a miss, never an error
    next(tmp_path.glob("*.json")).write_text("{not json")
    assert cache.get("k", ttl_s=1e9) is None


def test_disabled_cache_is_noop() -> None:
    cache = DiskCache(None)
    cache.set("k", 1)
    assert cache.get("k", ttl_s=100) is None
