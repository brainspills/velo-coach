"""Garmin -> Supabase sync.

Runs headless (GitHub Actions) or locally. Fetches each per-day metric via
garmy and upserts the full parsed payload as jsonb; the API curates fields at
read time. Idempotent and safe to re-run.

Usage:
    python -m velo.sync                 # incremental: refresh the last 3 days
    python -m velo.sync --days 5        # incremental: last 5 days
    python -m velo.sync --backfill 90   # one-time: fetch 90 days back
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import os
from datetime import date, timedelta
from typing import Any

from .config import settings
from .db import close_pool, upsert_activity, upsert_metric
from .garmin import build_api_client
from .shape import DAILY_METRICS

log = logging.getLogger("velo.sync")


def _to_jsonable(obj: Any) -> Any:
    """dataclass -> JSON-safe dict (datetimes etc. become strings)."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        obj = dataclasses.asdict(obj)
    return json.loads(json.dumps(obj, default=str))


def _configure_garmy_env() -> None:
    os.environ.setdefault("GARMY_MAX_WORKERS", str(settings.garmy_max_workers))
    os.environ.setdefault("GARMY_RETRIES", str(settings.garmy_retries))


def _normalize_start(start_gmt: Any) -> Any:
    """Turn garmy's naive GMT timestamp string into a tz-aware value for PG."""
    if isinstance(start_gmt, str) and start_gmt and "+" not in start_gmt and "Z" not in start_gmt:
        return start_gmt + "+00:00"
    return start_gmt


def sync_daily_metrics(api: Any, start: date, end: date) -> None:
    day = start
    while day <= end:
        iso = day.isoformat()
        for metric in DAILY_METRICS:
            try:
                parsed = api.metrics[metric].get(iso)
            except Exception as e:  # network / parse / no-data
                log.warning("fetch failed: %s %s: %s", metric, iso, e)
                continue
            if parsed is None:
                continue
            try:
                upsert_metric(metric, iso, _to_jsonable(parsed))
            except Exception as e:
                log.error("upsert failed: %s %s: %s", metric, iso, e)
        log.info("synced daily metrics for %s", iso)
        day += timedelta(days=1)


def sync_activities(api: Any, limit: int) -> None:
    # garmy's ActivitiesAccessor paginates by count (limit/start), not by date.
    try:
        activities = api.metrics["activities"].list(limit=limit)
    except Exception as e:
        log.warning("activities fetch failed: %s", e)
        return
    count = 0
    for a in activities:
        try:
            data = _to_jsonable(a)
            at = data.get("activity_type") or {}
            upsert_activity(
                activity_id=data.get("activity_id"),
                start_time=_normalize_start(data.get("start_time_gmt")),
                activity_type=at.get("type_key") if isinstance(at, dict) else None,
                data=data,
            )
            count += 1
        except Exception as e:
            log.error("activity upsert failed (%s): %s", getattr(a, "activity_id", "?"), e)
    log.info("synced %d activities (limit %d)", count, limit)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    ap = argparse.ArgumentParser(description="Sync Garmin data into Supabase.")
    ap.add_argument("--days", type=int, default=3, help="incremental days back to refresh")
    ap.add_argument("--backfill", type=int, default=0, help="one-time: days back to fetch")
    ap.add_argument(
        "--activity-limit", type=int, default=0,
        help="max recent activities to sync (default: 20 incremental, 200 on backfill)",
    )
    args = ap.parse_args()

    if not settings.supabase_db_url:
        log.error("SUPABASE_DB_URL is not set")
        return 2

    _configure_garmy_env()
    span = args.backfill if args.backfill else args.days
    span = max(1, span)
    end = date.today()
    start = end - timedelta(days=span - 1)

    log.info("Building Garmin client ...")
    api = build_api_client()
    log.info("Syncing %s .. %s (%d days)", start, end, span)
    try:
        sync_daily_metrics(api, start, end)
        activity_limit = args.activity_limit or (200 if args.backfill else 20)
        sync_activities(api, limit=activity_limit)
    finally:
        close_pool()
    log.info("Sync complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
