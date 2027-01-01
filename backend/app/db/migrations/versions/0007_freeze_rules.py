"""what each bank asks for before it freezes money"""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("""
create table freeze_rules (
  documents_hash bytea primary key,             -- of all texts that were read, so a new text is read
  bank_id        text not null references banks,
  document_ids   text[] not null,
  rules          jsonb not null,
  created_at     timestamptz not null default now()
);

-- A rule can come from several documents together, so it can't belong to one of them.
alter table documents drop column rule;
""")
