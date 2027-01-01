"""Migrations only go forward. To go back, restore the backup made before the deployment."""

from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings

engine = create_engine(get_settings().database_url, hide_parameters=True)
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
