"""FastAPI service that exposes synced Garmin data to a ChatGPT Custom GPT.

Design notes for GPT Actions compatibility:
* ``servers`` is set to the absolute public URL (PUBLIC_URL).
* every route has an explicit, unique ``operation_id`` and a short description.
* query params are simple scalars (no $ref / oneOf/anyOf in parameters).
* responses are curated to stay far under the 100k-char action limit.
* protected routes require ``Authorization: Bearer <VELO_API_KEY>``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Path, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import __version__
from .config import settings
from .db import (
    close_pool,
    fetch_activities,
    fetch_metric_day,
    fetch_metric_range,
    latest_sync,
)
from .shape import (
    DAILY_METRICS,
    activity_summary,
    compact_metric,
    day_headline,
)

MAX_RANGE_DAYS = 31


# --------------------------------------------------------------------------- #
# Response models
#
# ChatGPT Actions rejects any response whose JSON Schema is a bare
# ``{"type": "object"}`` with no ``properties``. Declaring an explicit
# ``response_model`` on every route gives each 200 response a schema with
# named properties. The metric payloads themselves are heterogeneous, so the
# nested containers stay loosely typed (dict / list) while the envelope is
# fully described.
# --------------------------------------------------------------------------- #
class HealthResponse(BaseModel):
    status: str = Field(description="Always 'ok' when the service is up.")
    last_sync: Optional[str] = Field(
        None, description="ISO timestamp of the most recent sync, or null."
    )


class OverviewResponse(BaseModel):
    date: str = Field(description="Calendar date (YYYY-MM-DD) of the snapshot.")
    metrics: dict[str, Any] = Field(
        description="Headline numbers keyed by metric name; value is null when "
        "no data exists for that metric on this day."
    )


class MetricDayResponse(BaseModel):
    metric: str = Field(description="Metric name.")
    date: str = Field(description="Calendar date (YYYY-MM-DD).")
    data: Optional[dict[str, Any]] = Field(
        None, description="Metric payload for the day, or null when absent."
    )


class MetricRangeResponse(BaseModel):
    metric: str = Field(description="Metric name.")
    start: str = Field(description="Inclusive start date (YYYY-MM-DD).")
    end: str = Field(description="Inclusive end date (YYYY-MM-DD).")
    series: list[dict[str, Any]] = Field(
        description="One object per day, each with a 'date' plus headline fields."
    )


class MetricTrendsResponse(BaseModel):
    metric: str = Field(description="Metric name.")
    days: int = Field(description="Number of days summarized.")
    fields: dict[str, Any] = Field(
        description="Per-field statistics (min/avg/max/latest/n)."
    )


class ActivitiesResponse(BaseModel):
    days: int = Field(description="Look-back window in days.")
    count: int = Field(description="Number of activities returned.")
    activities: list[dict[str, Any]] = Field(
        description="Recent activities with duration, heart rate and training load."
    )


@asynccontextmanager
async def lifespan(app: "FastAPI"):
    yield
    close_pool()


app = FastAPI(
    title="velo-coach",
    version=__version__,
    description="Personal Garmin health & fitness data (sleep, HRV, heart rate, "
    "stress, steps, body battery, respiration, calories, daily summary, "
    "training readiness, activities).",
    servers=[{"url": settings.public_url}],
    lifespan=lifespan,
)

_bearer = HTTPBearer(auto_error=False)


def require_key(
    cred: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> None:
    if not settings.velo_api_key:
        raise HTTPException(status_code=500, detail="Server API key not configured")
    if (
        cred is None
        or cred.scheme.lower() != "bearer"
        or cred.credentials != settings.velo_api_key
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# Allowed metric values are described inline (not as an OpenAPI enum/$ref) so
# ChatGPT Actions parse the parameter reliably; we validate server-side.
_METRIC_DESC = "One of: " + ", ".join(DAILY_METRICS)


def _validate_metric(metric: str) -> str:
    if metric not in DAILY_METRICS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown metric '{metric}'; valid: {', '.join(DAILY_METRICS)}",
        )
    return metric


def _resolve_date(value: Optional[str]) -> str:
    if not value:
        return date.today().isoformat()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD")


# --------------------------------------------------------------------------- #
# Health (no auth)
# --------------------------------------------------------------------------- #
@app.get(
    "/health",
    operation_id="health",
    summary="Liveness + data freshness",
    response_model=HealthResponse,
)
def health() -> dict:
    """Unauthenticated health check. Reports the most recent sync time if the
    database is reachable."""
    last = None
    try:
        row = latest_sync()
        last = row.get("last_sync") if row else None
    except Exception:
        pass
    return {"status": "ok", "last_sync": last.isoformat() if last else None}


# --------------------------------------------------------------------------- #
# Overview — one call answers "how am I today?"
# --------------------------------------------------------------------------- #
@app.get(
    "/overview",
    operation_id="get_daily_overview",
    summary="Whole-day snapshot across all metrics",
    dependencies=[Depends(require_key)],
    response_model=OverviewResponse,
)
def get_overview(
    date: Optional[str] = Query(
        None, description="Calendar date YYYY-MM-DD. Defaults to today (UTC)."
    ),
) -> dict:
    """Headline numbers for one day across sleep, HRV, resting heart rate,
    stress, steps, body battery, respiration, calories, daily summary and
    training readiness. Best single call for a daily status question."""
    iso = _resolve_date(date)
    out: dict[str, Any] = {"date": iso, "metrics": {}}
    for metric in DAILY_METRICS:
        row = fetch_metric_day(metric, iso)
        out["metrics"][metric] = day_headline(metric, row["data"]) if row else None
    return out


# --------------------------------------------------------------------------- #
# Single metric, single day
# --------------------------------------------------------------------------- #
@app.get(
    "/metrics/{metric}",
    operation_id="get_metric_day",
    summary="One metric for one day",
    dependencies=[Depends(require_key)],
    response_model=MetricDayResponse,
)
def get_metric(
    metric: str = Path(description=_METRIC_DESC),
    date: Optional[str] = Query(
        None, description="Calendar date YYYY-MM-DD. Defaults to today (UTC)."
    ),
    full: bool = Query(
        False,
        description="If true, return all summary fields (dense per-minute arrays "
        "are always omitted). If false, return headline numbers only.",
    ),
) -> dict:
    """Fetch one metric (sleep, hrv, heart_rate, stress, steps, body_battery,
    respiration, calories, daily_summary, training_readiness) for one day."""
    _validate_metric(metric)
    iso = _resolve_date(date)
    row = fetch_metric_day(metric, iso)
    if not row:
        return {"metric": metric, "date": iso, "data": None}
    data = compact_metric(row["data"]) if full else day_headline(metric, row["data"])
    return {"metric": metric, "date": iso, "data": data}


# --------------------------------------------------------------------------- #
# Single metric, date range (headline numbers per day)
# --------------------------------------------------------------------------- #
@app.get(
    "/metrics/{metric}/range",
    operation_id="get_metric_range",
    summary="One metric over a date range",
    dependencies=[Depends(require_key)],
    response_model=MetricRangeResponse,
)
def get_metric_range(
    metric: str = Path(description=_METRIC_DESC),
    start: Optional[str] = Query(None, description="Start date YYYY-MM-DD (inclusive)."),
    end: Optional[str] = Query(None, description="End date YYYY-MM-DD (inclusive)."),
    days: int = Query(
        7, ge=1, le=MAX_RANGE_DAYS,
        description=f"If start/end omitted, return the last N days (max {MAX_RANGE_DAYS}).",
    ),
) -> dict:
    """Daily headline numbers for one metric across a date range (max 31 days)."""
    _validate_metric(metric)
    end_iso = _resolve_date(end)
    if start:
        start_iso = _resolve_date(start)
    else:
        start_d = datetime.strptime(end_iso, "%Y-%m-%d").date() - timedelta(days=days - 1)
        start_iso = start_d.isoformat()

    span = (
        datetime.strptime(end_iso, "%Y-%m-%d").date()
        - datetime.strptime(start_iso, "%Y-%m-%d").date()
    ).days
    if span < 0:
        raise HTTPException(status_code=422, detail="end must be on/after start")
    if span + 1 > MAX_RANGE_DAYS:
        raise HTTPException(
            status_code=422, detail=f"range too large (max {MAX_RANGE_DAYS} days)"
        )

    rows = fetch_metric_range(metric, start_iso, end_iso)
    series = [
        {"date": r["day"].isoformat(), **(day_headline(metric, r["data"]) or {})}
        for r in rows
    ]
    return {"metric": metric, "start": start_iso, "end": end_iso, "series": series}


# --------------------------------------------------------------------------- #
# Trends — min/avg/max/latest over the numeric headline fields
# --------------------------------------------------------------------------- #
@app.get(
    "/trends",
    operation_id="get_metric_trends",
    summary="Statistics for a metric over N days",
    dependencies=[Depends(require_key)],
    response_model=MetricTrendsResponse,
)
def get_trends(
    metric: str = Query(description=_METRIC_DESC),
    days: int = Query(
        14, ge=2, le=90,
        description="Number of days back to summarize (2-90).",
    ),
) -> dict:
    """min / average / max / latest for each numeric headline field of a metric
    over the last N days. Small payload for trend questions."""
    _validate_metric(metric)
    end_d = date.today()
    start_d = end_d - timedelta(days=days - 1)
    rows = fetch_metric_range(metric, start_d.isoformat(), end_d.isoformat())

    buckets: dict[str, list[float]] = {}
    latest: dict[str, Any] = {}
    for r in rows:
        h = day_headline(metric, r["data"]) or {}
        for k, v in h.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                buckets.setdefault(k, []).append(float(v))
                latest[k] = v

    stats = {
        k: {
            "min": min(vals),
            "avg": round(sum(vals) / len(vals), 2),
            "max": max(vals),
            "latest": latest.get(k),
            "n": len(vals),
        }
        for k, vals in buckets.items()
    }
    return {"metric": metric, "days": days, "fields": stats}


# --------------------------------------------------------------------------- #
# Activities (workouts / rides)
# --------------------------------------------------------------------------- #
@app.get(
    "/activities",
    operation_id="get_activities",
    summary="Recent activities / workouts",
    dependencies=[Depends(require_key)],
    response_model=ActivitiesResponse,
)
def get_activities(
    days: int = Query(30, ge=1, le=365, description="Look back this many days."),
    limit: int = Query(50, ge=1, le=100, description="Max activities to return."),
) -> dict:
    """Recent activities (rides, runs, etc.) with duration, heart rate, training
    effect and training load. Distance/calories are not available from garmy's
    activity summary."""
    rows = fetch_activities(days=days, limit=limit)
    items = [activity_summary(r["data"]) for r in rows]
    return {"days": days, "count": len(items), "activities": items}
