import asyncio
import json
import time
from collections.abc import Callable

import httpx
import pytest

from app.city import client as city
from app.city.errors import CityError, DidNotHappen, MaybeHappened

ACTION = {"type": "LIST_REQUESTS"}


def call(answer: Callable[[httpx.Request], httpx.Response], use: Callable):
    """Runs `use` with a client whose city is the function `answer`."""

    async def run():
        async with city.new_connection(httpx.MockTransport(answer)) as connection:
            return await use(city.CityClient(connection, "R-1"))

    return asyncio.run(run())


def refuse(status: int, code: str, **more) -> httpx.Response:
    return httpx.Response(status, json={"error": code, "message": "...", **more})


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(city, "WAIT_BEFORE_READING_AGAIN", (0, 0, 0))
    monkeypatch.setattr(city, "WAIT_AFTER_SLOW_DOWN", 0)


@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (400, "WRONG_TYPE", CityError),
        (403, "BANK_NOT_CONNECTED", CityError),
        (404, "ACCOUNT_NOT_FOUND", CityError),
        (409, "CASE_CLOSED", CityError),
        (500, "CITY_ERROR", MaybeHappened),
        (503, "BANK_UNAVAILABLE", DidNotHappen),
        (504, "BANK_TIMEOUT", MaybeHappened),
    ],
)
def test_an_action_is_sent_once_and_the_error_says_what_we_know(status, code, kind) -> None:
    requests = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return refuse(status, code)

    with pytest.raises(CityError) as caught:
        call(answer, lambda c: c.act("K-1", ACTION, "key"))
    assert type(caught.value) is kind
    assert caught.value.code == code
    assert len(requests) == 1


def test_a_lost_connection_may_have_worked() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    with pytest.raises(MaybeHappened):
        call(answer, lambda c: c.act("K-1", ACTION, "key"))


def test_reading_is_repeated() -> None:
    answers = iter([refuse(503, "BANK_UNAVAILABLE"), refuse(504, "BANK_TIMEOUT"),
                    httpx.Response(200, json={"events": [{"n": 1}]})])  # fmt: skip
    assert call(lambda _: next(answers), lambda c: c.inbox()) == [{"n": 1}]


def test_slow_down_is_repeated_also_for_actions() -> None:
    answers = iter([refuse(429, "SLOW_DOWN"),
                    httpx.Response(202, json={"action_id": "A-1",
                                              "ready_at": "2027-01-01T23:15:00+06:00"})])  # fmt: skip
    started = call(lambda _: next(answers), lambda c: c.act("K-1", ACTION, "key"))
    assert started.action_id == "A-1"


def test_an_action_carries_its_key_and_path() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/runs/R-1/cases/K-1/actions"
        assert request.headers["idempotency-key"] == "key"
        assert json.loads(request.content) == ACTION
        return httpx.Response(
            202, json={"action_id": "A-1", "ready_at": "2027-01-01T23:15:00+06:00"}
        )

    call(answer, lambda c: c.act("K-1", ACTION, "key"))


def test_a_limited_account_has_gaps() -> None:
    account = {"account_id": "DW-0090", "bank": "DOEL", "view": "LIMITED", "type": "STUDENT",
               "opened": "2024-03-11", "own_freezes": [],
               "monthly": [{"month": "2027-01", "in": 85000, "out": 85000, "count": 3}]}  # fmt: skip
    found = call(lambda _: httpx.Response(200, json=account), lambda c: c.account("DW-0090"))
    assert found.balance is None
    assert found.monthly[0].money_in == 85000


def test_a_known_message_names_its_case() -> None:
    with pytest.raises(CityError) as caught:
        call(lambda _: refuse(409, "MESSAGE_IN_CASE", case_id="K-7"),
             lambda c: c.open_case(["MSG-1"]))  # fmt: skip
    assert caught.value.case_id == "K-7"


def test_pace_stays_below_the_limit_of_the_city() -> None:
    async def many(c: city.CityClient) -> float:
        start = time.monotonic()
        await asyncio.gather(*(c.inbox() for _ in range(city.REQUESTS_PER_SECOND + 1)))
        return time.monotonic() - start

    assert call(lambda _: httpx.Response(200, json={"events": []}), many) >= 1


@pytest.mark.parametrize(
    ("answer", "text"),
    [(httpx.Response(200, json={"documents": [], "next": None}), "0 bank documents"),
     (refuse(401, "WRONG_KEY"), "WRONG_KEY (status 401)")],
)  # fmt: skip
def test_the_connection_check_says_what_is_wrong(answer, text, monkeypatch, capsys) -> None:
    from app.city import check

    new_connection = city.new_connection
    monkeypatch.setattr(
        check, "new_connection", lambda: new_connection(httpx.MockTransport(lambda _: answer))
    )
    try:
        asyncio.run(check.main())
        said = capsys.readouterr().out
    except SystemExit as stopped:
        said = str(stopped.code)
    assert text in said
