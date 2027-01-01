"""runs and events"""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
create table runs (
  id                 uuid primary key default gen_random_uuid(),
  source_id          text not null,
  city_run_id        text not null,
  incarnation        int  not null default 1,
  status             text not null default 'JOINING'
                     check (status in ('JOINING','RUNNING','ENDED')),
  starts_at          timestamptz,
  ends_at            timestamptz,
  seconds_per_minute int,
  created_at         timestamptz not null default now(),
  unique (source_id, city_run_id, incarnation)
);

-- Connection in the simulator. Has nothing to do with banks.portal_status.
create table run_banks (
  run_id       uuid not null references runs on delete cascade,
  bank_id      text not null references banks,
  token        text,                          -- deleted once connected
  connected_at timestamptz,
  primary key (run_id, bank_id)
);

create table inbox_events (
  id           bigint generated always as identity primary key,
  run_id       uuid not null references runs on delete cascade,
  n            int  not null,
  kind         text not null,
  city_at      timestamptz not null,
  payload      jsonb not null,                -- without the token of BANK_JOINED
  payload_hash bytea not null,
  status       text not null default 'NEW'
               check (status in ('NEW','WORKING','DONE','FAILED')),
  attempts     int  not null default 0,
  locked_until timestamptz,
  last_error   text,
  received_at  timestamptz not null default now(),
  processed_at timestamptz,
  unique (run_id, n)
);
create index inbox_events_open on inbox_events (run_id, n) where status in ('NEW','WORKING');

-- Written by the worker every few seconds, read by /api/health.
create table heartbeats (
  name    text primary key,
  beat_at timestamptz not null
);
""")
