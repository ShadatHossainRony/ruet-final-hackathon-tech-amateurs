"""records for officers"""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute("""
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
""")
