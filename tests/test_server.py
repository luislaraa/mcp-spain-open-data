"""End-to-end tests: a real MCP client talks to the server in-process; HTTP is served from fixtures."""

from __future__ import annotations

from typing import Any

import httpx
import respx
from mcp import Client

from mcp_spain_open_data.config import Settings
from mcp_spain_open_data.server import create_server

from .conftest import INE, load_fixture

EXPECTED_TOOLS = {
    "search_operations",
    "search_tables",
    "list_table_series",
    "get_series_data",
    "analyze_series",
    "search_open_datasets",
}


async def call(client: Client, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)
    return result.structured_content


async def call_error(client: Client, tool: str, args: dict[str, Any]) -> str:
    result = await client.call_tool(tool, args)
    assert result.is_error
    return result.content[0].text


async def test_tools_are_listed_with_schemas_and_read_only_hints(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == EXPECTED_TOOLS
        for tool in tools.values():
            assert tool.description and len(tool.description) > 40
            assert tool.output_schema is not None
            assert tool.annotations is not None and tool.annotations.read_only_hint is True
        limit = tools["list_table_series"].input_schema["properties"]["limit"]
        assert limit["maximum"] == 100


async def test_search_operations(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(client, "search_operations", {"query": "inflation", "limit": 3})
        assert out["operations"][0]["code"] == "IPC"
        assert len(out["operations"]) == 3 and out["total_matches"] > 3


async def test_search_operations_no_match_gives_hint(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(client, "search_operations", {"query": "qwertyuiop"})
        assert out["total_matches"] == 0 and out["hint"]


async def test_search_tables_with_pagination(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        page1 = await call(client, "search_tables", {"operation": "IPC", "limit": 5})
        assert len(page1["tables"]) == 5 and page1["next_offset"] == 5
        page2 = await call(client, "search_tables", {"operation": "IPC", "limit": 5, "offset": 5})
        assert {t["id"] for t in page1["tables"]}.isdisjoint({t["id"] for t in page2["tables"]})
        filtered = await call(client, "search_tables", {"operation": "IPC", "query": "general nacional"})
        assert filtered["tables"][0]["id"] == 24077


async def test_search_tables_hides_discontinued_by_default(settings: Settings) -> None:
    tables = load_fixture("ine_tablas_operacion_IPC.json")
    tables.append(
        {
            "Id": 1,
            "Nombre": "Índice general nacional (base 1992)",
            "FK_Periodicidad": 1,
            "Anyo_Periodo_ini": "1961",
            "Anyo_Periodo_fin": "2001",
        }
    )
    with respx.mock:
        respx.get(f"{INE}/TABLAS_OPERACION/IPC").mock(return_value=httpx.Response(200, json=tables))
        async with Client(create_server(settings)) as c:
            default = await call(c, "search_tables", {"operation": "IPC", "query": "general nacional"})
            full = await call(
                c, "search_tables", {"operation": "IPC", "query": "general nacional", "include_discontinued": True}
            )
    assert 1 not in {t["id"] for t in default["tables"]}
    assert 1 in {t["id"] for t in full["tables"]}


async def test_search_tables_unknown_operation(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        message = await call_error(client, "search_tables", {"operation": "NOPE"})
        assert "search_operations" in message


async def test_list_table_series_filter(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(client, "list_table_series", {"table_id": 65334, "query": "Madrid ambos sexos total"})
        assert out["series"][0]["code"] == "EPA452536"
        assert out["next_offset"] is None


async def test_get_series_data_range_and_truncation(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(
            client,
            "get_series_data",
            {"series_code": "IPC290751", "start_date": "2022-01-01", "end_date": "2026-12-31", "max_points": 10},
        )
        assert out["truncated"] is True and out["n_observations"] == 10
        assert out["observations"][-1]["period"] == "2026M08"
        assert mock_api.calls.last.request.url.params["date"] == "20220101:20261231"


async def test_get_series_data_defaults_to_last_24(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        await call(client, "get_series_data", {"series_code": "EPA452434"})
        assert mock_api.calls.last.request.url.params["nult"] == "24"


async def test_get_series_data_validation_errors(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        assert "Invalid series code" in await call_error(client, "get_series_data", {"series_code": "../../x"})
        msg = await call_error(
            client,
            "get_series_data",
            {"series_code": "IPC290751", "start_date": "2025-01-01", "end_date": "2020-01-01"},
        )
        assert "start_date" in msg
        # schema-level validation (pydantic) also becomes a tool error, not a crash
        await call_error(client, "get_series_data", {"series_code": "IPC290751", "max_points": 100000})
        assert "no data" in await call_error(client, "get_series_data", {"series_code": "NOPE123"})


async def test_analyze_series(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(client, "analyze_series", {"series_code": "IPC290751", "start_date": "2022-01-01"})
        assert out["latest"]["period"] == "2026M08"
        assert out["trend_direction"] == "rising"
        assert out["cagr_pct"] > 0
        assert len(out["recent_yoy"]) == 12


async def test_upstream_outage_is_reported_cleanly(settings: Settings) -> None:
    with respx.mock:
        respx.get(f"{INE}/DATOS_SERIE/IPC290751").mock(return_value=httpx.Response(503))
        async with Client(create_server(settings)) as c:
            msg = await call_error(c, "get_series_data", {"series_code": "IPC290751"})
    assert "INE is not responding (HTTP 503) after 3 attempts" in msg


async def test_search_open_datasets(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        out = await call(client, "search_open_datasets", {"query": "vivienda", "limit": 2})
        assert len(out["datasets"]) == 2 and out["has_more"] is True
        assert "CSV" in out["datasets"][0]["formats"]


async def test_resources(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        uris = {str(r.uri) for r in (await client.list_resources()).resources}
        assert {"ine://operations", "ine://guide"} <= uris
        ops = await client.read_resource("ine://operations")
        assert "IPC (25) - Índice de Precios de Consumo (IPC)" in ops.contents[0].text
        latest = await client.read_resource("ine://series/EPA452434/latest")
        assert '"code": "EPA452434"' in latest.contents[0].text
        guide = await client.read_resource("ine://guide")
        assert "IPC290751" in guide.contents[0].text


async def test_prompts(settings: Settings, mock_api: respx.Router) -> None:
    async with Client(create_server(settings)) as client:
        names = {p.name for p in (await client.list_prompts()).prompts}
        assert names == {"explain_indicator", "compare_indicators"}
        prompt = await client.get_prompt("explain_indicator", {"series_code": "IPC290751"})
        text = prompt.messages[0].content.text
        assert "analyze_series" in text and "IPC290751" in text
