import asyncio

import pytest
from fastapi.testclient import TestClient
from httpx import Response

KEY = {"authorization": "Bearer city-key"}
AT = "2027-01-01T23:10:00+06:00"


def joined(n: int, bank: str, token: str = "token-1", run: str = "R-1") -> dict:
    return {
        "run_id": run, "n": n, "kind": "BANK_JOINED", "at": AT,
        "bank": bank, "name": bank, "token": token,
    }  # fmt: skip


def message(n: int, text: str = "help", run: str = "R-1") -> dict:
    return {
        "run_id": run, "n": n, "kind": "MESSAGE", "at": AT, "id": f"MSG-{n}", "bank": "BCB",
        "customer": {"id": "C-1", "name": "Test", "accounts": ["BC-1"]},
        "text": text, "transfer_ref": None, "attachments": [],
    }  # fmt: skip


@pytest.fixture
def send(client: TestClient):
    def post(event: dict, status: int = 200) -> str:
        response = client.post("/events", json=event, headers=KEY)
        assert response.status_code == status, response.text
        return response.json().get("status")

    return post


def test_event_is_saved_once(send, sql) -> None:
    assert send(message(1, "ভাই help")) == "saved"
    assert send(message(1, "ভাই help")) == "known"
    rows = sql("select n, kind, status, payload->>'text', city_at from inbox_events")
    assert [tuple(row[:4]) for row in rows] == [(1, "MESSAGE", "NEW", "ভাই help")]
    assert rows[0][4].isoformat().startswith("2027-01-01T")


def test_same_number_with_other_content_keeps_the_first(send, sql) -> None:
    send(message(1, "first"))
    assert send(message(1, "second")) == "known"
    assert sql("select payload->>'text' from inbox_events") == [("first",)]
    assert sql("select count(*) from runs") == [(1,)]


def test_token_waits_for_the_engine_outside_the_payload(send, sql) -> None:
    send(joined(1, "BCB", "very-secret"))
    assert sql("select bank_id, token, connected_at from run_banks") == [
        ("BCB", "very-secret", None)
    ]
    assert "very-secret" not in sql("select payload::text from inbox_events")[0][0]
    assert send(joined(1, "BCB", "very-secret")) == "known"


def test_new_test_runner_with_the_same_run_name(send, sql) -> None:
    for n, bank in enumerate(("BCB", "NEON"), 1):
        send(joined(n, bank, "old"))
    send(message(3, "old night"))
    # The new container starts again. Its events may arrive in any order.
    assert send(joined(2, "NEON", "new")) == "saved"
    assert send(joined(1, "BCB", "new")) == "saved"
    assert send(message(3, "new night")) == "saved"
    query = (
        "select r.incarnation, e.n, e.payload->>'text' from inbox_events e"
        " join runs r on r.id = e.run_id order by 1, 2"
    )
    assert sql(query) == [
        (1, 1, None), (1, 2, None), (1, 3, "old night"),
        (2, 1, None), (2, 2, None), (2, 3, "new night"),
    ]  # fmt: skip


def test_two_runs_at_once_stay_apart(send, sql) -> None:
    send(message(1, run="R-1"))
    send(message(1, run="R-2"))
    assert sql("select count(distinct run_id) from inbox_events") == [(2,)]


def test_many_deliveries_at_the_same_moment(client: TestClient, sql) -> None:
    from httpx import ASGITransport, AsyncClient

    events = [joined(n, bank) for n, bank in enumerate(("BCB", "DOEL", "NEON", "OHB", "SKY"), 1)]

    async def deliver() -> list[Response]:
        transport = ASGITransport(app=client.app)
        async with AsyncClient(transport=transport, base_url="http://test") as city:
            return await asyncio.gather(
                *(city.post("/events", json=event, headers=KEY) for event in events * 4)
            )

    answers = client.portal.call(deliver)
    assert [answer.status_code for answer in answers] == [200] * 20
    assert sorted(answer.json()["status"] for answer in answers) == ["known"] * 15 + ["saved"] * 5
    assert sql("select count(*) from runs") == [(1,)]
    assert sql("select count(*) from run_banks") == [(5,)]


def test_connection_check_saves_nothing(send, sql) -> None:
    assert send({"run_id": "R-0", "n": 0, "kind": "CONNECTION_CHECK", "at": AT}) == "ok"
    assert sql("select count(*) from runs") == [(0,)]


def test_the_address_can_be_opened_in_a_browser(client: TestClient, sql) -> None:
    response = client.get("/events", follow_redirects=False)
    assert (response.status_code, response.json()["status"]) == (200, "ready")
    assert client.head("/events").status_code == 200
    assert sql("select count(*) from inbox_events") == [(0,)]


@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer wrong"}, {"authorization": "é"}])
def test_only_byte_city_can_send_events(client: TestClient, sql, headers: dict) -> None:
    encoded = {name: value.encode() for name, value in headers.items()}
    response = client.post("/events", json=message(1), headers=encoded)
    assert (response.status_code, response.json()["error"]) == (401, "WRONG_KEY")
    assert sql("select count(*) from inbox_events") == [(0,)]


def test_without_a_key_of_our_own_everything_is_refused(client, monkeypatch) -> None:
    from pydantic import SecretStr

    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "city_key", SecretStr(""))
    for value in ("Bearer ", "Bearer", ""):
        assert (
            client.post("/events", json=message(1), headers={"authorization": value}).status_code
            == 401
        )


def test_broken_events_are_refused_and_not_logged(client: TestClient, send, caplog) -> None:
    for body in ("", "[]", "{", '{"run_id": "R-1"}', '{"token": "very-secret", "n": "x"}'):
        assert client.post("/events", content=body, headers=KEY).status_code == 422
    send({**joined(1, "BCB", "very-secret"), "bank": "XYZ"}, status=422)
    assert "very-secret" not in caplog.text


def test_unknown_kinds_and_strange_text_are_saved(send, sql) -> None:
    send({"run_id": "R-1", "n": 1, "kind": "SOMETHING_NEW", "at": AT, "more": [1]})
    send(message(2, "zero \x00 here"))
    assert sql("select count(*) from inbox_events") == [(2,)]


def test_database_problem_asks_the_city_to_try_again(client, monkeypatch) -> None:
    from sqlalchemy.exc import OperationalError

    from app.events import router

    async def broken(*_):
        raise OperationalError("insert", {}, Exception("gone"))

    monkeypatch.setattr(router, "save_event", broken)
    response = client.post("/events", json=message(1), headers=KEY)
    assert (response.status_code, response.json()["error"]) == (503, "TRY_AGAIN")


def test_reading_the_inbox_again_starts_no_new_run(client: TestClient, send, sql) -> None:
    from app.db.session import new_session
    from app.events.inbox import save_event

    send(joined(1, "BCB"))
    send(message(2))

    async def catch_up() -> list[bool]:
        events = [joined(1, "BCB"), message(2), message(3)]
        async with new_session.begin() as session:
            return [
                await save_event(session, {**event, "at": "2027-01-01T17:10:00.000Z"})
                for event in events
            ]

    assert client.portal.call(catch_up) == [False, False, True]
    assert sql("select count(*) from runs") == [(1,)]


def test_a_last_slash_in_the_address_is_the_same_city(client, monkeypatch) -> None:
    from app.config import get_settings
    from app.events.inbox import source_id

    def of(url: str) -> str:
        monkeypatch.setattr(get_settings(), "city_url", url)
        return source_id.__wrapped__()

    assert of("http://city:1/") == of("http://city:1") != of("http://city:2")
