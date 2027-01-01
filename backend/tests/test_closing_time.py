# ruff: noqa: F811 (the fixtures of the other files)
"""The last minutes of a run, and what stays open after it."""

import asyncio

import pytest

from tests.test_first_case import message, model  # noqa: F401
from tests.test_freezes import FROZEN, STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import ENDED, STARTED, joined

SLOW = STARTED | {"seconds_per_minute": 9}  # as in judging
TEMPORARY = FROZEN | {"kind": "TEMPORARY"}


@pytest.fixture
def minutes_left(sql):
    """Moves the start back, until so many of the 65 minutes are left."""
    return lambda minutes: sql(
        "update inbox_events set received_at = now() - :seconds * interval '1 second' "
        "where kind = 'RUN_STARTED'",
        seconds=(65 - minutes) * 9,
    )


@pytest.mark.parametrize(
    ("decision", "outcome"), [("FREEZE", "RECOVERED"), ("NO_FREEZE", "REJECTED")]
)
def test_a_freeze_is_confirmed_in_the_last_minutes(
    city, model, work, bank_rule, minutes_left, sql, decision, outcome
) -> None:
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=["TRACE", "POLICE_REPORT"]))
    city.results = {"REQUEST_FREEZE": [TEMPORARY]}
    work(joined(), SLOW, message())
    assert city.requests("CONFIRM_FREEZE") == []

    bank_rule("X-1", rule(kind="TEMPORARY", confirm=["TRACE"]))
    city.results = {"CONFIRM_FREEZE": [{"status": "ACCEPTED"}]}
    sql(
        "update case_steps set detail = jsonb_set(detail, '{decision}', to_jsonb(:decision ::text))"
        " where kind = 'DECISION'",
        decision=decision,
    )
    minutes_left(5.9)
    work(rounds=3)
    assert len(city.requests("CONFIRM_FREEZE")) == (decision == "FREEZE")
    assert [closed["outcome"] for closed in city.closed] == [outcome]


def test_slow_work_does_not_eat_the_time_to_close(
    city, model, work, minutes_left, monkeypatch, sql
) -> None:
    from app.engine import casework

    work(joined(), SLOW, message())

    async def never_ends(*_) -> bool:
        await asyncio.sleep(60)
        return False

    monkeypatch.setattr(casework, "work_on_theft", never_ends)
    minutes_left(6.1)  # closing begins in a second
    work(rounds=1)
    assert [closed["outcome"] for closed in city.closed] == ["LOST"]


def test_a_run_that_ends_leaves_no_open_case(city, model, work, sql) -> None:
    work(joined(), SLOW, message())
    assert sql("select count(*) > 0 from case_steps where status = 'WAITING'") == [(True,)]
    work(ENDED | {"n": 200})
    assert city.closed == []
    assert sql("select status, outcome, closed_at is not null from cases") == [
        ("CLOSED", "LOST", True)
    ]
    assert sql("select count(*) from case_steps where status = 'WAITING'") == [(0,)]
    [(title, status)] = sql("select title, status from case_steps where kind = 'CLOSE'")
    assert "before we could close" in title and status == "FAILED"


@pytest.mark.parametrize(("story", "minutes"), [("GOODS_DISPUTE", 8), ("CODE_SHARED", 2)])
def test_a_case_without_work_is_looked_at_less_often(
    city, model, work, monkeypatch, story, minutes
) -> None:
    from app.engine.context import RunContext

    model.claims = model.claims | {"story": story}
    watching = {"account_id": "NB-2000", "ends_at": "2027-01-01T23:30:00+06:00"}
    city.results = {"ASK_CALLER": [STATEMENT], "WATCH_ACCOUNT": [watching]}
    pauses = []
    original = RunContext.look_again

    def look_again(run, id_, seconds) -> None:
        pauses.append(round(seconds / 9))
        original(run, id_, seconds)

    monkeypatch.setattr(RunContext, "look_again", look_again)
    work(joined(), SLOW, message(), rounds=5)
    assert pauses[-1] == minutes
