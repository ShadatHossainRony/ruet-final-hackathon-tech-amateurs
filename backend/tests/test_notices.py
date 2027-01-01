"""Notices: each bank has its own, and a change works at once."""

import pytest
from fastapi.testclient import TestClient

from tests.people import Person, approve, sign_up

OPENING_HOURS = {"title": "Thursday", "text": "On Thursday our branches close at 2 PM."}


@pytest.fixture
def neon(client: TestClient, admin: Person) -> Person:
    person = sign_up(client, "NEON")
    approve(admin, person, "NEON")
    return person


def in_use(client: TestClient, bank: str) -> list[str]:
    """What the engine reads."""
    from app.db.session import new_session
    from app.records.notices import notices_in_use

    async def read() -> list[str]:
        async with new_session() as session:
            return [notice.body for notice in await notices_in_use(session, bank)]

    return client.portal.call(read)


def test_add_replace_and_remove(client: TestClient, neon: Person, sql) -> None:
    added = neon.call("POST", "/api/notices", json=OPENING_HOURS)
    assert (added.status_code, added.json()["written_by"]) == (201, "Officer")
    assert in_use(client, "NEON") == [OPENING_HOURS["text"]]

    path = f"/api/notices/{added.json()['id']}"
    changed = neon.call("PUT", path, json={**OPENING_HOURS, "text": "We close at 4 PM."})
    assert changed.status_code == 200
    assert in_use(client, "NEON") == ["We close at 4 PM."]
    assert neon.call("PUT", path, json=OPENING_HOURS).status_code == 404  # it was replaced

    assert neon.call("DELETE", f"/api/notices/{changed.json()['id']}").status_code == 204
    assert in_use(client, "NEON") == []
    assert neon.call("GET", "/api/notices").json() == []
    assert sql("select count(*), count(replaces) from notices") == [(2, 1)]


def test_other_banks_see_and_change_nothing(
    client: TestClient, admin: Person, neon: Person
) -> None:
    other = sign_up(client, "SKY")
    approve(admin, other, "SKY")
    path = f"/api/notices/{neon.call('POST', '/api/notices', json=OPENING_HOURS).json()['id']}"
    assert other.call("GET", "/api/notices").json() == []
    assert other.call("PUT", path, json=OPENING_HOURS).status_code == 404
    assert other.call("DELETE", path).status_code == 404
    assert in_use(client, "SKY") == []
    assert len(in_use(client, "NEON")) == 1


def test_admin_has_no_notices(admin: Person) -> None:
    assert admin.call("GET", "/api/notices").status_code == 403
    assert admin.call("POST", "/api/notices", json=OPENING_HOURS).status_code == 403


@pytest.mark.parametrize(
    "change", [{"title": " "}, {"text": ""}, {"text": "a\x00"}, {"text": "a" * 4001}]
)
def test_bad_notices_are_refused(neon: Person, change: dict) -> None:
    assert neon.call("POST", "/api/notices", json=OPENING_HOURS | change).status_code == 422
