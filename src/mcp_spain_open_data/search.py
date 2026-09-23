"""Accent-insensitive keyword matching, with a small English -> Spanish synonym map.

INE names are Spanish ("Índice de Precios de Consumo"), but LLM users often ask in English
("inflation"). Expanding a handful of common terms makes the first search succeed far more often.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import TypeVar

T = TypeVar("T")

SYNONYMS: dict[str, tuple[str, ...]] = {
    "inflation": ("precios", "ipc"),
    "cpi": ("ipc", "precios de consumo"),
    "prices": ("precios",),
    "price": ("precios",),
    "unemployment": ("paro", "poblacion activa"),
    "unemployed": ("paro", "parados"),
    "employment": ("empleo", "ocupados", "poblacion activa"),
    "jobs": ("empleo", "ocupados"),
    "labour": ("laboral", "trabajo"),
    "labor": ("laboral", "trabajo"),
    "wages": ("salarios", "coste laboral", "salarial"),
    "salary": ("salarios", "salarial"),
    "population": ("poblacion", "padron"),
    "births": ("nacimientos",),
    "deaths": ("defunciones",),
    "migration": ("migraciones",),
    "gdp": ("contabilidad nacional", "pib"),
    "housing": ("vivienda",),
    "house": ("vivienda",),
    "rent": ("alquiler",),
    "tourism": ("turismo", "turistas", "hotel"),
    "tourists": ("turistas", "turismo"),
    "hotels": ("hotel", "hoteleros", "alojamientos"),
    "industry": ("industrial", "industria"),
    "construction": ("construccion",),
    "retail": ("comercio al por menor",),
    "trade": ("comercio",),
    "companies": ("empresas",),
    "business": ("empresas",),
    "income": ("renta", "ingresos"),
    "poverty": ("pobreza", "condiciones de vida"),
    "education": ("educacion", "formacion"),
    "health": ("salud", "sanitaria"),
    "environment": ("medio ambiente", "ambiental"),
    "energy": ("energia", "energetico"),
    "agriculture": ("agraria", "agricola"),
    "mortgages": ("hipotecas",),
    # Spanish colloquial terms that do not appear in official operation names
    "paro": ("poblacion activa", "desempleo"),
    "desempleo": ("paro", "poblacion activa"),
    "inflacion": ("precios de consumo", "ipc"),
    "pib": ("contabilidad nacional",),
    "sueldos": ("salarios", "coste laboral", "salarial"),
}


def normalize(text: str) -> str:
    """Lowercase, strip accents and collapse whitespace: 'Índice  de Precios' -> 'indice de precios'."""
    decomposed = unicodedata.normalize("NFKD", text)
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", no_accents.lower()).strip()


def _alternatives(token: str) -> tuple[str, ...]:
    return (token, *SYNONYMS.get(token, ()))


def keyword_filter(items: Iterable[T], query: str, *fields: Callable[[T], str | None]) -> list[T]:
    """Return items where every query token (or one of its synonyms) appears in some field.

    Ranking: an exact field match (e.g. the code 'IPC') first, then items matching more of the
    query's alternatives (so 'inflation' ranks IPC, which hits both 'precios' and 'ipc', above
    other price indices), then the original upstream order.

    If no item matches *all* tokens, items matching *any* token are returned instead (same ranking),
    so a multi-word query like 'turismo hotel' still finds something useful.
    """
    tokens = [t for t in normalize(query).split(" ") if t]
    items = list(items)
    if not tokens:
        return items
    whole = normalize(query)

    strict: list[tuple[int, int, int, T]] = []
    loose: list[tuple[int, int, int, T]] = []
    for index, item in enumerate(items):
        haystacks = [normalize(v) for f in fields if (v := f(item))]
        words = set(" ".join(haystacks).split(" "))
        blob = " | ".join(haystacks)
        hits_per_token = [[alt for alt in _alternatives(tok) if alt in blob] for tok in tokens]
        if not any(hits_per_token):
            continue
        # Whole-word hits count double so 'ipc' (the code) beats 'ipc' inside 'ipca'.
        score = sum(2 if alt in words else 1 for hits in hits_per_token for alt in hits)
        exact = 0 if whole in haystacks else 1
        (strict if all(hits_per_token) else loose).append((exact, -score, index, item))
    chosen = strict or loose
    chosen.sort(key=lambda s: s[:3])
    return [item for *_, item in chosen]
