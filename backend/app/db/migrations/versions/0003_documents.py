"""bank documents"""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    op.execute("""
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
  rule              jsonb,                    -- structured rule, made by the engine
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
""")
