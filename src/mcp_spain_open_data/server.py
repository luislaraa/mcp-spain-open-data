"""MCP server exposing Spanish public statistics (INE) and the datos.gob.es catalogue to LLMs.

Run `mcp-spain-open-data --help` for transport options.
"""

from __future__ import annotations

import argparse
import datetime as dt
import inspect
import json
import logging
import os
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Annotated, Any, TypeVar

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import __version__
from .analysis import analyze
from .config import Settings
from .datosgob import DatosGobClient
from .http_client import DiskCache, JsonFetcher, UpstreamError
from .ine import INEClient
from .models import (
    ListSeriesResult,
    SearchDatasetsResult,
    SearchOperationsResult,
    SearchTablesResult,
    SeriesAnalysis,
    SeriesData,
)
from .search import keyword_filter

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
Tools over official Spanish statistics from INE (Instituto Nacional de Estadística).
Typical workflow:
  1. search_operations("paro")        -> find the statistical operation (e.g. EPA, IPC)
  2. search_tables("EPA", "tasa paro") -> find a table inside that operation
  3. list_table_series(65334, "Total Nacional") -> find the exact series code
  4. get_series_data / analyze_series  -> fetch observations or compute YoY, CAGR and trend
INE names are in Spanish; English keywords like 'inflation' or 'unemployment' are expanded to Spanish.
Use search_open_datasets to discover other public datasets (ministries, regions, cities) on datos.gob.es.
Always cite the series code and period when you report a number.
"""

F = TypeVar("F", bound=Callable[..., Any])

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)


@dataclass
class AppState:
    ine: INEClient
    datosgob: DatosGobClient


def _state(ctx: Context) -> AppState:
    return ctx.request_context.lifespan_context


@contextmanager
def _tool_errors() -> Iterator[None]:
    """Turn expected failures into ToolError so the model sees a clear, actionable message."""
    try:
        yield
    except (ValueError, UpstreamError) as exc:
        raise ToolError(str(exc)) from exc


DISCONTINUED_AFTER_YEARS = 2


def _page(total: int, offset: int, limit: int) -> int | None:
    return offset + limit if offset + limit < total else None


def create_server(settings: Settings | None = None) -> MCPServer:
    settings = settings or Settings.from_env()
    # Static resources get no Context in this SDK, so the lifespan also publishes its state here.
    live: dict[str, AppState] = {}

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[AppState]:
        cache = DiskCache(settings.cache_dir if settings.cache_enabled else None)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.timeout_s),
            headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
        ) as client:

            def fetcher(name: str) -> JsonFetcher:
                return JsonFetcher(
                    client,
                    cache,
                    service_name=name,
                    max_retries=settings.max_retries,
                    backoff_base_s=settings.backoff_base_s,
                )

            state = AppState(
                ine=INEClient(
                    fetcher("INE"),
                    settings.ine_base_url,
                    catalog_ttl_s=settings.catalog_ttl_s,
                    data_ttl_s=settings.data_ttl_s,
                ),
                datosgob=DatosGobClient(
                    fetcher("datos.gob.es"), settings.datosgob_base_url, ttl_s=settings.catalog_ttl_s
                ),
            )
            live["state"] = state
            try:
                yield state
            finally:
                live.pop("state", None)

    logging.getLogger("httpx").setLevel(logging.WARNING)  # one INFO line per request is too chatty
    mcp = MCPServer(
        name="spain-open-data",
        title="Spain Open Data (INE)",
        description="Official Spanish statistics from INE and the datos.gob.es catalogue.",
        instructions=INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
        log_level=settings.log_level,
    )

    def tool(title: str) -> Callable[[F], F]:
        """Register a read-only tool; the (dedented) docstring becomes the description the LLM reads."""

        def decorator(fn: F) -> F:
            description = inspect.cleandoc(fn.__doc__ or "")
            return mcp.tool(title=title, description=description, annotations=READ_ONLY)(fn)

        return decorator

    # ------------------------------------------------------------------------------------ tools

    @tool("Search INE statistical operations")
    async def search_operations(
        ctx: Context,
        query: Annotated[
            str,
            Field(
                min_length=1,
                max_length=100,
                description="Keywords, ideally Spanish (e.g. 'precios consumo', 'paro', 'turismo'). "
                "Common English terms are translated.",
            ),
        ],
        limit: Annotated[int, Field(ge=1, le=50, description="Maximum results to return.")] = 10,
    ) -> SearchOperationsResult:
        """Find INE statistical operations (surveys/statistics such as IPC = CPI, EPA = Labour Force Survey)
        whose name or code matches the keywords. Returns operation codes to use with `search_tables`."""
        with _tool_errors():
            operations = await _state(ctx).ine.operations()
            matches = keyword_filter(operations, query, lambda o: o.name, lambda o: o.code)
            hint = None
            if not matches:
                hint = "No match. Try a broader or Spanish keyword, e.g. 'precios', 'poblacion', 'empresas'."
            return SearchOperationsResult(
                query=query, total_matches=len(matches), operations=matches[:limit], hint=hint
            )

    @tool("Search tables in an INE operation")
    async def search_tables(
        ctx: Context,
        operation: Annotated[
            str, Field(description="Operation code or id from search_operations, e.g. 'IPC', 'EPA' or '25'.")
        ],
        query: Annotated[
            str | None,
            Field(max_length=100, description="Optional keywords to filter table names, e.g. 'tasa paro sexo'."),
        ] = None,
        include_discontinued: Annotated[
            bool,
            Field(description="Include tables whose last period is more than 2 years old (old bases, closed series)."),
        ] = False,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> SearchTablesResult:
        """List the data tables published under an INE operation, optionally filtered by keywords.
        Large operations (EPA has 1000+ tables) are paginated: use `offset`/`next_offset`."""
        with _tool_errors():
            tables = await _state(ctx).ine.tables(operation)
            if not include_discontinued:
                cutoff = dt.date.today().year - DISCONTINUED_AFTER_YEARS
                tables = [t for t in tables if t.last_year is None or t.last_year >= cutoff]
            if query:
                tables = keyword_filter(tables, query, lambda t: t.name)
            return SearchTablesResult(
                operation=operation,
                query=query,
                total_matches=len(tables),
                offset=offset,
                next_offset=_page(len(tables), offset, limit),
                tables=tables[offset : offset + limit],
            )

    @tool("List series in an INE table")
    async def list_table_series(
        ctx: Context,
        table_id: Annotated[int, Field(gt=0, description="Table id from search_tables, e.g. 24077.")],
        query: Annotated[
            str | None,
            Field(
                max_length=100,
                description="Optional keywords to filter series names, e.g. 'Madrid mujeres' or 'Total Nacional'.",
            ),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> ListSeriesResult:
        """List the time series (one per combination of breakdowns, e.g. region x sex) in an INE table.
        Returns series codes to use with `get_series_data` and `analyze_series`."""
        with _tool_errors():
            series = await _state(ctx).ine.table_series(table_id)
            if query:
                series = keyword_filter(series, query, lambda s: s.name, lambda s: s.code)
            return ListSeriesResult(
                table_id=table_id,
                query=query,
                total_matches=len(series),
                offset=offset,
                next_offset=_page(len(series), offset, limit),
                series=series[offset : offset + limit],
            )

    @tool("Get observations of an INE series")
    async def get_series_data(
        ctx: Context,
        series_code: Annotated[str, Field(description="INE series code, e.g. 'IPC290751'.")],
        start_date: Annotated[
            dt.date | None, Field(description="First date to include (YYYY-MM-DD). Optional.")
        ] = None,
        end_date: Annotated[dt.date | None, Field(description="Last date to include (YYYY-MM-DD). Optional.")] = None,
        last_n: Annotated[
            int | None,
            Field(ge=1, le=500, description="Only the N most recent observations. Default 24 if no dates given."),
        ] = None,
        max_points: Annotated[
            int, Field(ge=1, le=500, description="Hard cap on returned points (most recent are kept).")
        ] = 120,
    ) -> SeriesData:
        """Fetch the observations of one INE series for a date range (or the latest N values),
        with unit, periodicity and a provisional-data flag per point."""
        with _tool_errors():
            if start_date and end_date and start_date > end_date:
                raise ValueError("start_date must be on or before end_date.")
            if not (start_date or end_date or last_n):
                last_n = 24
            data = await _state(ctx).ine.series_data(series_code, start=start_date, end=end_date, last_n=last_n)
            if len(data.observations) > max_points:
                data.observations = data.observations[-max_points:]
                data.truncated = True
                data.n_observations = len(data.observations)
            return data

    @tool("Analyze an INE series (YoY, CAGR, trend)")
    async def analyze_series(
        ctx: Context,
        series_code: Annotated[str, Field(description="INE series code, e.g. 'EPA452434'.")],
        start_date: Annotated[
            dt.date | None, Field(description="Window start (YYYY-MM-DD). Default: 10 years before end_date.")
        ] = None,
        end_date: Annotated[dt.date | None, Field(description="Window end (YYYY-MM-DD). Default: today.")] = None,
    ) -> SeriesAnalysis:
        """Compute summary statistics for a series over a window with pandas: latest value, mean/median/std,
        min/max with their periods, total % change, CAGR, year-over-year changes (in % and in absolute units /
        percentage points) and an OLS linear trend. Use this instead of doing arithmetic yourself."""
        with _tool_errors():
            end = end_date or dt.date.today()
            start = start_date or end.replace(year=end.year - 10)
            if start > end:
                raise ValueError("start_date must be on or before end_date.")
            data = await _state(ctx).ine.series_data(series_code, start=start, end=end)
            return analyze(data)

    @tool("Search datasets on datos.gob.es")
    async def search_open_datasets(
        ctx: Context,
        query: Annotated[
            str, Field(description="Text contained in the dataset title, in Spanish, e.g. 'vivienda', 'calidad aire'.")
        ],
        limit: Annotated[int, Field(ge=1, le=25)] = 10,
        page: Annotated[int, Field(ge=0, le=100)] = 0,
    ) -> SearchDatasetsResult:
        """Search the national open-data catalogue (datos.gob.es) by title. Returns dataset pages, publishers,
        formats and a few download URLs. Useful for data INE does not publish (e.g. city-level datasets)."""
        with _tool_errors():
            return await _state(ctx).datosgob.search_datasets(query, limit=limit, page=page)

    # ------------------------------------------------------------------------------------ resources

    @mcp.resource(
        "ine://operations",
        name="ine_operations",
        title="INE operations catalogue",
        description="Every INE operation as 'CODE (id) - name', one per line.",
        mime_type="text/plain",
    )
    async def operations_resource() -> str:
        if "state" not in live:
            raise ResourceError("Server is not ready yet.")
        try:
            operations = await live["state"].ine.operations()
        except UpstreamError as exc:
            raise ResourceError(str(exc)) from exc
        return "\n".join(f"{o.code} ({o.id}) - {o.name}" for o in sorted(operations, key=lambda o: o.code))

    @mcp.resource(
        "ine://series/{code}/latest",
        name="ine_series_latest",
        title="Latest values of an INE series",
        description="The 12 most recent observations of a series, as JSON.",
        mime_type="application/json",
    )
    async def series_latest_resource(code: str, ctx: Context) -> str:
        try:
            data = await _state(ctx).ine.series_data(code, last_n=12)
        except (ValueError, UpstreamError) as exc:
            raise ResourceError(str(exc)) from exc
        return json.dumps(data.model_dump(mode="json"), ensure_ascii=False)

    @mcp.resource(
        "ine://guide",
        name="ine_guide",
        title="How INE data is organised",
        mime_type="text/markdown",
    )
    def guide_resource() -> str:
        return GUIDE

    # ------------------------------------------------------------------------------------ prompts

    @mcp.prompt(title="Explain an indicator")
    def explain_indicator(series_code: str, audience: str = "a general audience") -> str:
        """Explain what an INE series measures and how it has evolved recently."""
        return (
            f"Explain the INE indicator with series code {series_code} to {audience}.\n"
            f"1. Call get_series_data(series_code='{series_code}', last_n=24) to see the recent values, "
            "unit and periodicity.\n"
            f"2. Call analyze_series(series_code='{series_code}') for the 10-year context "
            "(trend, CAGR, year-over-year changes).\n"
            "3. Write: what the indicator measures (in plain words), the latest value and period, how it compares "
            "with a year ago and with the 10-year average, and the direction of the trend.\n"
            "Cite the series code and the period for every number, mention if data is provisional, and do not "
            "speculate about causes you cannot support with the data."
        )

    @mcp.prompt(title="Compare two indicators")
    def compare_indicators(series_a: str, series_b: str, start_date: str = "2015-01-01") -> str:
        """Compare two INE series over the same window (e.g. unemployment in two regions)."""
        return (
            f"Compare INE series {series_a} and {series_b} from {start_date} to today.\n"
            f"Call analyze_series for both with start_date='{start_date}'. Check they share unit and periodicity "
            "before comparing levels; if not, compare growth rates only. Summarise in a small markdown table "
            "(latest, YoY, CAGR, trend) and two or three sentences of interpretation."
        )

    return mcp


GUIDE = """\
# How INE data is organised

* **Operation** - a statistic or survey, e.g. `IPC` (Consumer Price Index), `EPA` (Labour Force Survey),
  `CNTR2010` (Quarterly National Accounts). Find them with `search_operations`.
* **Table** - a published cross-tab inside an operation (numeric id, e.g. `24077`). Find with `search_tables`.
* **Series** - one time series inside a table, for one combination of breakdowns (e.g. *Madrid, women,
  25-54*). Codes look like `EPA452434`. Find with `list_table_series`.
* **Observation** - a value for a period. Period labels: `2025M08` (monthly), `2025T2` (quarterly),
  `2025` (annual).

Useful starting points (verified):

| Series      | What it is                                       |
|-------------|--------------------------------------------------|
| `IPC290751` | CPI, general index, national, base 2025 (monthly) |
| `EPA452434` | Unemployment rate, both sexes, national (quarterly) |

Notes: values can be provisional and revised; rates should be compared in percentage points;
tables with a `last_year` have been discontinued (often replaced by a new base year).
"""


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="mcp-spain-open-data", description=__doc__)
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default=os.environ.get("MCP_TRANSPORT", "stdio"),
        help="stdio for Claude Desktop / Claude Code (default); http for Streamable HTTP.",
    )
    parser.add_argument("--host", default=os.environ.get("MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MCP_PORT", "8000")))
    args = parser.parse_args(argv)

    server = create_server()
    if args.transport == "stdio":
        server.run("stdio")
    else:
        # Stateless + JSON responses: every request is independent, which suits a read-only data server
        # and makes horizontal scaling behind a load balancer trivial.
        server.run("streamable-http", host=args.host, port=args.port, stateless_http=True, json_response=True)


if __name__ == "__main__":
    main()
