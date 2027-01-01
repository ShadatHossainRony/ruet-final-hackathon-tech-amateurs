"""Sign-up, sign-in, approval and suspension."""

from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.portal import rate_limit
from tests.people import PASSWORD, Person, approve, sign_in, sign_up

WITHOUT_APPROVAL = {
    "/api/health",
    "/api/auth/signup",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
}


def protected_routes(client: TestClient) -> list[tuple[str, str]]:
    found = [
        (method.upper(), path)
        for path, methods in client.app.openapi()["paths"].items()
        if path.startswith("/api/") and path not in WITHOUT_APPROVAL
        for method in methods
    ]
    assert ("GET", "/api/admin/banks") in found
    assert ("GET", "/api/test-probe") in found
    return found


def assert_everything_is_closed(client: TestClient, person: Person, code: str) -> None:
    for method, path in protected_routes(client):
        response = person.call(method, path)
        assert (response.status_code, response.json()["error"]) == (403, code), (method, path)


def test_officer_gets_in_after_both_approvals(client: TestClient, admin: Person) -> None:
    officer = sign_up(client, "NEON")
    assert officer.access() == "WAITING_FOR_APPROVAL"
    admin.call("POST", "/api/admin/banks/NEON/approve")
    assert officer.access() == "WAITING_FOR_APPROVAL"
    admin.call("POST", f"/api/admin/users/{officer.id}/approve")
    assert officer.access() == "OPEN"
    assert officer.call("GET", "/api/test-probe").json() == "open"


def test_waiting_officer_sees_nothing(client: TestClient, admin: Person) -> None:
    assert_everything_is_closed(client, sign_up(client, "NEON"), "WAITING_FOR_APPROVAL")


def test_second_officer_of_an_approved_bank_still_waits(client: TestClient, admin: Person) -> None:
    approve(admin, sign_up(client, "NEON"), "NEON")
    stranger = sign_up(client, "NEON", "stranger@example.com")
    assert_everything_is_closed(client, stranger, "WAITING_FOR_APPROVAL")


def test_rejected_officer_sees_nothing(client: TestClient, admin: Person) -> None:
    officer = sign_up(client, "NEON")
    approve(admin, officer, "NEON")
    admin.call("POST", f"/api/admin/users/{officer.id}/reject")
    assert_everything_is_closed(client, officer, "REJECTED")


def test_suspension_works_at_once_and_can_be_undone(client: TestClient, admin: Person) -> None:
    officer, other = sign_up(client, "NEON"), sign_up(client, "BCB")
    approve(admin, officer, "NEON")
    approve(admin, other, "BCB")
    admin.call("POST", "/api/admin/banks/NEON/suspend")
    assert_everything_is_closed(client, officer, "BANK_SUSPENDED")
    assert other.access() == "OPEN"

    another = sign_up(client, "NEON", "another@neon-bank.com")
    assert another.access() == "WAITING_FOR_APPROVAL"
    assert officer.access() == "BANK_SUSPENDED"

    admin.call("POST", "/api/admin/banks/NEON/approve")
    assert officer.access() == "OPEN"


def test_approved_officer_is_not_an_admin(client: TestClient, admin: Person) -> None:
    officer = sign_up(client, "NEON")
    approve(admin, officer, "NEON")
    for method, path in protected_routes(client):
        if path.startswith("/api/admin/"):
            response = officer.call(method, path)
            assert (response.status_code, response.json()["error"]) == (403, "NOT_ALLOWED"), path


def test_without_a_session_everything_is_closed(client: TestClient) -> None:
    for method, path in protected_routes(client):
        for headers in ({}, {"cookie": "session=made-up"}):
            response = client.request(method, path, headers=headers)
            assert (response.status_code, response.json()["error"]) == (401, "NOT_SIGNED_IN"), path


def test_sign_out_and_expiry_end_the_session(client: TestClient, database: str) -> None:
    officer = sign_up(client, "NEON")
    assert officer.call("POST", "/api/auth/logout").status_code == 204
    assert officer.call("GET", "/api/auth/me").status_code == 401

    again = Person(client, sign_in(client, "officer@neon-bank.com"))
    engine = create_engine(database)
    with engine.begin() as connection:
        connection.execute(text("update sessions set expires_at = now() - interval '1 second'"))
    engine.dispose()
    assert again.call("GET", "/api/auth/me").status_code == 401


def test_wrong_sign_in_does_not_tell_what_was_wrong(client: TestClient) -> None:
    sign_up(client, "NEON")
    wrong_password = sign_in(client, "officer@neon-bank.com", "something else")
    wrong_email = sign_in(client, "nobody@neon-bank.com")
    assert wrong_password.status_code == wrong_email.status_code == 401
    assert wrong_password.json() == wrong_email.json()
    assert sign_in(client, "OFFICER@Neon-Bank.com").status_code == 200


def test_guessing_passwords_is_slowed_down(client: TestClient, monkeypatch) -> None:
    # The counts start again every minute, and that must not happen during this test.
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(monotonic=lambda: 90.0))
    sign_up(client, "NEON")
    answers = [
        sign_in(client, "officer@neon-bank.com", f"guess {n}").status_code for n in range(21)
    ]
    assert answers == [401] * 20 + [429]
    assert sign_in(client, "someone@else.com").status_code == 401


def test_bad_sign_ups(client: TestClient) -> None:
    good = {"name": "A", "email": "a@example.com", "password": PASSWORD, "bank_id": "NEON"}

    def answer(**change: str) -> tuple[int, str | None, str | None]:
        response = client.post("/api/auth/signup", json={**good, **change})
        assert change.get("password", PASSWORD) not in response.text
        return response.status_code, response.json().get("error"), response.json().get("field")

    assert answer(password="short") == (422, "INVALID", "password")
    assert answer(email="nonsense") == (422, "INVALID", "email")
    assert answer(email="two words@bank.com") == (422, "INVALID", "email")
    assert answer(email="made.up@bank.test") == (201, None, None)
    assert answer(name="  ") == (422, "INVALID", "name")
    assert answer(name="a\x00b") == (422, "INVALID", "name")
    assert answer(bank_id="XYZ") == (422, "INVALID", None)
    assert client.post("/api/auth/signup", json=good).status_code == 201
    assert answer(email="A@Example.com") == (409, "EMAIL_TAKEN", None)


def test_sign_up_can_not_choose_role_or_status(client: TestClient) -> None:
    form = {"name": "A", "email": "a@example.com", "password": PASSWORD, "bank_id": "NEON"}
    answer = client.post("/api/auth/signup", json={**form, "role": "ADMIN", "status": "APPROVED"})
    assert answer.json()["role"] == "OFFICER"
    assert answer.json()["access"] == "WAITING_FOR_APPROVAL"


def test_requests_from_other_websites_are_refused(client: TestClient) -> None:
    form = {"email": "a@example.com", "password": PASSWORD}
    answer = client.post("/api/auth/login", json=form, headers={"sec-fetch-site": "cross-site"})
    assert (answer.status_code, answer.json()["error"]) == (403, "NOT_ALLOWED")


def test_cookie_and_password_are_stored_safely(client: TestClient, database: str) -> None:
    answer = sign_in(client, "nobody@example.com")
    assert "set-cookie" not in answer.headers
    answer = client.post(
        "/api/auth/signup",
        json={"name": "A", "email": "a@example.com", "password": PASSWORD, "bank_id": "NEON"},
    )
    assert "HttpOnly" in answer.headers["set-cookie"]
    assert "SameSite=lax" in answer.headers["set-cookie"]
    engine = create_engine(database)
    with engine.connect() as connection:
        password_hash = connection.scalar(text("select password_hash from users"))
        token_hash = connection.scalar(text("select token_hash from sessions"))
    engine.dispose()
    assert password_hash.startswith("$argon2id$")
    assert answer.cookies["session"].encode() not in token_hash


def test_admin_command_sets_a_new_password(client: TestClient, admin: Person) -> None:
    from app.portal.create_admin import create_admin

    client.portal.call(create_admin, "admin@golden-hour.com", "Admin", "a new long password")
    assert admin.call("GET", "/api/auth/me").status_code == 401
    assert sign_in(client, "admin@golden-hour.com").status_code == 401
    assert sign_in(client, "admin@golden-hour.com", "a new long password").status_code == 200


def test_admin_sees_who_is_waiting(client: TestClient, admin: Person) -> None:
    sign_up(client, "NEON")
    banks = {bank["id"]: bank for bank in admin.call("GET", "/api/admin/banks").json()}
    assert len(banks) == 5
    assert banks["NEON"]["portal_status"] == "PENDING"
    assert banks["NEON"]["officers"][0]["status"] == "PENDING"
    assert "password" not in str(banks)
    assert banks["SKY"]["portal_status"] == "NONE"
    assert admin.call("POST", "/api/admin/banks/XYZ/approve").status_code == 404
    assert admin.call("POST", f"/api/admin/users/{admin.id}/reject").status_code == 404
