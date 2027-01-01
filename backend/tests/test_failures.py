# ruff: noqa: F811 (the fixtures of the other files)
"""Work on a case that fails: officers see it, and we try again."""

import pytest

from tests.test_closing_time import SLOW
from tests.test_first_case import city, message, model, work  # noqa: F401
from tests.test_loop import joined


def test_a_failure_is_recorded_once_and_without_its_text(
    city, model, work, sql, monkeypatch
) -> None:
    from app.city.errors import DidNotHappen
    from app.engine import casework

    errors = [ValueError("Rahima 01712345678")] * 2 + [DidNotHappen(503, "X", "down")]

    async def fails(*_):
        if errors:
            raise errors.pop(0)
        return False

    monkeypatch.setattr(casework, "work_on_theft", fails)
    work(joined(), SLOW, message(), rounds=6)
    steps = sql("select title, reason, status from case_steps where kind = 'ERROR' order by id")
    assert [status for _, _, status in steps] == ["FAILED", "FAILED"]
    assert "unexpected" in steps[0][1] and "can't be reached" in steps[1][1]
    assert "Rahima" not in str(steps)


@pytest.mark.parametrize(
    ("failures", "until_closing", "pause"), [(1, 500, 3), (3, 500, 12), (9, 500, 60), (9, 20, 20)]
)
def test_the_pause_grows_but_never_into_the_closing_time(failures, until_closing, pause) -> None:
    from types import SimpleNamespace

    from app.engine.desk import _pause

    run = SimpleNamespace(seconds_until_closing=lambda: until_closing)
    assert _pause(run, failures) == pause
