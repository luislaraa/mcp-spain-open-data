"""Pydantic models returned by the tools. They double as the tools' JSON output schemas."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------- INE catalogue


class Operation(BaseModel):
    """A statistical operation (survey / statistic), e.g. IPC = Consumer Price Index."""

    code: str = Field(description="Short INE code, e.g. 'IPC'. Use it with search_tables.")
    id: int
    name: str
    ioe_code: str | None = Field(None, description="Code in the national statistics inventory (IOE).")


class Table(BaseModel):
    id: int = Field(description="Table id. Use it with list_table_series.")
    name: str
    periodicity: str
    first_year: int | None = None
    last_year: int | None = Field(
        None, description="Year of the last period, only when INE reports an end (closed or older-base tables)."
    )
    last_updated: dt.date | None = None


class SeriesInfo(BaseModel):
    code: str = Field(description="Series code, e.g. 'IPC290751'. Use it with get_series_data / analyze_series.")
    name: str
    periodicity: str


class SearchOperationsResult(BaseModel):
    query: str
    total_matches: int
    operations: list[Operation]
    hint: str | None = None


class SearchTablesResult(BaseModel):
    operation: str
    query: str | None
    total_matches: int
    offset: int
    next_offset: int | None = Field(None, description="Pass as `offset` to get the next page; null = no more.")
    tables: list[Table]


class ListSeriesResult(BaseModel):
    table_id: int
    query: str | None
    total_matches: int
    offset: int
    next_offset: int | None = Field(None, description="Pass as `offset` to get the next page; null = no more.")
    series: list[SeriesInfo]


# ---------------------------------------------------------------------------- INE observations


class Observation(BaseModel):
    period: str = Field(description="INE period label, e.g. '2025M08', '2025T2', '2024'.")
    date: dt.date = Field(description="First day of the period.")
    value: float | None = Field(description="null when the value is confidential or missing.")
    provisional: bool = False


class SeriesData(BaseModel):
    code: str
    name: str
    unit: str | None = None
    scale: str | None = None
    periodicity: str
    periods_per_year: int | None = None
    n_observations: int
    truncated: bool = Field(False, description="True if older observations were dropped to respect max_points.")
    observations: list[Observation]


# ---------------------------------------------------------------------------- analysis


class PointValue(BaseModel):
    period: str
    value: float


class YoYPoint(BaseModel):
    period: str
    pct_change: float | None = Field(description="% change vs same period one year earlier.")
    abs_change: float = Field(description="Change in the series' own units (percentage points for rates).")


class SeriesAnalysis(BaseModel):
    code: str
    name: str
    unit: str | None
    periodicity: str
    period_start: str
    period_end: str
    n_observations: int
    latest: PointValue
    mean: float
    median: float
    std: float
    min: PointValue
    max: PointValue
    total_change_pct: float | None = Field(description="% change between first and last observation.")
    cagr_pct: float | None = Field(description="Compound annual growth rate over the window, in %.")
    latest_yoy: YoYPoint | None = None
    mean_yoy_pct: float | None = Field(None, description="Average year-over-year % change in the window.")
    recent_yoy: list[YoYPoint] = Field(default_factory=list, description="Up to the last 12 YoY points.")
    trend_slope_per_year: float | None = Field(None, description="OLS slope of value vs time, in units per year.")
    trend_r2: float | None = None
    trend_direction: str | None = Field(None, description="'rising', 'falling' or 'flat'.")
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------- datos.gob.es


class Dataset(BaseModel):
    title: str
    url: str = Field(description="Dataset page on datos.gob.es.")
    description: str | None = None
    publisher: str | None = Field(None, description="Publisher id (DIR3 code) from datos.gob.es.")
    theme: str | None = None
    modified: str | None = None
    formats: list[str] = Field(default_factory=list)
    sample_download_urls: list[str] = Field(default_factory=list)


class SearchDatasetsResult(BaseModel):
    query: str
    page: int
    has_more: bool
    datasets: list[Dataset]
