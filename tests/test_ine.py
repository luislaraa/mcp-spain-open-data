from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from mcp_spain_open_data.config import Settings
from mcp_spain_open_data.http_client import DiskCache, JsonFetcher, NotFoundError
from mcp_spain_open_data.ine import INEClient, _ms_to_date, validate_operation, validate_series_code

from .conftest import INE


@pytest.fixture
async def ine(settings: Settings) -> AsyncIterator[INEClient]:
    async with httpx.AsyncClient() as client:
        fetcher = JsonFetcher(client, DiskCache(settings.cache_dir), service_name="INE", backoff_base_s=0)
        yield INEClient(fetcher, settings.ine_base_url, catalog_ttl_s=60, data_ttl_s=60)


async def test_operations(ine: INEClient, mock_api: respx.Router) -> None:
    ops = await ine.operations()
    assert len(ops) == 112
    ipc = next(o for o in ops if o.code == "IPC")
    assert ipc.id == 25 and ipc.ioe_code == "30138"
    assert "Precios de Consumo" in ipc.name


async def test_tables(ine: INEClient, mock_api: respx.Router) -> None:
    tables = await ine.tables("IPC")
    first = tables[0]
    assert first.id == 24077
    assert first.periodicity == "monthly"
    assert first.first_year == 1961 and first.last_year is None
    assert isinstance(first.last_updated, dt.date)


async def test_tables_unknown_operation(ine: INEClient, mock_api: respx.Router) -> None:
    with pytest.raises(NotFoundError, match="search_operations"):
        await ine.tables("NOPE")


async def test_table_series_follows_redirect(ine: INEClient, mock_api: respx.Router) -> None:
    series = await ine.table_series(65334)
    assert series[0].code == "EPA452434"
    assert series[0].periodicity == "quarterly"
    assert any("Madrid" in s.name for s in series)


async def test_table_series_paginates_large_tables(ine: INEClient) -> None:
    def rows(start: int, n: int) -> list[dict]:
        return [{"COD": f"X{i}", "Nombre": f"s{i}", "FK_Periodicidad": 1} for i in range(start, start + n)]

    with respx.mock:
        route = respx.get(f"{INE}/SERIES_TABLA/1").mock(
            side_effect=lambda request: httpx.Response(
                200,
                json={None: rows(0, 500), "2": rows(500, 500), "3": rows(1000, 20)}[request.url.params.get("page")],
            )
        )
        series = await ine.table_series(1)
    assert len(series) == 1020
    assert route.call_count == 3


async def test_series_data_parsing(ine: INEClient, mock_api: respx.Router) -> None:
    data = await ine.series_data("ipc290751", start=dt.date(2022, 1, 1), end=dt.date(2026, 12, 31))
    request = mock_api.calls.last.request
    assert request.url.params["date"] == "20220101:20261231"
    assert request.url.params["det"] == "2"
    assert data.code == "IPC290751"
    assert data.unit == "Índice"
    assert data.periodicity == "monthly" and data.periods_per_year == 12
    assert data.observations[0].period == "2022M01"
    assert data.observations[0].date == dt.date(2022, 1, 1)
    assert data.observations[-1].period == "2026M08"
    assert data.n_observations == 56


async def test_series_data_last_n(ine: INEClient, mock_api: respx.Router) -> None:
    data = await ine.series_data("EPA452434", last_n=4)
    assert mock_api.calls.last.request.url.params["nult"] == "4"
    # fixture holds 12 points; the client trims defensively to what was asked
    assert [o.period for o in data.observations] == ["2025T3", "2025T4", "2026T1", "2026T2"]
    assert data.observations[-1].date == dt.date(2026, 4, 1)
    assert data.unit == "Tasas" and data.periodicity == "quarterly"


async def test_series_data_unknown_code(ine: INEClient, mock_api: respx.Router) -> None:
    with pytest.raises(NotFoundError, match="NOPE123"):
        await ine.series_data("NOPE123", last_n=5)


async def test_secret_and_provisional_values(ine: INEClient) -> None:
    payload = {
        "COD": "ABC1",
        "Nombre": "Test",
        "Data": [
            {"Fecha": 1735686000000, "Anyo": 2025, "Valor": 1.0, "Secreto": True, "TipoDato": {"Codigo": "D"}},
            {"Fecha": 1743458400000, "Anyo": 2025, "Valor": 2.0, "TipoDato": {"Codigo": "P"}},
        ],
    }
    with respx.mock:
        respx.get(f"{INE}/DATOS_SERIE/ABC1").mock(return_value=httpx.Response(200, json=payload))
        data = await ine.series_data("ABC1", last_n=2)
    assert data.observations[0].value is None
    assert data.observations[1].provisional is True
    # no Periodo block -> date derived from the Madrid-midnight timestamp
    assert data.observations[0].date == dt.date(2025, 1, 1)
    assert data.observations[1].date == dt.date(2025, 4, 1)


@pytest.mark.parametrize("bad", ["", "../etc", "IPC 1", "1234", "IPC290751;DROP", "A" * 30 + "1"])
def test_validate_series_code_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="Invalid series code"):
        validate_series_code(bad)


def test_validate_operation() -> None:
    assert validate_operation(" IPC ") == "IPC"
    assert validate_operation("25") == "25"
    with pytest.raises(ValueError):
        validate_operation("IPC/../x")


def test_ms_to_date_handles_madrid_midnight() -> None:
    # 2023-01-01 00:00 Europe/Madrid == 2022-12-31 23:00 UTC
    assert _ms_to_date(1672527600000) == dt.date(2023, 1, 1)
    # summer time: 2025-04-01 00:00 CEST == 2025-03-31 22:00 UTC
    assert _ms_to_date(1743458400000) == dt.date(2025, 4, 1)
    assert _ms_to_date("null") is None
