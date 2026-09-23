from __future__ import annotations

from mcp_spain_open_data.search import keyword_filter, normalize

ITEMS = [
    ("IPCA", "Índice de Precios de Consumo Armonizado (IPCA)"),
    ("IPV", "Índice de Precios de la Vivienda (IPV)"),
    ("IPC", "Índice de Precios de Consumo (IPC)"),
    ("EPA", "Encuesta de Población Activa (EPA)"),
    ("EOH", "Encuesta de Ocupación Hotelera"),
]


def search(query: str) -> list[str]:
    return [code for code, _ in keyword_filter(ITEMS, query, lambda i: i[1], lambda i: i[0])]


def test_normalize_strips_accents_and_case() -> None:
    assert normalize("  Índice   de POBLACIÓN ") == "indice de poblacion"


def test_accent_insensitive_match() -> None:
    assert search("poblacion") == ["EPA"]


def test_exact_code_ranks_first() -> None:
    assert search("ipc")[0] == "IPC"


def test_english_synonyms() -> None:
    assert search("inflation")[0] == "IPC"
    assert search("unemployment") == ["EPA"]
    assert search("housing") == ["IPV"]


def test_all_tokens_required_when_possible() -> None:
    assert search("precios vivienda") == ["IPV"]


def test_falls_back_to_any_token() -> None:
    assert search("hotel xyz") == ["EOH"]


def test_no_match_and_empty_query() -> None:
    assert search("zzzz") == []
    assert len(search("   ")) == len(ITEMS)
