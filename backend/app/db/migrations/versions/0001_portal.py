"""portal"""

from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("""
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

insert into banks (id, name, account_prefix) values
  ('BCB',  'Byte City Bank',   'BC-'),
  ('DOEL', 'Doel Wallet',      'DW-'),
  ('NEON', 'Neon Bank',        'NB-'),
  ('OHB',  'Old Harbour Bank', 'OH-'),
  ('SKY',  'Skyline Bank',     'SK-');
""")
