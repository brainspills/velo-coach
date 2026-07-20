"""Postgres (Supabase) access — a lazily-opened connection pool plus small
upsert/read helpers.

The pool is created on first use, so importing this module (or the FastAPI app)
without ``SUPABASE_DB_URL`` set is fine — only actual queries require a DB.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator, Optional

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import settings

_pool: Optional[ConnectionPool] = None


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        if not settings.supabase_db_url:
            raise RuntimeError("SUPABASE_DB_URL is not set")
        _pool = ConnectionPool(
            conninfo=settings.supabase_db_url,
            min_size=1,
            max_size=5,
            kwargs={
                "row_factory": dict_row,
                "autocommit": True,
                # Supabase's 6543 pooler runs PgBouncer in transaction mode, which
                # is incompatible with psycopg3's server-side prepared statements
                # ("prepared statement already exists"). Disable them.
                "prepare_threshold": None,
            },
            open=True,
        )
    return _pool


def close_pool() -> None:
    """Close the pool and its background threads (call on process shutdown)."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[Any]:
    with get_pool().connection() as conn:
        yield conn


# --- writes (sync job) -----------------------------------------------------

def upsert_metric(metric: str, day: str, data: Any) -> None:
    """Upsert one metric's raw payload for a single day."""
    with get_conn() as conn:
        conn.execute(
            """
            insert into garmin_metrics (metric, day, data, updated_at)
            values (%s, %s, %s, now())
            on conflict (metric, day)
            do update set data = excluded.data, updated_at = now()
            """,
            (metric, day, Jsonb(data)),
        )


def upsert_activity(
    activity_id: int, start_time: Optional[str], activity_type: Optional[str], data: Any
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            insert into garmin_activities (activity_id, start_time, type, data, updated_at)
            values (%s, %s, %s, %s, now())
            on conflict (activity_id)
            do update set start_time = excluded.start_time,
                          type = excluded.type,
                          data = excluded.data,
                          updated_at = now()
            """,
            (activity_id, start_time, activity_type, Jsonb(data)),
        )


# --- reads (API) -----------------------------------------------------------

def fetch_metric_day(metric: str, day: str) -> Optional[dict]:
    with get_conn() as conn:
        return conn.execute(
            "select day, data, updated_at from garmin_metrics where metric = %s and day = %s",
            (metric, day),
        ).fetchone()


def fetch_metric_range(metric: str, start: str, end: str) -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            """
            select day, data from garmin_metrics
            where metric = %s and day between %s and %s
            order by day
            """,
            (metric, start, end),
        ).fetchall()


def fetch_activities(days: int, limit: int = 50) -> list[dict]:
    with get_conn() as conn:
        return conn.execute(
            """
            select activity_id, start_time, type, data
            from garmin_activities
            where start_time >= (now() - make_interval(days => %s))
            order by start_time desc
            limit %s
            """,
            (days, limit),
        ).fetchall()


def latest_sync() -> Optional[dict]:
    """Most recent updated_at across metrics — a freshness signal for /health."""
    with get_conn() as conn:
        return conn.execute(
            "select max(updated_at) as last_sync from garmin_metrics"
        ).fetchone()
