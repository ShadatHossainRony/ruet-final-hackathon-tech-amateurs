"""Talks to Byte City. Every request of the engine goes through here.

Reading is repeated when it fails. Acting is not: the engine has to decide that,
because a request without an answer may have worked.
"""

import asyncio
import time
from collections import deque
from datetime import datetime
from typing import Any

import httpx

from app.city.errors import CityError, DidNotHappen, MaybeHappened
from app.city.models import (
    Account,
    AccountTransfer,
    Action,
    BankDocument,
    CityRun,
    Freeze,
    Started,
    Transfer,
)
from app.config import get_settings

# The city allows 10 a second for each run. The rest is room for its clock and ours.
REQUESTS_PER_SECOND = 8
WAIT_BEFORE_READING_AGAIN = (0.5, 1, 2)
WAIT_AFTER_SLOW_DOWN = 1
MOST_SLOW_DOWNS = 5
DOCUMENTS_PER_PAGE = 50  # the most that the city allows


class Pace:
    """Lets at most REQUESTS_PER_SECOND through in any second."""

    def __init__(self) -> None:
        self._sent: deque[float] = deque(maxlen=REQUESTS_PER_SECOND)
        self._turn = asyncio.Lock()

    async def wait(self) -> None:
        async with self._turn:
            if len(self._sent) == self._sent.maxlen:
                await asyncio.sleep(max(0, self._sent[0] + 1 - time.monotonic()))
            self._sent.append(time.monotonic())


def new_connection(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """One for the whole worker. It keeps connections open between requests."""
    settings = get_settings()
    return httpx.AsyncClient(
        base_url=settings.city_url.rstrip("/"),
        headers={"Authorization": f"Bearer {settings.city_key.get_secret_value()}"},
        timeout=httpx.Timeout(10, connect=3),
        transport=transport,
    )


class _City:
    """One part of the city. Sends requests slowly enough and sorts the errors."""

    def __init__(self, connection: httpx.AsyncClient, path: str) -> None:
        self._connection = connection
        self._path = path
        self._pace = Pace()

    async def download(self, url: str) -> bytes:
        """A PDF, from the `url` of its attachment."""
        return (await self._read_raw(url, {})).content

    async def _read(self, path: str, **query: Any) -> dict[str, Any]:
        return (await self._read_raw(path, query)).json()

    async def _read_raw(self, path: str, query: dict[str, Any]) -> httpx.Response:
        for wait in WAIT_BEFORE_READING_AGAIN:
            try:
                return await self._request("GET", path, params=query)
            except (DidNotHappen, MaybeHappened):
                await asyncio.sleep(wait)
        return await self._request("GET", path, params=query)

    async def _send(
        self, path: str, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        return (await self._request("POST", path, json=body, headers=headers)).json()

    async def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        # The city's own links, such as the url of a file, are complete paths.
        url = path if path.startswith("/v1/") else self._path + path
        for _ in range(MOST_SLOW_DOWNS):
            await self._pace.wait()
            try:
                response = await self._connection.request(method, url, **options)
            except httpx.ConnectError as error:
                raise DidNotHappen(0, "NO_CONNECTION", "The city can't be reached.") from error
            except httpx.TransportError as error:
                raise MaybeHappened(0, "NO_ANSWER", type(error).__name__) from error
            if response.status_code != 429:
                break
            await asyncio.sleep(WAIT_AFTER_SLOW_DOWN)
        if response.is_success:
            return response
        raise _error_of(response)


class CityClient(_City):
    """One run of the city."""

    def __init__(self, connection: httpx.AsyncClient, city_run_id: str) -> None:
        super().__init__(connection, f"/v1/runs/{city_run_id}")

    # Reading

    async def run(self) -> CityRun:
        return CityRun.model_validate(await self._read(""))

    async def inbox(self, after: int = 0) -> list[dict[str, Any]]:
        return (await self._read("/inbox", after=after))["events"]

    async def transfer(self, ref: str) -> Transfer:
        return Transfer.model_validate(await self._read(f"/transfers/{ref}"))

    async def account(self, account_id: str) -> Account:
        return Account.model_validate(await self._read(f"/accounts/{account_id}"))

    async def transfers(
        self, account_id: str, since: datetime | None = None, until: datetime | None = None
    ) -> list[AccountTransfer]:
        """Newest first, at most 200."""
        times = {"from": since, "to": until}
        found = await self._read(
            f"/accounts/{account_id}/transfers",
            **{name: time.isoformat() for name, time in times.items() if time},
        )
        return [AccountTransfer.model_validate(transfer) for transfer in found["transfers"]]

    async def action(self, action_id: str) -> Action:
        return Action.model_validate(await self._read(f"/actions/{action_id}"))

    async def freeze(self, freeze_id: str) -> Freeze:
        return Freeze.model_validate(await self._read(f"/freezes/{freeze_id}"))

    async def file(self, file_id: str) -> bytes:
        return (await self._read_raw(f"/files/{file_id}", {})).content

    # Acting

    async def connect(self, bank_id: str, token: str) -> None:
        await self._send(f"/banks/{bank_id}/connect", {"token": token})

    async def reply(self, message_id: str, text: str) -> None:
        await self._send(f"/messages/{message_id}/reply", {"message": text})

    async def open_case(self, message_ids: list[str]) -> str:
        return (await self._send("/cases", {"message_ids": message_ids}))["case_id"]

    async def add_message(self, case_id: str, message_id: str) -> None:
        await self._send(f"/cases/{case_id}/messages", {"message_id": message_id})

    async def act(self, case_id: str, action: dict[str, Any], idempotency_key: str) -> Started:
        headers = {"Idempotency-Key": idempotency_key}
        return Started.model_validate(
            await self._send(f"/cases/{case_id}/actions", action, headers)
        )

    async def close(
        self, case_id: str, outcome: str, to_caller: str, to_bank: str, evidence: list[str]
    ) -> None:
        body = {
            "outcome": outcome,
            "message_to_caller": to_caller,
            "report_to_bank": to_bank,
            "evidence": evidence,
        }
        await self._send(f"/cases/{case_id}/close", body)


class CityLibrary(_City):
    """The bank documents in force before a run. Reading them needs no run."""

    def __init__(self, connection: httpx.AsyncClient) -> None:
        super().__init__(connection, "/v1/documents")

    async def documents(self) -> list[BankDocument]:
        found: list[BankDocument] = []
        while True:
            page = await self._read("", limit=DOCUMENTS_PER_PAGE, offset=len(found))
            found += [BankDocument.model_validate(document) for document in page["documents"]]
            if page["next"] is None or not page["documents"]:
                return found


def _error_of(response: httpx.Response) -> CityError:
    status = response.status_code
    try:
        body = response.json()
    except ValueError:
        body = {}
    details = (
        status,
        body.get("error", "UNKNOWN"),
        body.get("message", "No explanation."),
        body.get("case_id"),
    )
    if status in (429, 503):
        return DidNotHappen(*details)
    if status >= 500:
        return MaybeHappened(*details)
    return CityError(*details)
