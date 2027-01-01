# ruff: noqa: F811 (the fixtures of the other files)
"""Questions are answered from the bank's notices and documents, as they are at that moment."""

from decimal import Decimal

import pytest

from tests.test_first_case import QUESTION, city, message, work  # noqa: F401
from tests.test_loop import STARTED, joined


class Model:
    """Reads every message as a question, and answers as the test says."""

    def __init__(self) -> None:
        self.claims = QUESTION
        self.answers: list[dict | None] = []
        self.seen: list[str] = []

    async def complete(self, request):
        from app.llm.client import LLMResult

        if request.purpose == "triage":
            return LLMResult("OK", self.claims, Decimal(0), 1, "fake")
        self.seen.append(request.user)
        data = self.answers.pop(0) if self.answers else None
        return LLMResult("OK" if data else "TIMEOUT", data, Decimal(0), 1, "fake")


@pytest.fixture
def model(monkeypatch) -> Model:
    from app.llm import client

    fake = Model()
    monkeypatch.setattr(client, "complete", fake.complete)
    return fake


@pytest.fixture
def notice(sql):
    def write(body: str, bank: str = "BCB") -> str:
        sql("insert into users (email, name, password_hash, role, bank_id, status) values"
            f" ('{bank}@example.test', 'Officer', 'x', 'OFFICER', '{bank}', 'APPROVED')"
            " on conflict do nothing")  # fmt: skip
        rows = sql(
            f"insert into notices (bank_id, title, body, created_by) select '{bank}', 'Hours',"
            f" '{body}', id from users where email = '{bank}@example.test' returning id::text"
        )
        return rows[0][0]

    return write


def document(sql, id_: str, body: str, issuer: str = "BCB") -> None:
    sql("insert into documents (document_id, issuer, title, issued, effective, body, extraction_method, content_hash) values"
        f" ('{id_}', '{issuer}', 'Charges', '2026-01-01', '2026-01-01', '{body}', 'ORIGINAL', '{id_}')")  # fmt: skip


def ask(n: int = 6, **changes) -> dict:
    return message(n, text="branch koytay bondho hoy?", transfer_ref=None, **changes)


def test_a_notice_answers_the_question(city, model, work, notice, sql) -> None:
    id_ = notice("On Thursday our branches close at 2 PM.")
    notice("Another bank.", bank="NEON")
    model.answers = [{"reply": "They close at 2 PM.", "used": ["NOTICE-1"], "read": []}]
    work(joined(), STARTED, ask())
    assert city.replies == [("MSG-6", "They close at 2 PM.")]
    assert sql("select reply_sources from messages") == [([id_],)]
    assert "close at 2 PM" in model.seen[0] and "Another bank" not in model.seen[0]
    assert city.cases == {}


def test_a_removed_notice_is_gone_from_the_next_answer(city, model, work, notice, sql) -> None:
    notice("On Thursday our branches close at 2 PM.")
    model.answers = [{"reply": "At 2 PM.", "used": ["NOTICE-1"], "read": []}]
    work(joined(), STARTED, ask())
    sql("update notices set removed_at = now()")
    notice("On Thursday our branches close at 3 PM.")
    model.answers = [{"reply": "At 3 PM.", "used": ["NOTICE-1"], "read": []}]
    work(ask(7))
    assert "2 PM" not in model.seen[1] and "3 PM" in model.seen[1]
    assert [reply for _, reply in city.replies] == ["At 2 PM.", "At 3 PM."]


def test_a_document_is_read_when_its_title_fits(city, model, work, sql) -> None:
    document(sql, "X-1", "A new card costs 575 Tk.")
    document(sql, "Y-1", "From nobody.", issuer="Fraud Control Council")
    model.answers = [
        {"reply": None, "used": [], "read": ["X-1", "Y-1"]},
        {"reply": "It costs 575 Tk.", "used": ["X-1", "Z-9"]},
    ]
    work(joined(), STARTED, ask())
    assert "575" not in model.seen[0] and "575" in model.seen[1]
    assert "nobody" not in model.seen[1] and "Y-1" not in model.seen[0]
    assert city.replies == [("MSG-6", "It costs 575 Tk.")]
    assert sql("select reply_sources from messages") == [(["X-1"],)]


def test_an_invented_number_is_never_sent(city, model, work, notice, sql) -> None:
    notice("A new card is free.")
    model.answers = [{"reply": "A new card costs 900 Tk.", "used": ["NOTICE-1"], "read": []}]
    work(joined(), STARTED, ask())
    assert "900" not in city.replies[0][1]
    assert sql("select reply_sources from messages") == [([],)]


def test_without_the_model_the_customer_still_gets_a_reply(city, model, work) -> None:
    work(joined(), STARTED, ask())
    assert len(city.replies) == 1 and city.replies[0][1]


def test_questions_about_other_people_get_nothing(city, model, work) -> None:
    model.claims = QUESTION | {"about": "SOMEONE_ELSES_ACCOUNT"}
    work(joined(), STARTED, ask())
    assert model.seen == [] and len(city.replies) == 1
