"""Thin typed client for the INE Tempus3 JSON API (https://www.ine.es/dyngs/DataLab/manual.html?cid=45).

Hierarchy: operation (e.g. IPC) -> tables (e.g. 24077) -> series (e.g. IPC290751) -> observations.
No API key is required.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any
from urllib.parse import quote

from .http_client import JsonFetcher, NotFoundError, UpstreamError
from .models import Observation, Operation, SeriesData, SeriesInfo, Table

# FK_Periodicidad ids, from GET /PERIODICIDADES
PERIODICITY: dict[int, str] = {
    0: "detail",
    1: "monthly",
    2: "bimonthly",
    3: "quarterly",
    4: "four-monthly",
    6: "half-yearly",
    7: "weekly",
    8: "weekly",
    12: "annual",
    13: "biennial",
    14: "biennial",
    30: "daily",
    31: "daily",
    100: "irregular",
}
PERIODS_PER_YEAR: dict[str, int] = {
    "monthly": 12,
    "bimonthly": 6,
    "quarterly": 4,
    "four-monthly": 3,
    "half-yearly": 2,
    "annual": 1,
}

OPERATION_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
SERIES_RE = re.compile(r"^[A-Za-z]{1,12}[0-9]{1,12}$")
SERIES_PAGE_SIZE = 500  # INE pages SERIES_TABLA in blocks of 500
MAX_SERIES_PAGES = 20


def periodicity_name(fk: Any) -> str:
    try:
        return PERIODICITY.get(int(fk), f"other({fk})")
    except (TypeError, ValueError):
        return "unknown"


def _ms_to_date(value: Any) -> dt.date | None:
    """INE timestamps are epoch-ms at *Madrid* midnight (22:00/23:00 UTC the day before).

    Adding 12h before taking the UTC date lands safely inside the right calendar day
    without needing tz data.
    """
    if not isinstance(value, int | float):
        return None
    return (dt.datetime.fromtimestamp(value / 1000, tz=dt.UTC) + dt.timedelta(hours=12)).date()


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def validate_operation(operation: str) -> str:
    operation = operation.strip()
    if not OPERATION_RE.fullmatch(operation):
        raise ValueError(
            f"Invalid operation {operation!r}: use an INE operation code such as 'IPC' or 'EPA', "
            "or its numeric id (see search_operations)."
        )
    return operation


def validate_series_code(code: str) -> str:
    code = code.strip().upper()
    if not SERIES_RE.fullmatch(code):
        raise ValueError(
            f"Invalid series code {code!r}: INE series codes look like 'IPC290751' or 'EPA452434' "
            "(see list_table_series)."
        )
    return code


class INEClient:
    def __init__(self, fetcher: JsonFetcher, base_url: str, *, catalog_ttl_s: float, data_ttl_s: float) -> None:
        self._fetch = fetcher
        self._base = base_url.rstrip("/")
        self._catalog_ttl = catalog_ttl_s
        self._data_ttl = data_ttl_s

    def _url(self, function: str, arg: str | None = None) -> str:
        url = f"{self._base}/{function}"
        return f"{url}/{quote(arg, safe='')}" if arg is not None else url

    async def _get_list(self, url: str, params: dict[str, Any] | None, ttl: float) -> list[dict[str, Any]]:
        payload = await self._fetch.get_json(url, params=params, ttl_s=ttl)
        if not isinstance(payload, list):
            raise UpstreamError("INE returned an unexpected response shape (expected a list).")
        return [p for p in payload if isinstance(p, dict)]

    # ------------------------------------------------------------------ catalogue

    async def operations(self) -> list[Operation]:
        rows = await self._get_list(self._url("OPERACIONES_DISPONIBLES"), None, self._catalog_ttl)
        return [
            Operation(
                code=str(r.get("Codigo") or r.get("Id")),
                id=int(r["Id"]),
                name=str(r.get("Nombre", "")).strip(),
                ioe_code=r.get("Cod_IOE"),
            )
            for r in rows
            if "Id" in r
        ]

    async def tables(self, operation: str) -> list[Table]:
        operation = validate_operation(operation)
        try:
            rows = await self._get_list(self._url("TABLAS_OPERACION", operation), None, self._catalog_ttl)
        except NotFoundError:
            raise NotFoundError(
                f"INE has no tables for operation {operation!r}. Check the code with search_operations."
            ) from None
        tables = []
        for r in rows:
            if "Id" not in r:
                continue
            tables.append(
                Table(
                    id=int(r["Id"]),
                    name=str(r.get("Nombre", "")).strip(),
                    periodicity=periodicity_name(r.get("FK_Periodicidad")),
                    first_year=_int_or_none(r.get("Anyo_Periodo_ini")),
                    last_year=_int_or_none(r.get("Anyo_Periodo_fin")),
                    last_updated=_ms_to_date(r.get("Ultima_Modificacion")),
                )
            )
        return tables

    async def table_series(self, table_id: int) -> list[SeriesInfo]:
        url = self._url("SERIES_TABLA", str(int(table_id)))
        try:
            rows = await self._get_list(url, None, self._catalog_ttl)
            # Only large tables are paginated; keep fetching while pages are full and add new codes.
            page = 2
            seen = {r.get("COD") for r in rows}
            last_page_len = len(rows)
            while last_page_len >= SERIES_PAGE_SIZE and page <= MAX_SERIES_PAGES:
                more = await self._get_list(url, {"page": page}, self._catalog_ttl)
                fresh = [r for r in more if r.get("COD") not in seen]
                if not fresh:
                    break
                rows.extend(fresh)
                seen.update(r.get("COD") for r in fresh)
                last_page_len = len(more)
                page += 1
        except NotFoundError:
            raise NotFoundError(f"INE has no series for table {table_id}. Check the id with search_tables.") from None
        return [
            SeriesInfo(
                code=str(r["COD"]),
                name=str(r.get("Nombre", "")).strip(),
                periodicity=periodicity_name(r.get("FK_Periodicidad")),
            )
            for r in rows
            if r.get("COD")
        ]

    # ------------------------------------------------------------------ observations

    async def series_data(
        self,
        code: str,
        *,
        start: dt.date | None = None,
        end: dt.date | None = None,
        last_n: int | None = None,
    ) -> SeriesData:
        code = validate_series_code(code)
        params: dict[str, Any] = {"det": 2}
        if start or end:
            lo = (start or dt.date(1900, 1, 1)).strftime("%Y%m%d")
            hi = (end or dt.date.today()).strftime("%Y%m%d")
            params["date"] = f"{lo}:{hi}"
        elif last_n:
            params["nult"] = int(last_n)

        try:
            payload = await self._fetch.get_json(self._url("DATOS_SERIE", code), params=params, ttl_s=self._data_ttl)
        except NotFoundError:
            raise NotFoundError(
                f"INE has no data for series {code!r} in that range. Check the code with list_table_series "
                "or widen the date range."
            ) from None
        if not isinstance(payload, dict):
            raise UpstreamError("INE returned an unexpected response shape (expected an object).")

        observations: list[Observation] = []
        fk_periodicity: Any = None
        for point in payload.get("Data") or []:
            periodo = point.get("Periodo") if isinstance(point.get("Periodo"), dict) else {}
            fk_periodicity = periodo.get("FK_Periodicidad", fk_periodicity)
            date = self._period_start(point, periodo)
            if date is None:
                continue
            tipo = point.get("TipoDato") if isinstance(point.get("TipoDato"), dict) else {}
            value = point.get("Valor")
            observations.append(
                Observation(
                    period=str(point.get("NombrePeriodo") or point.get("Anyo") or date.isoformat()),
                    date=date,
                    value=None if point.get("Secreto") or value is None else float(value),
                    provisional=bool(tipo.get("Codigo")) and tipo.get("Codigo") != "D",
                )
            )
        observations.sort(key=lambda o: o.date)
        if last_n and len(observations) > last_n:
            observations = observations[-last_n:]

        periodicity = periodicity_name(fk_periodicity) if fk_periodicity is not None else "unknown"
        unit = payload.get("Unidad") if isinstance(payload.get("Unidad"), dict) else {}
        scale = payload.get("Escala") if isinstance(payload.get("Escala"), dict) else {}
        scale_name = str(scale.get("Nombre") or "").strip() or None
        return SeriesData(
            code=str(payload.get("COD") or code),
            name=str(payload.get("Nombre") or "").strip(),
            unit=(str(unit.get("Nombre")).strip() or None) if unit.get("Nombre") else None,
            scale=scale_name,
            periodicity=periodicity,
            periods_per_year=PERIODS_PER_YEAR.get(periodicity),
            n_observations=len(observations),
            observations=observations,
        )

    @staticmethod
    def _period_start(point: dict[str, Any], periodo: dict[str, Any]) -> dt.date | None:
        year = _int_or_none(point.get("Anyo"))
        month = _int_or_none(periodo.get("Mes_inicio"))
        day = _int_or_none(periodo.get("Dia_inicio"))
        if year and month and day:
            try:
                return dt.date(year, month, day)
            except ValueError:
                pass
        return _ms_to_date(point.get("Fecha"))
