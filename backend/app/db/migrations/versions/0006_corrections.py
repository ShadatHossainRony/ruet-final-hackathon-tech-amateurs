"""officer corrections (optional task)"""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("""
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
""")
