"""The engine against a small pretended city."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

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
                await asyncio.gather(*engine._reading)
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


def handle(city: PretendedCity, event: dict, use) -> None:
    """Saves the event and runs `use` with an engine that has not handled it yet."""
    from app.city.client import new_connection
    from app.db.session import engine as database_engine
    from app.db.session import new_session
    from app.engine.loop import Engine
    from app.events.inbox import save_event

    async def run() -> None:
        async with new_session.begin() as db:
            await save_event(db, event)
        async with new_connection(httpx.MockTransport(city)) as connection:
            await use(Engine(connection))
        await database_engine.dispose()

    asyncio.run(run())


def test_a_bank_is_asked_until_the_run_starts(city, sql) -> None:
    city.down = 100
    work(city, joined())
    sql("update inbox_events set attempts = 20, locked_until = null")
    work(city)
    [(status, seconds)] = sql(
        "select status, extract(epoch from locked_until - now()) from inbox_events"
    )
    assert status == "NEW" and seconds <= 5
    sql("update inbox_events set locked_until = null")
    sql("update runs set status = 'RUNNING'")
    work(city)
    assert sql("select status from inbox_events") == [("FAILED",)]


def test_an_event_is_not_lost_when_the_database_fails(city, sql, monkeypatch) -> None:
    from sqlalchemy.exc import OperationalError

    from app.engine import loop

    async def broken(*_) -> None:
        raise OperationalError("update", {}, Exception("gone"))

    city.down = 1

    async def use(engine) -> None:
        with monkeypatch.context() as patch:
            patch.setattr(loop, "_try_later", broken)
            with pytest.raises(OperationalError):
                await engine.handle_new_events()
        await engine.handle_new_events()

    handle(city, joined(), use)
    assert sql("select status from inbox_events") == [("DONE",)]


def test_a_case_wakes_only_after_the_commit(city, sql, monkeypatch) -> None:
    from app.engine import loop

    case_id, seen = uuid.uuid4(), []

    async def handler(db, run, event) -> None:
        run.look_again(case_id, 100)
        run.wake(case_id)
        seen.append(run.is_due(case_id))

    monkeypatch.setitem(loop.HANDLERS, "RUN_ENDED", handler)

    async def use(engine) -> None:
        await engine.handle_new_events()
        seen.extend(run.is_due(case_id) for run in engine._runs.values())

    handle(city, ENDED, use)
    assert seen == [False, True]


@pytest.mark.parametrize(("minutes", "expected"), [(10, 10), (-10, 2), (None, 2)])
def test_the_clock_only_moves_forward_to_the_time_of_the_city(minutes, expected) -> None:
    from app.city.errors import CityError
    from app.engine.clock import Clock
    from app.engine.context import RunContext, correct_clock

    start = datetime(2027, 1, 1, 16, 50, tzinfo=UTC)
    two_minutes_ago = datetime.now(UTC) - timedelta(seconds=18)

    class City:
        async def run(self):
            if minutes is None:
                raise CityError(500, "CITY_ERROR", "...")
            return SimpleNamespace(at=start + timedelta(minutes=minutes))

    run = RunContext(run_id=uuid.uuid4(), name="R-1", city=City())
    run.clock = Clock(start, start + timedelta(minutes=65), two_minutes_ago, 9)
    asyncio.run(correct_clock(run))
    passed = (run.clock.now() - start).total_seconds() / 60
    assert passed == pytest.approx(expected, abs=0.2)


@pytest.mark.parametrize(("limit", "finished"), [(5, [True]), (0.05, [])])
def test_running_work_may_finish_before_the_worker_stops(sql, monkeypatch, limit, finished) -> None:
    from app.db.session import engine as database_engine
    from app.engine import loop

    done = []

    async def case_work() -> None:
        await asyncio.sleep(0.4)
        done.append(True)

    async def start(self) -> None:
        if not self.desk._tasks and not done:
            self.desk._tasks["case"] = task = asyncio.create_task(case_work())
            task.add_done_callback(lambda _: self.desk._tasks.pop("case"))

    monkeypatch.setattr(loop.Engine, "start_due_work", start)
    monkeypatch.setattr(loop, "SECONDS_TO_FINISH", limit)

    async def run() -> None:
        stop = asyncio.Event()
        asyncio.get_running_loop().call_later(0.1, stop.set)
        await asyncio.wait_for(loop.run(stop), 10)
        await database_engine.dispose()

    asyncio.run(run())
    assert done == finished
