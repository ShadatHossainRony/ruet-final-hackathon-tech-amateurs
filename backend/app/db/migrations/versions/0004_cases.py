"""cases"""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("""
create table cases (
  id                uuid primary key default gen_random_uuid(),
  run_id            uuid not null references runs on delete cascade,
  city_case_id      text,                     -- null until the city has opened it
  kind              text not null check (kind in ('THEFT','FREEZE_COMPLAINT','OTHER')),
  status            text not null default 'OPEN' check (status in ('OPEN','WAITING','CLOSED')),
  outcome           text check (outcome in ('RECOVERED','PARTIAL','LOST','REJECTED',
                                            'DUPLICATE','RELEASED','RELEASE_REFUSED')),
  summary           text,                     -- shared text, see case_steps
  confidence        text check (confidence in ('HIGH','MEDIUM','LOW')),
  stolen_amount     bigint check (stolen_amount >= 0),
  message_to_caller text,
  report_to_bank    text,
  opened_at         timestamptz not null,     -- city time
  closed_at         timestamptz,              -- city time
  unique (run_id, city_case_id),
  check ((status = 'CLOSED') = (outcome is not null))
);
create index cases_by_run on cases (run_id, status);

create table case_banks (
  case_id uuid not null references cases on delete cascade,
  bank_id text not null references banks,
  role    text not null check (role in ('VICTIM','HOLDER')),
  primary key (case_id, bank_id, role)
);
create index case_banks_by_bank on case_banks (bank_id, case_id);

create table messages (
  id                uuid primary key default gen_random_uuid(),
  run_id            uuid not null references runs on delete cascade,
  message_id        text not null,
  case_id           uuid references cases,    -- null: answered without a case
  bank_id           text not null references banks,
  customer_id       text not null,
  customer_name     text not null,
  customer_accounts text[] not null,
  body              text not null,
  transfer_ref      text,
  city_at           timestamptz not null,
  intent            text,                     -- THEFT, FREEZE_COMPLAINT, QUESTION, SPAM, OTHER
  language          text,                     -- bn, banglish, en, mixed
  reply             text,
  reply_sources     text[] not null default '{}',  -- ids of notices and documents
  replied_at        timestamptz,
  unique (run_id, message_id)
);
create index messages_by_case on messages (case_id);

create table evidence (
  id          uuid primary key default gen_random_uuid(),
  run_id      uuid not null references runs on delete cascade,
  case_id     uuid not null references cases on delete cascade,
  evidence_id text not null,                  -- TX-, ST-, AP-, F- or an account id
  kind        text not null check (kind in ('TRANSFER','STATEMENT','APPROVAL','FILE','ACCOUNT')),
  bank_id     text references banks,          -- the bank whose data this is
  info        text,                           -- what we asked, such as POLICE_REPORT
  body        text,
  city_at     timestamptz not null,
  unique (case_id, evidence_id)
);

create table files (
  id                uuid primary key default gen_random_uuid(),
  run_id            uuid not null references runs on delete cascade,
  file_id           text not null,
  name              text not null,
  message_id        text,
  pdf               bytea,
  body              text,
  extraction_method text check (extraction_method in ('TEXT_LAYER','OCR','VISION')),
  unique (run_id, file_id)
);

create table actions (
  id              uuid primary key default gen_random_uuid(),
  case_id         uuid not null references cases on delete cascade,
  city_action_id  text,
  type            text not null check (type in ('WATCH_ACCOUNT','ASK_CALLER','REQUEST_FREEZE',
                    'CONFIRM_FREEZE','RELEASE_FREEZE','ESCALATE','SEND_CODE','LIST_REQUESTS')),
  bank_id         text references banks,
  idempotency_key text not null unique,
  request         jsonb not null,
  status          text not null default 'PLANNED'
                  check (status in ('PLANNED','UNKNOWN','STARTED','DONE','FAILED')),
  ready_at        timestamptz,                -- city time
  result          jsonb,                      -- without the code and phone of SEND_CODE
  reason          text,                       -- the bank's reason, or our error
  attempts        int not null default 0,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (case_id, city_action_id)
);
create index actions_open on actions (status) where status in ('PLANNED','UNKNOWN','STARTED');

create table freezes (
  id         uuid primary key default gen_random_uuid(),
  run_id     uuid not null references runs on delete cascade,
  freeze_id  text not null,
  case_id    uuid references cases,           -- null: made in an earlier shift
  account_id text not null,
  bank_id    text not null references banks,
  amount     bigint not null check (amount > 0),
  kind       text not null check (kind in ('TEMPORARY','PERMANENT')),
  status     text not null check (status in ('STARTING','ACTIVE','UNDER_REVIEW','LAPSED','RELEASED')),
  basis      text,
  expires_at timestamptz,                     -- city time, from the bank's document. The API doesn't send it
  updated_at timestamptz not null default now(),
  unique (run_id, freeze_id)
);
create index freezes_by_bank on freezes (bank_id, status);
""")
