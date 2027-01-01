"""Tests run on a real PostgreSQL in a temporary folder, without Docker."""

import os
from collections.abc import Iterator

import pgserver
import pytest
from alembic import command
from alembic.config import Config
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Connection, create_engine, text

from tests.people import PASSWORD, Person, sign_in


@pytest.fixture(scope="session", autouse=True)
def database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="delete")
    os.environ["DATABASE_URL"] = server.get_uri()
    os.environ["CITY_KEY"] = "city-key"
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    _stop_if_the_app_uses_another_database(url)
    command.upgrade(Config("alembic.ini"), "head")
    yield url
    server.cleanup()


def _stop_if_the_app_uses_another_database(url: str) -> None:
    """A test file that imports the app at its top fixes the address too early."""
    from app.config import get_settings

    if get_settings().database_url != url:
        pytest.exit("Import the app inside the tests, not at the top of the file.", 1)


EMPTY_THE_TABLES = text("truncate users, runs, heartbeats, documents, freeze_rules cascade")


@pytest.fixture
def db(database: str) -> Iterator[Connection]:
    """A connection to empty tables. Its changes are undone after the test."""
    engine = create_engine(database)
    with engine.connect() as connection:
        connection.execute(EMPTY_THE_TABLES)
        yield connection
        connection.rollback()
    engine.dispose()


@pytest.fixture(scope="session")
def running_app(database: str) -> Iterator[TestClient]:
    # Imported here, because the address of the database is known only now.
    from app.main import app
    from app.portal.access import with_access

    @app.get("/api/test-probe", dependencies=[Depends(with_access)])
    async def probe() -> str:
        return "open"

    with TestClient(app) as client:
        yield client


@pytest.fixture
def client(running_app: TestClient, database: str) -> TestClient:
    """The running app with empty tables and no cookies."""
    from app.portal import auth

    engine = create_engine(database)
    with engine.begin() as connection:
        connection.execute(EMPTY_THE_TABLES)
        connection.execute(text("update banks set portal_status = 'NONE', portal_status_at = null"))
    engine.dispose()
    auth.wrong_sign_ins.reset()
    auth.sign_ups.reset()
    running_app.cookies.clear()
    return running_app


@pytest.fixture
def admin(client: TestClient) -> Person:
    from app.portal.create_admin import create_admin

    client.portal.call(create_admin, "admin@golden-hour.com", "Admin", PASSWORD)
    return Person(client, sign_in(client, "admin@golden-hour.com"))


@pytest.fixture
def sql(client: TestClient, database: str):
    """Runs one statement and commits it."""
    engine = create_engine(database)

    def run(statement: str, **values):
        with engine.begin() as connection:
            result = connection.execute(text(statement), values)
            return result.all() if result.returns_rows else None

    yield run
    engine.dispose()


@pytest.fixture
def sample(client: TestClient) -> None:
    from app.db.session import new_session
    from app.sample_data import fill

    async def run() -> None:
        async with new_session.begin() as db:
            await fill(db)

    client.portal.call(run)
