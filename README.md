# mcp-spain-open-data

[![CI](https://github.com/luislaraa/mcp-spain-open-data/actions/workflows/ci.yml/badge.svg)](https://github.com/luislaraa/mcp-spain-open-data/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12%20|%203.13-blue)
![MCP SDK](https://img.shields.io/badge/MCP%20Python%20SDK-2.x-6f42c1)

An MCP server that lets Claude, or any other MCP client, search, fetch and analyse **official Spanish statistics**
from INE (Instituto Nacional de Estadística). It also searches the national open-data catalogue
**datos.gob.es**. Neither source needs an API key.

> **What is MCP?** The [Model Context Protocol](https://modelcontextprotocol.io) is an open standard for connecting
> LLM applications to external tools and data. A server declares typed *tools*, *resources* and *prompts*, and any
> MCP client (Claude Desktop, Claude Code, IDEs, agents) can find and call them.

The server gives an LLM three things it lacks on its own:

- **Current data.** Numbers come live from INE, so answers don't depend on the model's training cutoff.
- **Reliable figures.** Year-over-year changes, CAGR and trends are computed with pandas, so the model doesn't have
  to do the arithmetic.
- **Small, useful responses.** Output is paginated and filtered, and every value comes with its unit, periodicity
  and provisional flag.

---

## Tools

| Tool | What it does | Example call |
|---|---|---|
| `search_operations` | Keyword search over INE *operations* (surveys/statistics). Matching is accent-insensitive and translates common English terms (`inflation` → `precios`, `IPC`). | `search_operations(query="inflation")` → `IPC`, `IPCA`, … |
| `search_tables` | Lists the tables inside an operation, with keyword filtering and `offset` pagination. Discontinued tables are hidden by default. | `search_tables(operation="EPA", query="tasa paro comunidad", limit=5)` |
| `list_table_series` | Lists the time series in a table (one per region/sex/age… combination), with filtering and pagination. | `list_table_series(table_id=65334, query="Madrid ambos sexos total")` → `EPA452536` |
| `get_series_data` | Fetches observations for a date range or the latest *N* values. Each point has its period label, date, value and provisional flag. Output is capped by `max_points`. | `get_series_data(series_code="IPC290751", start_date="2024-01-01")` |
| `analyze_series` | **The data-science tool.** Uses pandas/numpy to compute latest value, mean/median/std, min/max with periods, total % change, CAGR, YoY (in % *and* in absolute units/percentage points), and an OLS trend with slope/year and R². It adds notes for rates, provisional data and gaps. | `analyze_series(series_code="EPA452434")` |
| `search_open_datasets` | Searches datos.gob.es by title. Covers datasets from ministries, regions and city councils, with formats and download URLs. | `search_open_datasets(query="calidad aire", limit=5)` |

All tools declare JSON **output schemas** (pydantic models) and the annotations `readOnlyHint` and `openWorldHint`.
They return clear, actionable error messages, for example *"Invalid series code '../X': INE series codes look
like 'IPC290751'…"*, so the model can correct itself.

**Resources:** `ine://operations` (the full catalogue), `ine://guide` (how INE data is organised) and
`ine://series/{code}/latest` (a template that returns the last 12 observations as JSON).

**Prompts:** `explain_indicator(series_code, audience)` and `compare_indicators(series_a, series_b, start_date)`.

Example output of `analyze_series(series_code="EPA452434")`, shortened. This is a real run on 2026-09-23:

```json
{
  "code": "EPA452434",
  "name": "Tasa de paro de la población. Ambos sexos. Total Nacional. Total.",
  "unit": "Tasas", "periodicity": "quarterly",
  "period_start": "2016T4", "period_end": "2026T2", "n_observations": 39,
  "latest": {"period": "2026T2", "value": 9.87},
  "max": {"period": "2017T1", "value": 18.75},
  "latest_yoy": {"period": "2026T2", "pct_change": -4.082, "abs_change": -0.42},
  "trend_direction": "falling",
  "notes": ["This series is a rate/percentage: prefer abs_change (percentage points) over pct_change."]
}
```

---

## Install and run

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). You can also use plain `pip install -e .`.

```bash
git clone https://github.com/luislaraa/mcp-spain-open-data.git
cd mcp-spain-open-data
uv sync                                                # creates .venv from uv.lock
uv run mcp-spain-open-data                             # stdio (default)
uv run mcp-spain-open-data --transport http --port 8000   # Streamable HTTP at http://127.0.0.1:8000/mcp
```

Docker (Streamable HTTP on port 8000):

```bash
docker build -t mcp-spain-open-data .
docker run --rm -p 8000:8000 mcp-spain-open-data
```

To try it interactively, use the MCP Inspector: `npx @modelcontextprotocol/inspector uv run mcp-spain-open-data`.

### Add to Claude Desktop

Edit `claude_desktop_config.json` (Settings → Developer → Edit Config) and use the absolute path of your clone:

```json
{
  "mcpServers": {
    "spain-open-data": {
      "command": "uv",
      "args": ["--directory", "/ABSOLUTE/PATH/TO/mcp-spain-open-data", "run", "mcp-spain-open-data"]
    }
  }
}
```

### Add to Claude Code

```bash
# stdio: Claude Code launches the server itself
claude mcp add spain-open-data -- uv --directory /ABSOLUTE/PATH/TO/mcp-spain-open-data run mcp-spain-open-data

# or connect to a running HTTP instance (e.g. the Docker container)
claude mcp add --transport http spain-open-data http://127.0.0.1:8000/mcp
```

### Configuration (environment variables, all optional)

| Variable | Default | Purpose |
|---|---|---|
| `MCP_TRANSPORT` / `MCP_HOST` / `MCP_PORT` | `stdio` / `127.0.0.1` / `8000` | Defaults for the CLI flags |
| `MCP_SPAIN_CACHE_DIR` | `~/.cache/mcp-spain-open-data` | On-disk JSON cache |
| `MCP_SPAIN_CACHE_ENABLED` | `true` | Turn the cache off |
| `MCP_SPAIN_CATALOG_TTL_S` / `MCP_SPAIN_DATA_TTL_S` | `86400` / `21600` | Cache TTL for catalogue lists / observations |
| `MCP_SPAIN_TIMEOUT_S` | `20` | Per-request timeout |
| `MCP_SPAIN_MAX_RETRIES` / `MCP_SPAIN_BACKOFF_BASE_S` | `3` / `0.5` | Retries with exponential backoff and jitter |
| `MCP_SPAIN_LOG_LEVEL` | `INFO` | Logs go to stderr, never stdout, because stdout carries the stdio protocol |

---

## Example session

> **Example transcript (illustrative).** The tool calls and numbers come from a real run against INE on 2026-09-23.
> The assistant's wording is a condensed illustration, not a verbatim log.

**User:** How has unemployment in Spain evolved over the last decade, and where is inflation now?

**Assistant** calls these tools:

1. `search_operations(query="unemployment")` → `EFPA`, `EPA` (Encuesta de Población Activa)
2. `search_tables(operation="EPA", query="tasa paro comunidad")` → 16 tables, including the quarterly `65334` *Tasas de paro por distintos grupos de edad, sexo y comunidad autónoma*
3. `list_table_series(table_id=65334, query="Total Nacional ambos sexos")` → `EPA452434`
4. `analyze_series(series_code="EPA452434")`
5. `analyze_series(series_code="IPC290751", start_date="2022-01-01")`

**Assistant:** Spain's unemployment rate (EPA, series `EPA452434`) was **9.87% in 2026T2**. That is 0.42 percentage
points lower than a year earlier. The decade-high in this window was 18.75% in 2017T1, and the trend has fallen
steadily since. Consumer prices (CPI, general index `IPC290751`, base 2025) were up **4.28% year-over-year in August
2026**, above the 2022–2026 average annual change of about 3.0%.

---

## Architecture

```mermaid
flowchart LR
    subgraph Clients
        CD[Claude Desktop / Claude Code]
        AG[Any MCP client / agent]
    end
    CD -- stdio --> S
    AG -- Streamable HTTP /mcp --> S

    subgraph S[mcp-spain-open-data  -  MCPServer]
        T[Tools<br/>search_operations · search_tables<br/>list_table_series · get_series_data<br/>analyze_series · search_open_datasets]
        R[Resources & prompts]
        V[pydantic validation<br/>+ output schemas]
        A[analysis.py<br/>pandas / numpy]
        K[search.py<br/>accent-insensitive + EN→ES synonyms]
        I[ine.py]
        D[datosgob.py]
        H[http_client.py<br/>timeouts · retries + backoff<br/>redirects · error mapping]
        C[(on-disk JSON cache<br/>TTL)]
    end
    T --> V
    T --> K
    T --> A
    T --> I
    T --> D
    R --> I
    I --> H
    D --> H
    H <--> C
    H -- HTTPS --> INE[(INE Tempus3 API<br/>servicios.ine.es)]
    H -- HTTPS --> DG[(datos.gob.es<br/>linked-data API)]
```

Project layout:

```
src/mcp_spain_open_data/
  server.py       MCP tools, resources, prompts, CLI (stdio | http)
  ine.py          typed INE client (operations → tables → series → observations)
  datosgob.py     datos.gob.es catalogue client
  analysis.py     pandas analytics (YoY, CAGR, OLS trend, stats)
  search.py       keyword matching and ranking
  http_client.py  retries, backoff, cache, upstream error handling
  models.py       pydantic models = tool output schemas
tests/            offline tests using recorded real API responses (tests/fixtures)
```

### Design notes

- **Built against the real API, not the docs.** Probing INE turned up three undocumented behaviours, and
  `http_client.py` handles each one:
  - Most endpoints `301`-redirect to a `/jsCache/` mirror.
  - An unknown id returns `200 OK` with an **empty body**.
  - Some errors return `200 OK` with a **plain-text** message.
- **Keeping the model's context small.** Every list has `limit`/`offset` and `next_offset`, and `get_series_data`
  is capped by `max_points`. Calling `get_series_data` with no range returns only the last 24 points.
- **Dates and periods.** INE timestamps are Madrid midnight in epoch-ms. Period starts are derived from INE's own
  period metadata, so there are no timezone off-by-one errors.
- **Year-over-year is matched by calendar date** (same period one year earlier), not by row offset. This makes it
  correct even when observations are missing. For rates, the analysis reports percentage points as well as
  relative % change.
- **Errors the model can act on.** Anticipated failures raise `ToolError` with a hint about what to call next.
  Arguments are validated with pydantic and regexes before they reach a URL path.

## Development

```bash
uv sync --extra dev
uv run ruff check . && uv run ruff format --check .
uv run pytest -q                        # offline; HTTP is mocked with respx using recorded INE responses
RUN_LIVE_TESTS=1 uv run pytest -m live  # optional: one small smoke test against the real APIs
```

The tests cover the following:
- **Retries and backoff:** 5xx and 429 responses, `Retry-After`, timeouts.
- **Cache:** TTL and corruption handling.
- **INE quirks:** redirects, empty-body not-found responses, plain-text errors.
- **Parsing:** INE and datos.gob.es responses.
- **Analytics:** checked against closed-form results and against INE's published CPI rate.
- **End to end:** a real MCP `Client` talking to the server in-process.

CI runs ruff and pytest on Python 3.11–3.13, then builds the Docker image and smoke-tests the HTTP endpoint.

## Limitations

- **Search is lexical, not semantic.** INE names are in Spanish. The English→Spanish synonym list covers common
  topics only, so an unusual English query may need Spanish keywords.
- **Operations list is not complete.** INE's `OPERACIONES_DISPONIBLES` endpoint lists about 110 operations. Some
  older or regional statistics are only reachable if you already know their code.
- **datos.gob.es is for discovery only.** Search matches titles and returns metadata and download links. The server
  doesn't download or parse those files.
- **Analytics are descriptive only.** There's no seasonal adjustment, forecasting or causal inference. The OLS trend
  is a summary, not a model. Monthly YoY figures on non-seasonally-adjusted series are still valid, because they
  compare the same month.
- **Values can change after release.** Provisional values are flagged but can still be revised. The cache (6 h by
  default for observations) can briefly serve pre-revision numbers on release days.
- **The HTTP transport has no authentication.** Bind it to localhost (the default) or put it behind an authenticating
  reverse proxy before exposing it.
- **INE doesn't publish rate limits.** The client retries politely and caches responses, but heavy automated use
  should still be spread out.

## License

MIT. Data © INE and the respective publishers on datos.gob.es, reused under their open-data terms. Cite the source
when you publish figures.
