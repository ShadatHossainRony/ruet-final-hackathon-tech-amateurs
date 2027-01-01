"""The engine against a small pretended city."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

AT = "2027-01-01T22:50:00+06:00"
STARTED = {"run_id": "R-1", "n": 5, "kind": "RUN_STARTED", "at": AT, "starts_at": AT,
           "ends_at": "2027-01-01T23:55:00+06:00", "seconds_per_minute": 9.0}  # fmt: skip

MESSAGE = {"run_id": "R-1", "n": 6, "kind": "MESSAGE", "at": "2027-01-01T22:56:00+06:00",
           "id": "MSG-1", "bank": "BCB", "text": "help", "transfer_ref": None,
           "customer": {"id": "C-1", "name": "Test Person", "accounts": ["BC-1000"]},
           "attachments": [{"id": "F-1", "name": "sms.pdf"}]}  # fmt: skip
ENDED = {"run_id": "R-1", "n": 7, "kind": "RUN_ENDED", "at": "2027-01-01T23:55:00+06:00"}


def joined(n: int = 1, bank: str = "BCB", token: str = "token-a") -> dict:
    return {"run_id": "R-1", "n": n, "kind": "BANK_JOINED", "at": AT,
            "bank": bank, "name": bank, "token": token}  # fmt: skip


class PretendedCity:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.connected: list[tuple[str, str]] = []
        self.down = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/inbox"):
            return httpx.Response(200, json={"events": self.events})
        if self.down:
            self.down -= 1
            return httpx.Response(503, json={"error": "BANK_UNAVAILABLE", "message": "..."})
        token = json.loads(request.content)["token"]
        self.connected.append((request.url.path.split("/")[-2], token))
        return httpx.Response(200, json={"bank": "BCB", "connected": True})


@pytest.fixture
def city() -> PretendedCity:
    return PretendedCity()


def work(city: PretendedCity, *events: dict, catch_up: bool = False) -> None:
    """Saves the events and lets the engine handle them."""
    from app.city.client import new_connection
    from app.db.session import engine as database_engine
    from app.db.session import new_session
    from app.engine.loop import Engine
    from app.events.inbox import save_event

    async def run() -> None:
        for event in events:
            async with new_session.begin() as db:
                await save_event(db, event)
        async with new_connection(httpx.MockTransport(city)) as connection:
            engine = Engine(connection)
            if catch_up:
                await engine.catch_up()
            await engine.handle_new_events()
        await database_engine.dispose()

    asyncio.run(run())


def test_banks_connect_and_the_tokens_are_deleted(city, sql) -> None:
    work(city, joined(2, "NEON", "b"), joined(1, "BCB", "a"))
    assert city.connected == [("BCB", "a"), ("NEON", "b")]
    assert sql("select token, connected_at is not null from run_banks") == [(None, True)] * 2


def test_a_run_from_start_to_end(city, sql) -> None:
    work(city, joined(), STARTED, MESSAGE)
    assert sql("select status, seconds_per_minute from runs") == [("RUNNING", 9)]
    assert sql("select message_id, customer_accounts from messages") == [("MSG-1", ["BC-1000"])]
    assert sql("select file_id, message_id from files") == [("F-1", "MSG-1")]
    work(city, ENDED)
    assert sql("select status from runs") == [("ENDED",)]
    assert sql("select count(*) from messages") == [(1,)]


def test_a_bank_that_is_down_is_asked_again(city, sql) -> None:
    city.down = 1
    work(city, joined())
    assert sql("select status, attempts, last_error from inbox_events") == [
        ("NEW", 1, "DidNotHappen")
    ]
    sql("update inbox_events set locked_until = null")
    work(city)
    assert sql("select status from inbox_events") == [("DONE",)]
    assert city.connected == [("BCB", "token-a")]


def test_missed_events_are_found_again(city, sql) -> None:
    city.events = [joined(), STARTED, MESSAGE]
    work(city, joined(), catch_up=True)
    assert sql("select n, status from inbox_events order by n") == [
        (1, "DONE"), (5, "DONE"), (6, "DONE")
    ]  # fmt: skip


def test_an_old_run_gets_no_events_of_a_new_container(city, sql) -> None:
    work(city, joined(token="old"), STARTED)
    city.events = [joined(token="new"), STARTED, MESSAGE]
    work(city, catch_up=True)
    work(city, catch_up=True)
    assert sql("select incarnation, status from runs order by 1") == [(1, "ENDED"), (2, "RUNNING")]
    assert sql("select incarnation from messages join runs on runs.id = messages.run_id") == [(2,)]
    assert city.connected == [("BCB", "old"), ("BCB", "new")]


def test_work_of_a_stopped_worker_is_taken_up_again(city, sql) -> None:
    work(city, joined(), STARTED)
    sql("update inbox_events set status = 'WORKING'")
    from app.db.session import engine, new_session
    from app.engine.catch_up import put_back_unfinished

    async def put_back() -> None:
        async with new_session.begin() as db:
            await put_back_unfinished(db)
        await engine.dispose()

    asyncio.run(put_back())
    work(city)
    assert sql("select distinct status from inbox_events") == [("DONE",)]
    assert city.connected == [("BCB", "token-a")]  # not connected twice


def test_city_time() -> None:
    from app.engine.clock import Clock

    start = datetime(2027, 1, 1, 16, 50, tzinfo=UTC)
    real = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    clock = Clock(start, start + timedelta(minutes=65), real, 9)
    assert clock.at(real + timedelta(seconds=90)) == start + timedelta(minutes=10)
    assert clock.at(real + timedelta(hours=5)) == clock.ends_at
    assert clock.at(real - timedelta(seconds=9)) == start
