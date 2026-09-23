"""Client for the datos.gob.es catalogue (linked-data API, no key): https://datos.gob.es/es/apidata

Used as a discovery aid: INE covers official statistics, while datos.gob.es indexes datasets from
ministries, regions and city councils (with download links in CSV, JSON, PC-Axis, ...).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .http_client import JsonFetcher, NotFoundError, UpstreamError
from .models import Dataset, SearchDatasetsResult

QUERY_RE = re.compile(r"^[\w\s\-.,'()]{2,80}$", re.UNICODE)
MAX_DESCRIPTION = 300


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _pick_text(value: Any, lang: str = "es") -> str | None:
    """Fields are either a plain string or a list of {'_value': ..., '_lang': ...}."""
    items = _as_list(value)
    if not items:
        return None
    texts = [(i.get("_value"), i.get("_lang")) if isinstance(i, dict) else (str(i), None) for i in items]
    for text, item_lang in texts:
        if item_lang == lang and text:
            return str(text).strip()
    first = next((t for t, _ in texts if t), None)
    return str(first).strip() if first else None


def _last_segment(uri: Any) -> str | None:
    if not isinstance(uri, str) or not uri:
        return None
    return uri.rstrip("/").rsplit("/", 1)[-1]


def validate_query(query: str) -> str:
    query = " ".join(query.split())
    if not QUERY_RE.fullmatch(query):
        raise ValueError("The search text must be 2-80 characters of letters, digits, spaces or basic punctuation.")
    return query


def parse_dataset(item: dict[str, Any]) -> Dataset:
    formats: list[str] = []
    urls: list[str] = []
    for dist in _as_list(item.get("distribution")):
        if not isinstance(dist, dict):
            continue
        fmt = dist.get("format")
        fmt_value = fmt.get("value") if isinstance(fmt, dict) else fmt
        # Formats come either as a MIME type ('text/csv') or an EU vocabulary URI ('.../file-type/CSV').
        label = _last_segment(fmt_value) if isinstance(fmt_value, str) and "://" in fmt_value else fmt_value
        if isinstance(label, str) and label and label not in formats:
            formats.append(label)
        access = dist.get("accessURL")
        if isinstance(access, str) and len(urls) < 3:
            urls.append(access)
    description = _pick_text(item.get("description"))
    if description and len(description) > MAX_DESCRIPTION:
        description = description[: MAX_DESCRIPTION - 1].rstrip() + "…"
    return Dataset(
        title=_pick_text(item.get("title")) or "(untitled)",
        url=str(item.get("_about") or ""),
        description=description,
        publisher=_last_segment(item.get("publisher")),
        theme=_last_segment(_as_list(item.get("theme"))[0] if item.get("theme") else None),
        modified=str(item["modified"]) if item.get("modified") else None,
        formats=formats,
        sample_download_urls=urls,
    )


class DatosGobClient:
    def __init__(self, fetcher: JsonFetcher, base_url: str, *, ttl_s: float) -> None:
        self._fetch = fetcher
        self._base = base_url.rstrip("/")
        self._ttl = ttl_s

    async def search_datasets(self, query: str, *, limit: int = 10, page: int = 0) -> SearchDatasetsResult:
        query = validate_query(query)
        url = f"{self._base}/catalog/dataset/title/{quote(query, safe='')}.json"
        try:
            payload = await self._fetch.get_json(url, params={"_pageSize": limit, "_page": page}, ttl_s=self._ttl)
        except NotFoundError:
            return SearchDatasetsResult(query=query, page=page, has_more=False, datasets=[])
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise UpstreamError("datos.gob.es returned an unexpected response shape.")
        items = [i for i in _as_list(result.get("items")) if isinstance(i, dict)]
        return SearchDatasetsResult(
            query=query,
            page=page,
            has_more=bool(result.get("next")) and len(items) >= limit,
            datasets=[parse_dataset(i) for i in items[:limit]],
        )
