# Database schema

PostgreSQL, one database. Money is `bigint` in whole Taka, as in the Byte City API. Times are `timestamptz`. Columns named `city_at` hold the city's clock, all others hold real time.

## How the tables relate

```mermaid
erDiagram
    runs ||--o{ run_banks : connects
    runs ||--o{ inbox_events : receives
    runs ||--o{ messages : has
    runs ||--o{ cases : has
    banks ||--o{ users : employs
    banks ||--o{ notices : writes
    cases ||--o{ messages : groups
    cases ||--o{ case_banks : "visible to"
    cases ||--o{ case_steps : records
    cases ||--o{ actions : takes
    cases ||--o{ evidence : collects
    cases ||--o{ freezes : makes
    cases ||--o{ case_transfers : traces
    cases ||--o{ case_links : "linked by"
    case_steps ||--o{ corrections : "corrected by"
    corrections ||--o{ correction_uses : "used in"
    messages ||--o{ llm_calls : costs
    cases ||--o{ llm_calls : costs
```

## Four rules

1. **`R-1` is not an identity.** A new Test Runner container and the Evaluator both start at `R-1`. Every table uses our own `runs.id`. City ids such as `K-1` and `MSG-909` are unique only together with it.
2. **The inbox is the only way in.** An event is saved before we answer `200`. `unique (run_id, n)` makes a second delivery harmless.
3. **An action is saved before it is sent.** After a restart we know what we may have asked for, even if no answer came.
4. **A bank sees a case only through `case_banks`.** No row means 404.

### How we recognise a new run

`source_id` is a short hash of `CITY_URL` and `CITY_KEY`, so the Test Runner and the Evaluator never mix. Within one source:

| Event that arrives | Meaning |
| --- | --- |
| Known `run_id` and `n`, same payload hash | Duplicate. Answer `200`, do nothing |
| Known `run_id` and `n`, different payload hash | A new container. Create the run with `incarnation + 1` |
| New `n` | Normal event for the newest incarnation |

Still to verify against the Test Runner: a restarted container sends different tokens, so the hash differs.

## Tables

```sql
-- 001: portal
create table banks (
  id               text primary key,          -- BCB, DOEL, NEON, OHB, SKY
  name             text not null,
  account_prefix   text not null unique,      -- BC-, DW-, NB-, OH-, SK-
  portal_status    text not null default 'NONE'
                   check (portal_status in ('NONE','PENDING','APPROVED','SUSPENDED')),
  portal_status_at timestamptz
);

create table users (
  id            uuid primary key default gen_random_uuid(),
  email         text not null,
  name          text not null,
  password_hash text not null,
  role          text not null check (role in ('ADMIN','OFFICER')),
  bank_id       text references banks,
  status        text not null default 'PENDING'
                check (status in ('PENDING','APPROVED','REJECTED')),
  created_at    timestamptz not null default now(),
  check ((role = 'ADMIN') = (bank_id is null))
);
create unique index users_email_key on users (lower(email));

create table sessions (
  token_hash bytea primary key,               -- the cookie holds the token, we hold its hash
  user_id    uuid not null references users on delete cascade,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);

-- A replaced notice stays as a row, so an old answer can still show what it used.
create table notices (
  id         uuid primary key default gen_random_uuid(),
  bank_id    text not null references banks,
  title      text not null,
  body       text not null,
  replaces   uuid references notices,
  created_by uuid not null references users,
  created_at timestamptz not null default now(),
  removed_at timestamptz                      -- null means in use
);
create index notices_in_use on notices (bank_id) where removed_at is null;

-- 002: runs and events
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

-- 003: bank documents
create table documents (
  id                uuid primary key default gen_random_uuid(),
  run_id            uuid references runs on delete cascade,  -- null: the library
  document_id       text not null,            -- the id we send as basis
  issuer            text not null,
  title             text not null,
  issued            date not null,
  effective         date not null,
  replaces          text,
  body              text not null,            -- original text, or text read from the PDF
  pdf               bytea,
  extraction_method text not null check (extraction_method in ('ORIGINAL','TEXT_LAYER','OCR','VISION')),
  content_hash      bytea not null,
  created_at        timestamptz not null default now()
);
create unique index documents_library on documents (document_id) where run_id is null;
create unique index documents_of_run  on documents (run_id, document_id) where run_id is not null;

create table document_withdrawals (
  run_id       uuid not null references runs on delete cascade,
  document_id  text not null,
  replaced_by  text,
  withdrawn_at timestamptz not null,
  primary key (run_id, document_id)
);

-- 007: what each bank asks for before it freezes money. One rule can come from several documents.
create table freeze_rules (
  documents_hash bytea primary key,           -- of all texts that were read, so a new text is read
  bank_id        text not null references banks,
  document_ids   text[] not null,
  rules          jsonb not null,
  created_at     timestamptz not null default now()
);

-- 004: cases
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

-- 005: records for officers
-- title, reason and uncertainty are shared with every bank in the case.
-- detail is only for bank_id and the admin. Names, phones and quotes go there.
create table case_steps (
  id            bigint generated always as identity primary key,
  case_id       uuid not null references cases on delete cascade,
  kind          text not null check (kind in ('MESSAGE','LOOKUP','QUESTION','ANSWER','DECISION',
                  'ACTION','RESULT','RULE_CHANGE','REPLY','CLOSE','ERROR')),
  status        text not null default 'DONE' check (status in ('WAITING','DONE','FAILED')),
  title         text not null,
  reason        text,
  uncertainty   text,
  bank_id       text references banks,
  detail        jsonb not null default '{}',
  features      jsonb,                        -- only for DECISION, used to find similar cases
  document_ids  text[] not null default '{}',
  evidence_ids  text[] not null default '{}',
  action_id     uuid references actions,
  city_at       timestamptz not null,
  created_at    timestamptz not null default now(),
  finished_at   timestamptz
);
create index case_steps_in_order on case_steps (case_id, id);

create table case_transfers (
  case_id      uuid not null references cases on delete cascade,
  ref          text not null,
  from_account text not null,                 -- an account id, CASH, or UNKNOWN
  from_bank    text not null,
  to_account   text not null,
  to_bank      text not null,
  amount       bigint not null check (amount > 0),
  stolen       bigint not null check (stolen >= 0),  -- the part we believe is stolen
  city_at      timestamptz not null,
  primary key (case_id, ref),
  check (stolen <= amount)
);

create table case_links (
  case_a     uuid not null references cases on delete cascade,
  case_b     uuid not null references cases on delete cascade,
  account_id text not null,
  reason     text not null,
  created_at timestamptz not null default now(),
  primary key (case_a, case_b, account_id),
  check (case_a < case_b)
);

create table llm_calls (
  id            bigint generated always as identity primary key,
  run_id        uuid references runs on delete cascade,
  case_id       uuid references cases on delete cascade,
  message_id    uuid references messages on delete cascade,
  purpose       text not null,
  model         text not null,
  input_tokens  int,
  output_tokens int,
  cost_usd      numeric(12,6) not null default 0,  -- tokens times the listed price
  latency_ms    int not null,
  status        text not null check (status in ('OK','INVALID','TIMEOUT','ERROR')),
  created_at    timestamptz not null default now()
);
create index llm_calls_by_case on llm_calls (case_id);
create index llm_calls_by_message on llm_calls (message_id);

-- Calls made before a case existed are counted through their message.
create view case_costs as
select c.id as case_id,
       count(l.id) as calls,
       coalesce(sum(l.cost_usd), 0) as cost_usd
from cases c
left join (select l.id, l.cost_usd, coalesce(l.case_id, m.case_id) as case_id
           from llm_calls l left join messages m on m.id = l.message_id) l
       on l.case_id = c.id
group by c.id;

-- 006: officer corrections (optional task)
create table corrections (
  id            uuid primary key default gen_random_uuid(),
  step_id       bigint not null references case_steps,
  bank_id       text not null references banks,   -- counts only for this bank's cases
  created_by    uuid not null references users,
  right_answer  text not null,
  reason        text not null,
  features      jsonb not null,                   -- copied from the step
  created_at    timestamptz not null default now(),
  removed_at    timestamptz
);

create table correction_uses (
  correction_id uuid not null references corrections,
  step_id       bigint not null references case_steps on delete cascade,
  effect        text not null,                    -- what it changed, in one sentence
  primary key (correction_id, step_id)
);
```

## Who writes what

Every part may read. Only one part writes.

| Writer | Tables |
| --- | --- |
| Engine | `runs`, `run_banks`, `inbox_events`, `documents`, `document_withdrawals`, `freeze_rules`, `cases`, `case_banks`, `messages`, `evidence`, `files`, `actions`, `freezes`, `case_transfers`, `case_links`, `correction_uses` |
| Engine, through `add_step` | `case_steps` |
| Portal | `banks`, `users`, `sessions`, `notices`, `corrections` |
| LLM client | `llm_calls` |
| Worker | `heartbeats` |

## Decisions and what we rejected

| Decision | Instead of | Why |
| --- | --- | --- |
| The inbox table is the work queue | Redis or RabbitMQ | One thing to restart. Saving an event and queueing it is a single write |
| "Urgent" and "unsure" are computed when read | Stored flags | They depend on the time, and stored flags go stale |
| PDFs are stored in the database | Files on disk | One backup, one volume. The library is small |
| Notices and corrections are never overwritten | Update in place | An officer can see what an old decision was based on |
| Text columns with checks | PostgreSQL enums | Adding a value is a smaller migration |
