"""Tests run on a real PostgreSQL in a temporary folder, without Docker."""

import os
from collections.abc import Iterator

import pgserver
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine


@pytest.fixture(scope="session", autouse=True)
def database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="delete")
    os.environ["DATABASE_URL"] = server.get_uri()
    command.upgrade(Config("alembic.ini"), "head")
    yield server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    server.cleanup()


@pytest.fixture
def db(database: str) -> Iterator[Connection]:
    """A connection whose changes are undone after the test."""
    engine = create_engine(database)
    with engine.connect() as connection:
        yield connection
        connection.rollback()
    engine.dispose()
