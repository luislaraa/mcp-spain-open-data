from __future__ import annotations

import datetime as dt

import pytest

from mcp_spain_open_data.analysis import analyze, linear_trend, to_frame, year_over_year
from mcp_spain_open_data.models import Observation, SeriesData


def make_series(values: list[float | None], *, freq: str = "annual", unit: str | None = "Euros") -> SeriesData:
    obs = []
    for i, v in enumerate(values):
        if freq == "annual":
            date, label = dt.date(2010 + i, 1, 1), str(2010 + i)
        else:  # quarterly
            year, q = 2010 + i // 4, i % 4
            date, label = dt.date(year, 1 + 3 * q, 1), f"{year}T{q + 1}"
        obs.append(Observation(period=label, date=date, value=v))
    return SeriesData(
        code="TEST1", name="Test series", unit=unit, periodicity=freq, n_observations=len(obs), observations=obs
    )


def test_constant_growth_gives_exact_cagr_and_yoy() -> None:
    series = make_series([100 * 1.1**i for i in range(6)])
    result = analyze(series)
    assert result.cagr_pct == pytest.approx(10.0, abs=0.05)  # leap days make span ≈ 5.0 years
    assert result.latest_yoy is not None
    assert result.latest_yoy.pct_change == pytest.approx(10.0, abs=1e-3)
    assert result.mean_yoy_pct == pytest.approx(10.0, abs=1e-3)
    assert result.total_change_pct == pytest.approx((1.1**5 - 1) * 100, abs=1e-2)
    assert result.trend_direction == "rising"
    assert result.min.period == "2010" and result.max.period == "2015"


def test_linear_series_trend_slope_and_r2() -> None:
    series = make_series([10 + 2 * i for i in range(8)])
    df = to_frame(series)
    slope, r2 = linear_trend(df)
    assert slope == pytest.approx(2.0, rel=0.01)
    assert r2 == pytest.approx(1.0, abs=1e-6)


def test_flat_series() -> None:
    result = analyze(make_series([5.0, 5.0, 5.0, 5.0]))
    assert result.trend_direction == "flat"
    assert result.std == 0.0


def test_yoy_matches_same_quarter_even_with_gaps() -> None:
    values: list[float | None] = [float(i) + 1 for i in range(12)]
    values[5] = None  # 2011T2 missing
    df = to_frame(make_series(values, freq="quarterly"))
    yoy = year_over_year(df)
    # 2011T2 has no value and 2012T2 has no base: both disappear, the rest line up on the calendar
    assert "2011T2" not in set(yoy["period"]) and "2012T2" not in set(yoy["period"])
    row = yoy[yoy["period"] == "2012T1"].iloc[0]
    assert row["value_prev"] == 5.0 and row["abs_change"] == 4.0


def test_rate_series_gets_percentage_point_note() -> None:
    result = analyze(make_series([12.0, 11.0, 10.5, 9.9], unit="Tasas"))
    assert any("percentage points" in n for n in result.notes)
    assert result.latest_yoy is not None and result.latest_yoy.abs_change == pytest.approx(-0.6)


def test_missing_values_are_reported() -> None:
    result = analyze(make_series([1.0, None, 3.0, 4.0]))
    assert result.n_observations == 3
    assert any("without a value" in n for n in result.notes)


def test_short_window_has_no_cagr() -> None:
    result = analyze(make_series([1.0, 2.0, 3.0], freq="quarterly"))
    assert result.cagr_pct is None and result.latest_yoy is None
    assert any("shorter than one year" in n for n in result.notes)


def test_empty_series_raises() -> None:
    with pytest.raises(ValueError, match="no numeric observations"):
        analyze(make_series([None, None]))


def test_real_cpi_fixture() -> None:
    """Cross-check against INE's own published annual CPI rate for August 2026 (the fixture's last point)."""
    from .conftest import load_fixture

    raw = load_fixture("ine_datos_serie_IPC290751_2022_2026.json")
    by_period = {d["NombrePeriodo"]: d["Valor"] for d in raw["Data"]}
    expected = (by_period["2026M08"] / by_period["2025M08"] - 1) * 100
    obs = [
        Observation(
            period=d["NombrePeriodo"],
            date=dt.date(d["Anyo"], int(d["Periodo"]["Mes_inicio"]), 1),
            value=d["Valor"],
        )
        for d in raw["Data"]
    ]
    series = SeriesData(
        code="IPC290751", name="CPI", unit="Índice", periodicity="monthly", n_observations=len(obs), observations=obs
    )
    result = analyze(series)
    assert result.latest.period == "2026M08"
    assert result.latest_yoy is not None
    assert result.latest_yoy.pct_change == pytest.approx(expected, abs=1e-3)
    assert len(result.recent_yoy) == 12
