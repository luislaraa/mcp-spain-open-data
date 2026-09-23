from __future__ import annotations

import pytest

from mcp_spain_open_data.datosgob import parse_dataset, validate_query

from .conftest import load_fixture


def test_parse_real_items() -> None:
    items = load_fixture("datosgob_title_vivienda.json")["result"]["items"]
    datasets = [parse_dataset(i) for i in items]
    assert len(datasets) == 3
    first = datasets[0]
    assert first.title.startswith("Número de viviendas")
    assert first.url.startswith("https://datos.gob.es/catalogo/")
    assert first.theme == "vivienda"
    assert all("://" not in f for d in datasets for f in d.formats)  # URIs reduced to labels
    assert all(len(d.sample_download_urls) <= 3 for d in datasets)


def test_parse_tolerates_minimal_item() -> None:
    d = parse_dataset({"_about": "https://datos.gob.es/catalogo/x", "title": "Plain title"})
    assert d.title == "Plain title" and d.formats == [] and d.description is None


def test_long_description_is_truncated() -> None:
    d = parse_dataset({"title": "t", "description": [{"_value": "a" * 1000, "_lang": "es"}]})
    assert d.description is not None and len(d.description) == 300


@pytest.mark.parametrize("bad", ["a", "x" * 81, "vivienda/../../etc", "<script>"])
def test_validate_query_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        validate_query(bad)


def test_validate_query_normalises_spaces() -> None:
    assert validate_query("  calidad   del aire ") == "calidad del aire"
