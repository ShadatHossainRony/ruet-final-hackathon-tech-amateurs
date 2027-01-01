"""Loading the bank documents, and choosing those that count. All documents here are invented."""

import asyncio
import logging
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from tests.test_loop import AT, STARTED, handle, work

NIGHT = datetime.fromisoformat("2027-01-01T23:10:00+06:00")
SCAN = (Path(__file__).parent / "files" / "text_bangla.pdf").read_bytes()
BROKEN = (Path(__file__).parent / "files" / "unreadable.pdf").read_bytes()


def document(id_: str, issuer: str = "NEON", *, pdf: bool = False, **changes) -> dict:
    url = f"/v1/documents/{id_}/file"
    file = {"id": id_, "name": f"{id_}.pdf", "content_type": "application/pdf", "url": url}
    return {"id": id_, "issuer": issuer, "title": f"Title of {id_}", "issued": "2026-05-01",
            "effective": "2026-06-01", "replaces": None, "body": None if pdf else f"Text of {id_}",
            "attachment": file if pdf else None} | changes  # fmt: skip


class PretendedLibrary:
    """Gives at most two documents at a time, whatever we ask for."""

    def __init__(self, *documents: dict) -> None:
        self.documents = list(documents)
        self.pdf = SCAN
        self.broken_answers = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.broken_answers:
            self.broken_answers -= 1
            return httpx.Response(401, json={"error": "WRONG_KEY", "message": "..."})
        if request.url.path.endswith("/file"):
            return httpx.Response(200, content=self.pdf)
        if request.url.path.endswith("/inbox"):
            return httpx.Response(200, json={"events": []})
        offset = int(request.url.params["offset"])
        page = self.documents[offset : offset + 2]
        more = offset + 2 < len(self.documents)
        return httpx.Response(200, json={"documents": page, "next": "/v1/more" if more else None})


def load(city: PretendedLibrary) -> None:
    from app.city.client import new_connection
    from app.db.session import engine
    from app.documents.library import load_library

    async def run() -> None:
        async with new_connection(httpx.MockTransport(city)) as connection:
            await load_library(connection)
        await engine.dispose()

    asyncio.run(run())


def in_force(run_id: uuid.UUID, bank: str = "NEON", at: datetime = NIGHT) -> list[str]:
    from app.db.session import engine, new_session
    from app.documents.rules import documents_in_force

    async def run() -> list[str]:
        async with new_session() as db:
            found = [rule.document_id for rule in await documents_in_force(db, run_id, bank, at)]
        await engine.dispose()
        return found

    return asyncio.run(run())


@pytest.fixture
def run_id(sql) -> uuid.UUID:
    rows = sql("insert into runs (source_id, city_run_id) values ('test', 'R-1') returning id")
    return rows[0][0]


def test_all_pages_are_saved_with_the_text_of_pdfs(sql) -> None:
    load(PretendedLibrary(*(document(f"T-{n}") for n in range(4)), document("T-PDF", pdf=True)))
    rows = sql("select document_id, extraction_method, pdf is not null from documents order by 1")
    assert rows == [(f"T-{n}", "ORIGINAL", False) for n in range(4)] + [
        ("T-PDF", "TEXT_LAYER", True)
    ]
    assert len(sql("select body from documents where document_id = 'T-PDF'")[0][0]) > 50


def test_only_new_and_changed_documents_are_read_again(sql, monkeypatch) -> None:
    from app.documents import library

    city = PretendedLibrary(document("T-1"), document("T-PDF", pdf=True))
    load(city)
    reads = []
    read_pdf = library.extract_pdf
    monkeypatch.setattr(library, "extract_pdf", lambda pdf: reads.append(1) or read_pdf(pdf))

    load(city)
    assert reads == []

    city.documents[0]["body"] = "A new text"
    load(city)
    assert reads == []
    assert sql("select body from documents where document_id = 'T-1'") == [("A new text",)]


def test_an_unreadable_pdf_has_no_text(sql, caplog) -> None:
    city = PretendedLibrary(document("T-PDF", pdf=True))
    city.pdf = BROKEN
    with caplog.at_level(logging.WARNING):
        load(city)
    assert sql("select body, pdf is not null from documents") == [("", True)]
    assert "T-PDF can't be read" in caplog.text


def test_the_worker_tries_again_until_the_library_is_there(sql, monkeypatch) -> None:
    from app.city.client import new_connection
    from app.db.session import engine
    from app.documents import library

    city = PretendedLibrary(document("T-1"))
    city.broken_answers = 2
    monkeypatch.setattr(library, "TRY_AGAIN_AFTER", 0.01)
    monkeypatch.setattr(
        library, "new_connection", lambda: new_connection(httpx.MockTransport(city))
    )

    async def run() -> None:
        await asyncio.wait_for(library.keep_library(asyncio.Event()), 10)
        await engine.dispose()

    asyncio.run(run())
    assert sql("select document_id from documents") == [("T-1",)]


def test_which_documents_count(sql, run_id) -> None:
    load(
        PretendedLibrary(
            document("OLD"),
            document("NEW", replaces="OLD", effective="2026-12-01"),
            document("LATER", replaces="NEW", effective="2027-01-02"),
            document("CITY-RULE", "CITY", effective="2026-01-01"),
            document("OTHER-BANK", "SKY"),
            document("STRANGER", "Council of Strangers", replaces="NEW"),
            document("WRONG-REPLACEMENT", "CITY", replaces="NEW", effective="2026-01-02"),
        )
    )
    assert in_force(run_id) == ["NEW", "WRONG-REPLACEMENT", "CITY-RULE"]
    # Midnight in the city is still the day before in London.
    after_midnight = datetime.fromisoformat("2027-01-01T18:30:00+00:00")
    assert in_force(run_id, at=after_midnight)[0] == "LATER"


def test_a_rule_of_tonight_counts_before_its_day(sql, run_id) -> None:
    load(PretendedLibrary(document("OLD")))
    sql(
        "insert into documents (run_id, document_id, issuer, title, issued, effective, replaces,"
        " body, extraction_method, content_hash) values (:run, 'TONIGHT', 'NEON', '', '2027-01-01',"
        " '2027-01-02', 'OLD', 'text', 'ORIGINAL', 'x')",
        run=run_id,
    )
    assert in_force(run_id) == ["TONIGHT"]


def test_messages_go_on_while_a_scan_is_read(sql, monkeypatch) -> None:
    """And nobody uses a rule of that bank before it is read."""
    from app.documents import library
    from app.documents.freeze_rules import rules_of

    city = PretendedLibrary()
    change = {"run_id": "R-1", "n": 1, "kind": "RULE_CHANGE", "at": AT, "bank": "NEON",
              "withdrawn": "OLD", "document": document("TONIGHT", pdf=True),
              "freezes_under_review": []}  # fmt: skip
    extract_pdf = library.extract_pdf
    seen = []

    async def use(engine) -> None:
        may_go_on = asyncio.Event()

        async def slow(pdf):
            await may_go_on.wait()
            return await extract_pdf(pdf)

        monkeypatch.setattr(library, "extract_pdf", slow)
        await asyncio.wait_for(engine.handle_new_events(), 5)
        [run] = engine._runs.values()
        seen.append(await rules_of(run.run_id, "NEON", NIGHT))
        run.look_again("case", 100)
        may_go_on.set()
        while not run.is_due("case"):  # the cases wake when the text is there
            await asyncio.sleep(0.01)
        for task in list(engine._reading):
            task.cancel()

    handle(city, change, use)
    assert seen == [None]
    assert sql("select status from inbox_events") == [("DONE",)]
    assert sql("select length(body) > 50 from documents") == [(True,)]


def test_a_wrong_key_is_named_in_the_log(sql, monkeypatch, caplog) -> None:
    from app.city.client import new_connection
    from app.documents import library

    city = PretendedLibrary(document("T-1"))
    city.broken_answers = 1
    monkeypatch.setattr(library, "TRY_AGAIN_AFTER", 0.01)
    monkeypatch.setattr(
        library, "new_connection", lambda: new_connection(httpx.MockTransport(city))
    )

    async def run() -> None:
        from app.db.session import engine

        await asyncio.wait_for(library.keep_library(asyncio.Event()), 10)
        await engine.dispose()

    with caplog.at_level(logging.WARNING):
        asyncio.run(run())
    assert "WRONG_KEY (status 401)" in caplog.text and "CITY_KEY" in caplog.text


@pytest.mark.parametrize("pdf", [False, True])
def test_a_rule_change_counts_only_in_its_run(sql, pdf: bool) -> None:
    city = PretendedLibrary(document("OLD"))
    load(city)
    work(city, STARTED)
    run_id = sql("select id from runs")[0][0]
    for freeze_id, status in (("FZ-1", "ACTIVE"), ("FZ-2", "ACTIVE"), ("FZ-3", "LAPSED")):
        sql(
            "insert into freezes (run_id, freeze_id, account_id, bank_id, amount, kind, status)"
            " values (:run, :id, 'NB-1000', 'NEON', 500, 'TEMPORARY', :status)",
            run=run_id,
            id=freeze_id,
            status=status,
        )
    change = {"run_id": "R-1", "n": 6, "kind": "RULE_CHANGE", "at": AT, "bank": "NEON",
              "withdrawn": "OLD", "document": document("TONIGHT", pdf=pdf, effective="2027-01-01"),
              "freezes_under_review": ["FZ-1", "FZ-3"]}  # fmt: skip
    work(city, change)

    assert in_force(run_id) == ["TONIGHT"]
    assert sql("select body <> '' from documents where run_id is not null") == [(not pdf,)]
    if pdf:
        work(city, catch_up=True)  # as after a restart
        assert sql("select length(body) > 50 from documents where run_id is not null") == [(True,)]
    other = sql("insert into runs (source_id, city_run_id) values ('test', 'R-2') returning id")
    assert in_force(other[0][0]) == ["OLD"]
    assert sql("select status from freezes order by freeze_id") == [
        ("UNDER_REVIEW",), ("ACTIVE",), ("LAPSED",),
    ]  # fmt: skip
    assert sql("select replaced_by from document_withdrawals") == [("TONIGHT",)]
    assert sql("select kind, status from inbox_events where n = 6") == [("RULE_CHANGE", "DONE")]
