-- velo-coach data store — run once in the Supabase SQL editor.
-- Stores the raw garmy metric payloads per day as jsonb; the API curates
-- fields at read time (future-proof, minimal schema churn).

create table if not exists garmin_metrics (
  metric      text not null,          -- 'sleep','hrv','heart_rate','stress','steps',
                                       -- 'body_battery','respiration','calories',
                                       -- 'daily_summary','training_readiness'
  day         date not null,
  data        jsonb not null,         -- raw garmy .raw() payload for that metric+day
  updated_at  timestamptz not null default now(),
  primary key (metric, day)
);
create index if not exists idx_metrics_metric_day on garmin_metrics (metric, day desc);

-- Activities are keyed by activity id, not by day.
create table if not exists garmin_activities (
  activity_id bigint primary key,
  start_time  timestamptz,
  type        text,
  data        jsonb not null,
  updated_at  timestamptz not null default now()
);
create index if not exists idx_activities_start on garmin_activities (start_time desc);
