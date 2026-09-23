"""Shared fixtures. All HTTP is mocked with respx using real responses recorded from the APIs
(see tests/fixtures/, captured September 2026), so the suite runs offline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from mcp_spain_open_data.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"
INE = "https://servicios.ine.es/wstempus/js/ES"
DATOSGOB = "https://datos.gob.es/apidata"


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        ine_base_url=INE,
        datosgob_base_url=DATOSGOB,
        cache_dir=tmp_path / "cache",
        backoff_base_s=0.0,  # no real sleeping in tests
        max_retries=2,
        timeout_s=5,
    )


@pytest.fixture
def mock_api():
    """respx router pre-loaded with the recorded INE and datos.gob.es responses."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{INE}/OPERACIONES_DISPONIBLES").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_operaciones_disponibles.json"))
        )
        router.get(f"{INE}/TABLAS_OPERACION/IPC").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_tablas_operacion_IPC.json"))
        )
        # Unknown operation: INE answers 200 with an empty body.
        router.get(f"{INE}/TABLAS_OPERACION/NOPE").mock(return_value=httpx.Response(200, content=b""))
        # INE redirects series listings to a /jsCache/ mirror; reproduce that hop.
        router.get(f"{INE}/SERIES_TABLA/65334").mock(
            return_value=httpx.Response(301, headers={"Location": "/wstempus/jsCache/ES/SERIES_TABLA/65334"})
        )
        router.get("https://servicios.ine.es/wstempus/jsCache/ES/SERIES_TABLA/65334").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_series_tabla_65334.json"))
        )
        router.get(f"{INE}/SERIES_TABLA/24077").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_series_tabla_24077.json"))
        )
        router.get(f"{INE}/DATOS_SERIE/IPC290751").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_datos_serie_IPC290751_2022_2026.json"))
        )
        router.get(f"{INE}/DATOS_SERIE/EPA452434").mock(
            return_value=httpx.Response(200, json=load_fixture("ine_datos_serie_EPA452434_nult12.json"))
        )
        router.get(f"{INE}/DATOS_SERIE/NOPE123").mock(return_value=httpx.Response(200, content=b""))
        router.get(url__regex=rf"{DATOSGOB}/catalog/dataset/title/.*\.json").mock(
            return_value=httpx.Response(200, json=load_fixture("datosgob_title_vivienda.json"))
        )
        yield router
