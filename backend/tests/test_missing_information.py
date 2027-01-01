# ruff: noqa: F811 (the fixtures of the other files)
"""Asking for what is missing, and reading what the caller sends."""

from datetime import datetime

import pytest

from tests.test_first_case import THEFT, TRANSFER, message, model  # noqa: F401
from tests.test_freezes import FROZEN, STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

NONE = {"status": "NONE"}


def update(n: int, info: str, text: str, files: tuple[str, ...] = ()) -> dict:
    return {
        "run_id": "R-1", "n": n, "kind": "CALLER_UPDATE", "at": "2027-01-01T23:05:00+06:00",
        "message_id": "MSG-6", "info": info, "evidence_id": f"ST-{n}", "text": text,
        "attachments": [{"id": id_, "name": f"{id_}.pdf"} for id_ in files],
    }  # fmt: skip


@pytest.fixture
def pdf_says(monkeypatch, city):
    """What is in the PDFs that the caller sends."""
    from app.engine import answers
    from app.extraction.pdf import ExtractedText

    texts: dict[str, str] = {}

    async def extract(data: bytes) -> ExtractedText:
        text = texts[data.decode().strip('"')]
        return ExtractedText(text, "OCR", readable=bool(text))

    original = city.answer
    city.answer = lambda method, path, body: (
        (200, path[1]) if path[0] == "files" else original(method, path, body)
    )
    monkeypatch.setattr(answers, "extract_pdf", extract)
    return texts


@pytest.fixture
def understands(monkeypatch, model):
    """The model finds ids and amounts in some texts, and a theft in all of them."""
    from app.llm import client

    known: dict[str, dict] = {}
    original = model.complete

    async def complete(request):
        model.claims = THEFT | next((c for text, c in known.items() if text in request.user), {})
        return await original(request)

    monkeypatch.setattr(client, "complete", complete)
    return known


def questions(city) -> list[str]:
    return [action["info"] for action in city.requests("ASK_CALLER")]


def test_the_transfer_is_asked_for_step_by_step(city, understands, work, sql) -> None:
    understands["it was 20400"] = {"amount_taka": 20_400}
    city.results = {
        "ASK_CALLER": [NONE, NONE, STATEMENT | {"text": "it was 20400"}, NONE],
    }
    work(joined(), STARTED, message(transfer_ref=None), rounds=6)
    assert questions(city) == ["HOW_IT_HAPPENED", "TRANSACTION_ID", "AMOUNT_AND_TIME", "RECIPIENT"]
    assert sql("select stolen_amount from cases") == [(20_400,)]
    assert sql("select ref from case_transfers") == [("TX-1",)]


def test_nothing_is_asked_twice(city, understands, work) -> None:
    city.results = {"ASK_CALLER": [NONE] * 9}
    work(joined(), STARTED, message(transfer_ref=None), rounds=8)
    assert sorted(questions(city)) == [
        "AMOUNT_AND_TIME", "HOW_IT_HAPPENED", "PAYMENT_PROOF", "RECIPIENT", "TRANSACTION_ID",
    ]  # fmt: skip


def test_a_file_can_name_the_transfer(city, understands, work, pdf_says, sql) -> None:
    understands["Ref TX-1"] = {"transfer_ids": ["TX-1"]}
    pdf_says["F-1"] = "SMS: sent 20,400 Tk. Ref TX-1"
    attached = [{"id": "F-1", "name": "sms.pdf"}]
    work(joined(), STARTED, message(transfer_ref=None, attachments=attached))
    assert sql("select stolen_amount from cases") == [(20_400,)]
    assert sql("select body, extraction_method from files") == [(pdf_says["F-1"], "OCR")]


def test_an_unreadable_file_is_reported_as_unread(city, understands, work, pdf_says, sql) -> None:
    pdf_says["F-1"] = ""
    work(joined(), STARTED, message(attachments=[{"id": "F-1", "name": "photo.pdf"}]))
    assert sql("select uncertainty from case_steps where title like '%file F-1'") == [
        ("We can't read this file.",)
    ]


TEMPORARY = FROZEN | {"kind": "TEMPORARY"}


def need_a_report(bank_rule, city) -> None:
    confirm = ["TRACE", ("POLICE_REPORT", 1_000)]
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=confirm, asking_again="RENEWS"))
    city.results = {
        "ASK_CALLER": [STATEMENT, {"status": "LATER"}],
        "REQUEST_FREEZE": [TEMPORARY],
        "CONFIRM_FREEZE": [{"status": "ACCEPTED"}],
    }


def test_a_late_police_report_makes_the_freeze_last(
    city, understands, work, bank_rule, pdf_says
) -> None:
    need_a_report(bank_rule, city)
    pdf_says["F-7"] = "General diary. Transaction TX-1, 20,400 Tk."
    work(joined(), STARTED, message())
    assert "POLICE_REPORT" in questions(city) and city.requests("CONFIRM_FREEZE") == []
    work(update(50, "POLICE_REPORT", "here", ("F-7",)))
    [request] = city.requests("CONFIRM_FREEZE")
    assert set(request["evidence"]) == {"TX-1", "F-7"}
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_report_about_another_theft_is_not_used(
    city, understands, work, bank_rule, pdf_says, sql
) -> None:
    need_a_report(bank_rule, city)
    pdf_says["F-7"] = "General diary. Transaction TX-999, 20,400 Tk."
    work(joined(), STARTED, message())
    work(update(50, "POLICE_REPORT", "here", ("F-7",)))
    assert city.requests("CONFIRM_FREEZE") == []
    assert sql("select count(*) from case_steps where title like '%doesn''t fit this theft'") == [
        (1,)
    ]


@pytest.mark.parametrize(
    ("text", "fits"),
    [
        ("TX-1 20,400 Tk", True),
        ("লেনদেন TX-1, টাকা ২০,৪০০", True),
        ("20400 taka stolen", True),  # no transaction on it
        ("TX-1 2,040 Tk", True),  # a scan may garble the amount
        ("TX-2 20,400 Tk", False),
        ("", True),  # unreadable: the bank has to look at it
    ],
)
def test_police_reports_are_compared_with_the_record(text, fits) -> None:
    from app.city.models import Transfer
    from app.engine.answers import find_mismatch

    assert (find_mismatch(text, Transfer.model_validate(TRANSFER)) is None) == fits


@pytest.mark.parametrize(
    ("time", "near"), [("22:40", True), ("22:55", True), ("23:10", False), ("10:40", False)]
)
def test_times_are_compared_in_city_time(time, near) -> None:
    from app.engine.transfers import _is_near

    assert _is_near(datetime.fromisoformat("2027-01-01T16:40:00+00:00"), time) == near
