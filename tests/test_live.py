"""Smoke test against the real APIs. Skipped by default; run with `RUN_LIVE_TESTS=1 pytest -m live`.

Keeps traffic tiny (a handful of requests) out of courtesy to INE.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from mcp import Client

from mcp_spain_open_data.config import Settings
from mcp_spain_open_data.server import create_server

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RUN_LIVE_TESTS") != "1", reason="set RUN_LIVE_TESTS=1 to hit the real APIs"),
]


async def test_live_cpi_roundtrip(tmp_path: Path) -> None:
    async with Client(create_server(Settings(cache_dir=tmp_path))) as client:
        ops = await client.call_tool("search_operations", {"query": "IPC", "limit": 1})
        assert ops.structured_content["operations"][0]["code"] == "IPC"

        data = await client.call_tool("get_series_data", {"series_code": "IPC290751", "last_n": 3})
        assert not data.is_error, data.content
        assert data.structured_content["n_observations"] == 3

        analysis = await client.call_tool("analyze_series", {"series_code": "EPA452434"})
        assert not analysis.is_error, analysis.content
        assert analysis.structured_content["periodicity"] == "quarterly"
