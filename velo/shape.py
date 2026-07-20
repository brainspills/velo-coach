"""Curate garmy's parsed metric dicts into compact, ChatGPT-friendly records.

Two levels of curation:

* ``compact_metric`` — drop dense per-minute arrays / bulky descriptors but keep
  every summary field (used for ``?full=true`` single-day responses).
* ``day_headline`` — a handful of headline numbers per metric (used for ranges,
  trends, and the /overview snapshot). Keeps responses far under ChatGPT's
  100k-char limit.

All extractors are defensive: missing fields yield ``None`` rather than raising,
because Garmin omits metrics on days a feature wasn't recorded.
"""

from __future__ import annotations

from typing import Any, Optional

# The 10 per-day metrics (activities are handled separately).
DAILY_METRICS = [
    "sleep",
    "hrv",
    "heart_rate",
    "stress",
    "steps",
    "body_battery",
    "respiration",
    "calories",
    "daily_summary",
    "training_readiness",
]

# Dense time-series / descriptor keys we never send to ChatGPT.
_DROP_KEYS = {
    "heart_rate_values_array",
    "heart_rate_value_descriptors",
    "stress_values_array",
    "stress_value_descriptors_dto_list",
    "body_battery_values_array",
    "body_battery_value_descriptors_dto_list",
    "respiration_values_array",
    "respiration_averages_values_array",
    "respiration_value_descriptors_dto_list",
    "respiration_averages_value_descriptor_dto_list",
    "sleep_movement",
    "wellness_epoch_spo2_data_dto_list",
    "wellness_epoch_respiration_data_dto_list",
    "hrv_readings",
}


def compact_metric(data: Any) -> Any:
    """Recursively drop dense arrays / null values, keeping summary fields."""
    if isinstance(data, dict):
        return {
            k: compact_metric(v)
            for k, v in data.items()
            if k not in _DROP_KEYS and v is not None
        }
    if isinstance(data, list):
        return [compact_metric(v) for v in data]
    return data


def _hours(seconds: Optional[int]) -> Optional[float]:
    if not seconds:
        return None
    return round(seconds / 3600, 2)


def _headline_sleep(d: dict) -> dict:
    s = d.get("sleep_summary") or {}
    scores = s.get("sleep_scores") or {}
    overall = (scores.get("overall") or {}).get("value") if isinstance(scores, dict) else None
    return {
        "sleep_score": overall,
        "total_sleep_hours": _hours(s.get("sleep_time_seconds")),
        "deep_hours": _hours(s.get("deep_sleep_seconds")),
        "light_hours": _hours(s.get("light_sleep_seconds")),
        "rem_hours": _hours(s.get("rem_sleep_seconds")),
        "awake_hours": _hours(s.get("awake_sleep_seconds")),
        "avg_sleep_stress": s.get("avg_sleep_stress"),
        "avg_respiration": s.get("average_respiration_value"),
        "avg_spo2": s.get("average_sp_o2_value"),
        "feedback": s.get("sleep_score_feedback"),
    }


def _headline_hrv(d: dict) -> dict:
    s = d.get("hrv_summary") or {}
    return {
        "last_night_avg_ms": s.get("last_night_avg"),
        "weekly_avg_ms": s.get("weekly_avg"),
        "status": s.get("status"),
        "feedback": s.get("feedback_phrase"),
    }


def _headline_heart_rate(d: dict) -> dict:
    s = d.get("heart_rate_summary") or {}
    return {
        "resting_hr": s.get("resting_heart_rate"),
        "min_hr": s.get("min_heart_rate"),
        "max_hr": s.get("max_heart_rate"),
        "avg_resting_hr_7d": s.get("last_seven_days_avg_resting_heart_rate"),
    }


def _headline_stress(d: dict) -> dict:
    return {
        "avg_stress": d.get("avg_stress_level"),
        "max_stress": d.get("max_stress_level"),
    }


def _headline_steps(d: dict) -> dict:
    daily = d.get("daily_steps") or []
    last = daily[-1] if daily else {}
    agg = d.get("aggregations") or {}
    return {
        "total_steps": last.get("total_steps"),
        "step_goal": last.get("step_goal"),
        "distance_m": last.get("total_distance"),
        "daily_average_steps": agg.get("daily_average"),
    }


def _headline_body_battery(d: dict) -> dict:
    arr = d.get("body_battery_values_array") or []
    levels = []
    for e in arr:
        # Garmin entries look like [timestampMs, "MEASURED", level, ...]
        if isinstance(e, (list, tuple)) and len(e) >= 3 and isinstance(e[2], (int, float)):
            levels.append(e[2])
    return {
        "highest": max(levels) if levels else None,
        "lowest": min(levels) if levels else None,
        "latest": levels[-1] if levels else None,
    }


def _headline_respiration(d: dict) -> dict:
    s = d.get("respiration_summary") or {}
    return {
        "lowest": s.get("lowest_respiration_value"),
        "highest": s.get("highest_respiration_value"),
        "avg_waking": s.get("avg_waking_respiration_value"),
        "avg_sleep": s.get("avg_sleep_respiration_value"),
    }


def _headline_calories(d: dict) -> dict:
    return {
        "total_kcal": d.get("total_kilocalories"),
        "active_kcal": d.get("active_kilocalories"),
        "bmr_kcal": d.get("bmr_kilocalories"),
    }


_DAILY_SUMMARY_KEYS = [
    "total_steps", "daily_step_goal", "total_distance_meters",
    "resting_heart_rate", "min_heart_rate", "max_heart_rate",
    "last_seven_days_avg_resting_heart_rate",
    "average_stress_level", "max_stress_level",
    "total_kilocalories", "active_kilocalories", "bmr_kilocalories",
    "moderate_intensity_minutes", "vigorous_intensity_minutes", "intensity_minutes_goal",
    "floors_ascended", "highly_active_seconds", "active_seconds",
    "sedentary_seconds", "sleeping_seconds",
]


def _headline_daily_summary(d: dict) -> dict:
    return {k: d.get(k) for k in _DAILY_SUMMARY_KEYS}


_TRAINING_READINESS_KEYS = [
    "score", "level", "feedback_short", "feedback_long",
    "sleep_score", "hrv_factor_percent", "hrv_weekly_average",
    "recovery_time", "acute_load", "acwr_factor_percent",
    "stress_history_factor_percent",
]


def _headline_training_readiness(d: dict) -> dict:
    return {k: d.get(k) for k in _TRAINING_READINESS_KEYS}


_HEADLINERS = {
    "sleep": _headline_sleep,
    "hrv": _headline_hrv,
    "heart_rate": _headline_heart_rate,
    "stress": _headline_stress,
    "steps": _headline_steps,
    "body_battery": _headline_body_battery,
    "respiration": _headline_respiration,
    "calories": _headline_calories,
    "daily_summary": _headline_daily_summary,
    "training_readiness": _headline_training_readiness,
}


def day_headline(metric: str, data: Optional[dict]) -> Optional[dict]:
    """Return the compact headline numbers for a metric+day, or None."""
    if data is None:
        return None
    fn = _HEADLINERS.get(metric)
    if fn is None:
        return compact_metric(data)
    try:
        return fn(data)
    except Exception:  # never let shaping crash a response
        return compact_metric(data)


def activity_summary(data: dict) -> dict:
    """Compact view of one activity (garmy ActivitySummary dict).

    Note: garmy's ActivitySummary does not parse distance/calories; those would
    need the raw activity payload. Training-effect / load / HR are included.
    """
    at = data.get("activity_type") or {}
    dur = data.get("duration") or 0
    return {
        "activity_id": data.get("activity_id"),
        "name": data.get("activity_name"),
        "type": at.get("type_key") if isinstance(at, dict) else None,
        "start_local": data.get("start_time_local"),
        "duration_min": round(dur / 60, 1) if dur else None,
        "avg_hr": data.get("average_hr"),
        "max_hr": data.get("max_hr"),
        "aerobic_te": data.get("aerobic_training_effect"),
        "anaerobic_te": data.get("anaerobic_training_effect"),
        "training_effect_label": data.get("training_effect_label"),
        "training_load": data.get("activity_training_load"),
        "avg_stress": data.get("avg_stress"),
        "lap_count": data.get("lap_count"),
    }
