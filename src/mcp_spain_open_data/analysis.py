"""Descriptive analytics for a single time series, computed with pandas/numpy.

Kept as pure functions over `SeriesData` so they are trivially unit-testable offline.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .models import PointValue, SeriesAnalysis, SeriesData, YoYPoint

RATE_UNIT_HINTS = ("tasa", "porcentaje", "%", "tanto por")
FLAT_THRESHOLD = 0.005  # |slope per year| below 0.5% of the mean level => "flat"


def _round(value: float | None, digits: int = 4) -> float | None:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None
    return round(float(value), digits)


def to_frame(series: SeriesData) -> pd.DataFrame:
    """Observations -> DataFrame indexed by period start date, dropping missing/confidential values."""
    df = pd.DataFrame(
        [{"date": o.date, "period": o.period, "value": o.value} for o in series.observations],
        columns=["date", "period", "value"],
    )
    df = df.dropna(subset=["value"])
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").drop_duplicates("date", keep="last").set_index("date")


def year_over_year(df: pd.DataFrame) -> pd.DataFrame:
    """Match each observation with the one exactly one year earlier (robust to gaps, any frequency)."""
    previous = df[["value"]].copy()
    previous.index = previous.index + pd.DateOffset(years=1)
    joined = df.join(previous, rsuffix="_prev", how="inner")
    joined["abs_change"] = joined["value"] - joined["value_prev"]
    prev_nonzero = joined["value_prev"].where(joined["value_prev"] != 0)
    joined["pct_change"] = (joined["value"] / prev_nonzero - 1) * 100
    return joined


def linear_trend(df: pd.DataFrame) -> tuple[float, float] | None:
    """OLS fit of value on time (in years). Returns (slope per year, R²)."""
    if len(df) < 3:
        return None
    years = (df.index - df.index[0]).days.to_numpy(dtype=float) / 365.25
    values = df["value"].to_numpy(dtype=float)
    if np.ptp(years) == 0:
        return None
    slope, intercept = np.polyfit(years, values, 1)
    fitted = slope * years + intercept
    ss_res = float(np.sum((values - fitted) ** 2))
    ss_tot = float(np.sum((values - values.mean()) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 1.0
    return float(slope), float(r2)


def _direction(slope: float, level: float) -> str:
    if abs(slope) / (abs(level) or 1.0) < FLAT_THRESHOLD:
        return "flat"
    return "rising" if slope > 0 else "falling"


def analyze(series: SeriesData, *, recent_yoy_points: int = 12) -> SeriesAnalysis:
    df = to_frame(series)
    if df.empty:
        raise ValueError(f"Series {series.code} has no numeric observations in the requested window.")

    notes: list[str] = []
    first, last = df.iloc[0], df.iloc[-1]
    values = df["value"]
    min_ts, max_ts = values.idxmin(), values.idxmax()

    total_change = (last.value / first.value - 1) * 100 if first.value not in (0, None) else None
    span_years = (df.index[-1] - df.index[0]).days / 365.25
    cagr = None
    if span_years >= 1 and first.value > 0 and last.value > 0:
        cagr = ((last.value / first.value) ** (1 / span_years) - 1) * 100
    elif span_years < 1:
        notes.append("Window shorter than one year: CAGR and year-over-year figures are not available.")

    yoy = year_over_year(df)
    yoy_points = [
        YoYPoint(period=str(row.period), pct_change=_round(row.pct_change, 3), abs_change=_round(row.abs_change, 4))
        for row in yoy.tail(recent_yoy_points).itertuples()
    ]

    unit = (series.unit or "").lower()
    if any(hint in unit for hint in RATE_UNIT_HINTS) or "tasa" in series.name.lower():
        notes.append("This series is a rate/percentage: prefer abs_change (percentage points) over pct_change.")
    if any(o.provisional for o in series.observations):
        notes.append("Some observations are provisional and may be revised by INE.")
    dropped = len(series.observations) - len(df)
    if dropped:
        notes.append(f"{dropped} observation(s) without a value (missing or confidential) were ignored.")

    trend = linear_trend(df)
    direction = _direction(trend[0], float(values.mean())) if trend else None

    return SeriesAnalysis(
        code=series.code,
        name=series.name,
        unit=series.unit,
        periodicity=series.periodicity,
        period_start=str(first.period),
        period_end=str(last.period),
        n_observations=len(df),
        latest=PointValue(period=str(last.period), value=float(last.value)),
        mean=_round(values.mean()) or 0.0,
        median=_round(values.median()) or 0.0,
        std=_round(values.std(ddof=1) if len(values) > 1 else 0.0) or 0.0,
        min=PointValue(period=str(df.loc[min_ts, "period"]), value=float(values[min_ts])),
        max=PointValue(period=str(df.loc[max_ts, "period"]), value=float(values[max_ts])),
        total_change_pct=_round(total_change, 3),
        cagr_pct=_round(cagr, 3),
        latest_yoy=yoy_points[-1] if yoy_points else None,
        mean_yoy_pct=_round(yoy["pct_change"].mean(), 3) if not yoy.empty else None,
        recent_yoy=yoy_points,
        trend_slope_per_year=_round(trend[0]) if trend else None,
        trend_r2=_round(trend[1], 3) if trend else None,
        trend_direction=direction,
        notes=notes,
    )
