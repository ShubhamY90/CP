"""Weather tool: real rainfall for a place and dates, with a fallback chain.

1. Open-Meteo (live HTTP API, free, no key): hourly precipitation -> true peak mm/hr.
2. IMD district daily rainfall (bundled CSV, Maharashtra Aug-Nov 2026): daily totals; peak intensity
   is estimated by assuming the day's rain fell within 6 hours (stated in the result).
3. ERA5-Land reanalysis (bundled, Vidarbha 12-14 Jul 2022): hourly area maximum.

Each result names its source, so the trace and the answer say where the number came from. A tool
that fails or has no data for the dates hands over to the next one (a reroute, logged by the graph).
"""
from __future__ import annotations

import csv
import functools
import json
import pathlib
from datetime import date, timedelta
from typing import Any, Optional

import httpx

from app.core.config import settings

DATA = pathlib.Path(__file__).resolve().parents[3] / "data"
IMD_CSV = DATA / "validation" / "imd_maharashtra_daily_2026.csv"
ERA5_JSON = DATA / "era5_rainfall.json"
ERA5_DAYS = ("2022-07-12", "2022-07-14")
IMD_STORM_HOURS = 6.0          # assumption used only when hourly data is unavailable


class NoData(Exception):
    """The source answered but has nothing for this place and these dates."""


def _days(d0: str, d1: str) -> list[str]:
    a, b = date.fromisoformat(d0), date.fromisoformat(d1)
    if b < a:
        a, b = b, a
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)][:31]


def open_meteo(lat: float, lng: float, d0: str, d1: str, *, timeout: Optional[float] = None) -> dict[str, Any]:
    """Hourly precipitation from Open-Meteo. Recent dates use the forecast API (past_days), older the archive."""
    days = _days(d0, d1)
    recent = date.fromisoformat(days[0]) >= date.today() - timedelta(days=80)
    url = ("https://api.open-meteo.com/v1/forecast" if recent else "https://archive-api.open-meteo.com/v1/archive")
    params = {"latitude": round(lat, 4), "longitude": round(lng, 4), "hourly": "precipitation",
              "timezone": "Asia/Kolkata", "start_date": days[0], "end_date": days[-1]}
    r = httpx.get(url, params=params, timeout=timeout or settings.weather_timeout_s)
    r.raise_for_status()
    h = r.json().get("hourly") or {}
    times, vals = h.get("time") or [], h.get("precipitation") or []
    pairs = [(t, float(v)) for t, v in zip(times, vals) if v is not None]
    if not pairs:
        raise NoData("Open-Meteo returned no hourly precipitation")
    daily: dict[str, float] = {}
    for t, v in pairs:
        daily[t[:10]] = round(daily.get(t[:10], 0.0) + v, 2)
    peak_t, peak = max(pairs, key=lambda p: p[1])
    return {"source": "open-meteo", "source_label": "Open-Meteo hourly precipitation (live API)",
            "peak_mm_hr": round(peak, 2), "peak_at": peak_t, "daily_mm": daily,
            "total_mm": round(sum(daily.values()), 2), "estimated_peak": False,
            "location": {"lat": lat, "lng": lng}, "dates": [days[0], days[-1]]}


@functools.lru_cache(maxsize=1)
def _imd_rows() -> dict[tuple[str, str], float]:
    rows: dict[tuple[str, str], float] = {}
    if IMD_CSV.exists():
        with IMD_CSV.open() as f:
            for row in csv.DictReader(f):
                try:
                    rows[(row["district"].strip().upper(), row["date"].strip())] = float(row["mm"])
                except (KeyError, ValueError):
                    continue
    return rows


def imd(district: str, d0: str, d1: str) -> dict[str, Any]:
    rows = _imd_rows()
    days = _days(d0, d1)
    daily = {d: rows[(district.upper(), d)] for d in days if (district.upper(), d) in rows}
    if not daily:
        raise NoData(f"No IMD record for {district.title()} on {days[0]}..{days[-1]}")
    wettest = max(daily, key=daily.get)
    return {"source": "imd", "source_label": f"IMD district daily rainfall, {district.title()} (gauge record)",
            "peak_mm_hr": round(daily[wettest] / IMD_STORM_HOURS, 2), "peak_at": wettest, "daily_mm": daily,
            "total_mm": round(sum(daily.values()), 2), "estimated_peak": True,
            "assumption": f"Peak intensity estimated as the wettest day's total spread over {IMD_STORM_HOURS:g} hours.",
            "district": district.upper(), "dates": [days[0], days[-1]]}


def era5(d0: str, d1: str) -> dict[str, Any]:
    days = _days(d0, d1)
    if not (set(days) & set(_days(*ERA5_DAYS))) or not ERA5_JSON.exists():
        raise NoData("ERA5 extract covers only 12-14 Jul 2022 (Vidarbha)")
    data = json.loads(ERA5_JSON.read_text())
    ticks = data.get("ticks", {})
    peak = max((float(t.get("max_mm_hr") or 0) for t in ticks.values()), default=0.0)
    return {"source": "era5", "source_label": data.get("source", "ERA5-Land reanalysis"),
            "peak_mm_hr": round(peak, 2), "peak_at": None, "daily_mm": {}, "total_mm": None,
            "estimated_peak": False, "dates": [days[0], days[-1]], "event": data.get("event")}


def chain(district: Optional[str], d0: str, d1: str, lat: float, lng: float) -> list[tuple[str, Any]]:
    """The sources to try, in order, as (name, zero-argument callable)."""
    steps: list[tuple[str, Any]] = [("open_meteo", lambda: open_meteo(lat, lng, d0, d1))]
    steps.append(("imd_district_rainfall", lambda: imd(district or "NAGPUR", d0, d1)))
    steps.append(("era5_reanalysis", lambda: era5(d0, d1)))
    return steps
