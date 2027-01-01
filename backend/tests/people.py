"""People who use the portal in the tests."""

from fastapi.testclient import TestClient
from httpx import Response

PASSWORD = "correct horse battery"


class Person:
    """Someone with an own browser."""

    def __init__(self, client: TestClient, response: Response) -> None:
        assert response.status_code in (200, 201), response.text
        self._client = client
        self._cookie = f"session={response.cookies['session']}"
        self.id = response.json()["id"]
        client.cookies.clear()

    def call(self, method: str, path: str, **more) -> Response:
        response = self._client.request(method, path, headers={"cookie": self._cookie}, **more)
        self._client.cookies.clear()
        return response

    def access(self) -> str:
        return self.call("GET", "/api/auth/me").json()["access"]


def sign_up(client: TestClient, bank: str, email: str = "") -> Person:
    form = {"name": "Officer", "email": email or f"officer@{bank.lower()}-bank.com"}
    return Person(
        client,
        client.post("/api/auth/signup", json={**form, "password": PASSWORD, "bank_id": bank}),
    )


def sign_in(client: TestClient, email: str, password: str = PASSWORD) -> Response:
    return client.post("/api/auth/login", json={"email": email, "password": password})


def approve(admin: Person, officer: Person, bank: str) -> None:
    assert admin.call("POST", f"/api/admin/users/{officer.id}/approve").status_code == 200
    assert admin.call("POST", f"/api/admin/banks/{bank}/approve").status_code == 200
