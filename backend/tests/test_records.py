"""What each bank sees of the sample run.

K-1: stolen from BCB, went through NEON and DOEL. K-2: stolen from OHB, went to NEON.
K-3: only SKY. MSG-104: a question at NEON.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.people import Person, approve, sign_up

PREFIX = {"BCB": "BC-", "DOEL": "DW-", "NEON": "NB-", "OHB": "OH-", "SKY": "SK-"}
PHONES = ["01711-223344", "01711223344", "01XXX-720455", "০১৮১১-৫৫৬৬৭৭"]


@pytest.fixture
def officer(client: TestClient, admin: Person, sample: None):
    def of(bank: str) -> Person:
        person = sign_up(client, bank)
        approve(admin, person, bank)
        return person

    return of


def case_id(sql, name: str) -> uuid.UUID:
    return sql("select id from cases where city_case_id = :name", name=name)[0][0]


def get(person: Person, path: str):
    response = person.call("GET", f"/api{path}")
    assert response.status_code == 200, (path, response.text)
    return response.json()


def every_answer(client: TestClient, person: Person, sql) -> dict[str, str]:
    """Calls every reading route with every id in the database."""
    ids = {
        "{case_id}": [row[0] for row in sql("select id from cases")],
        "{file_id}": [row[0] for row in sql("select id from files")],
        "{document_id}": [row[0] for row in sql("select id from documents")],
    }
    answers = {}
    for path, methods in client.app.openapi()["paths"].items():
        if "get" not in methods or not path.startswith("/api/") or "test-probe" in path:
            continue
        name = next((name for name in ids if name in path), None)
        for id_ in ids[name] if name else [""]:
            url = path.replace(name, str(id_)) if name else path
            answers[url] = person.call("GET", url).text
    assert len(answers) > 15
    return answers


@pytest.mark.parametrize("bank", PREFIX)
def test_no_route_tells_a_bank_about_other_customers(client, officer, sql, bank: str) -> None:
    answers = every_answer(client, officer(bank), sql)
    secrets = []
    for name, body, owner in sql("select customer_name, body, bank_id from messages"):
        if owner != bank:
            secrets += [name, body]
    for body, owner in sql("select body, bank_id from evidence where body is not null"):
        if owner != bank:
            secrets.append(body)
    if bank != "NEON":
        secrets.append("Jamal Uddin")
    accounts = {"BC-5101", "NB-7204", "DW-8815", "OH-3307", "SK-6620", "NB-1188"}
    secrets += [account for account in accounts if not account.startswith(PREFIX[bank])]
    for url, answer in answers.items():
        for secret in secrets + PHONES:
            assert secret not in answer, (url, secret)


def test_a_case_of_others_looks_like_no_case(client, officer, sql) -> None:
    neon = officer("NEON")
    hidden = case_id(sql, "K-3")
    file = sql("select id from files where file_id = 'F-2'")[0][0]
    for path in [f"/cases/{hidden}", f"/cases/{hidden}/money", f"/files/{file}/pdf"]:
        answer = neon.call("GET", f"/api{path}")
        made_up = neon.call("GET", f"/api{path}".replace(str(hidden), str(uuid.uuid4())))
        assert answer.status_code == made_up.status_code == 404, path
        assert answer.json() == made_up.json()
    assert {case["city_case_id"] for case in get(neon, "/cases")} == {"K-1", "K-2"}
    assert get(neon, "/runs")[0]["cases"] == 2


def test_the_callers_bank_can_explain_the_case(officer, sql) -> None:
    case = get(officer("BCB"), f"/cases/{case_id(sql, 'K-1')}")
    assert case["our_role"] == ["VICTIM"]
    message = case["messages"][0]
    assert message["customer_name"] == "Farhana Akter"
    assert "•••44 theke phone" in message["text"]
    assert [(file["name"], file["has_pdf"]) for file in message["files"]] == [
        ("receipt.pdf", True),
        ("police_report.pdf", False),
    ]
    assert case["summary"].startswith("60,000 Tk went from BC-5101 to NB-••04")
    checked = next(step for step in case["steps"] if step["title"] == "Checked NB-••04")
    assert checked["detail"] is None


def test_the_holding_bank_can_judge_the_freeze(officer, sql) -> None:
    case = get(officer("NEON"), f"/cases/{case_id(sql, 'K-1')}")
    assert case["our_role"] == ["HOLDER"]
    assert case["messages"][0]["hidden"] is True
    assert case["messages"][0]["text"] is None
    decision = next(step for step in case["steps"] if step["kind"] == "DECISION")
    assert decision["title"].endswith("on NB-7204")
    assert decision["reason"] and decision["uncertainty"]
    assert decision["documents"][0]["title"] == "Temporary freeze after a fraud report"
    assert decision["evidence_ids"] == ["TX-5550001", "ST-1"]
    checked = next(step for step in case["steps"] if step["title"] == "Checked NB-7204")
    assert checked["detail"]["owner"] == "Jamal Uddin"
    assert checked["detail"]["phone"] == "•••55"
    assert [freeze["account_id"] for freeze in case["freezes"]] == ["NB-7204", "DW-••15"]


def test_facts_are_for_every_bank_and_words_only_for_the_callers(officer, sql) -> None:
    path = f"/cases/{case_id(sql, 'K-1')}"
    bcb = {item["evidence_id"]: item for item in get(officer("BCB"), path)["evidence"]}
    neon = {item["evidence_id"]: item for item in get(officer("NEON"), path)["evidence"]}
    transfer = "At 23:00, 60,000 Tk from BC-5101 went to NB-••04."
    assert (bcb["TX-5550001"]["text"], bcb["TX-5550001"]["hidden"]) == (transfer, False)
    assert neon["TX-5550001"]["text"] == "At 23:00, 60,000 Tk from BC-••01 went to NB-7204."
    assert neon["NB-7204"]["text"] == "We looked up the account NB-7204."
    assert neon["AP-1"]["text"] == "The duty manager approved a freeze on DW-••15."
    assert "OTP" in bcb["ST-1"]["text"]
    assert (neon["ST-1"]["text"], neon["ST-1"]["hidden"]) == (None, True)


def test_a_waiting_step_says_when_the_answer_comes(officer, sql) -> None:
    steps = get(officer("BCB"), f"/cases/{case_id(sql, 'K-1')}")["steps"]
    action = next(step for step in steps if step["status"] == "WAITING")["action"]
    assert (action["type"], action["bank_id"]) == ("ASK_CALLER", "BCB")
    assert action["ready_at"].startswith("2027-01-01T")


def test_names_in_shared_text_are_replaced(officer, sql) -> None:
    sql("update cases set summary = 'FARHANA AKTER (bc 5101) called from +8801711223344'")
    case = get(officer("DOEL"), f"/cases/{case_id(sql, 'K-1')}")
    assert case["summary"] == "a customer of BCB (BC-••01) called from •••44"


def test_admin_sees_everything_except_phones(client, admin, sample, sql) -> None:
    case = get(admin, f"/cases/{case_id(sql, 'K-1')}")
    assert case["messages"][0]["customer_name"] == "Farhana Akter"
    assert {"BC-5101", "NB-7204", "DW-8815"} <= set(case["summary"].replace(".", "").split())
    answers = every_answer(client, admin, sql)
    assert not [(url, p) for url, answer in answers.items() for p in PHONES if p in answer]


def test_urgent_cases_come_first(officer, sql) -> None:
    neon = officer("NEON")
    sql("update cases set confidence = 'HIGH' where city_case_id = 'K-2'")
    cases = {case["city_case_id"]: case for case in get(neon, "/cases")}
    assert cases["K-1"]["attention"] == ["FREEZE_ENDS_SOON", "UNSURE"]
    assert cases["K-2"]["attention"] == ["ACTION_FAILED", "WORK_FAILED"]

    sql("update actions set status = 'DONE'")
    sql("delete from case_steps where kind = 'ERROR'")
    assert [case["city_case_id"] for case in get(neon, "/cases")] == ["K-1", "K-2"]
    unsure = get(neon, "/cases?attention=UNSURE")
    assert [case["city_case_id"] for case in unsure] == ["K-1"]
    assert get(neon, "/cases?status=CLOSED") == []
    assert get(neon, f"/cases?run={uuid.uuid4()}") == []


def test_amounts_and_cost_of_a_case(officer, sql) -> None:
    case = get(officer("BCB"), "/cases")[0]
    assert (case["stolen"], case["frozen"]) == (60_000, 40_000)
    assert case["cost_usd"] == "0.005000"
    assert case["calls_of_unknown_cost"] == 0
    assert case["banks"] == ["BCB", "DOEL", "NEON"]


def test_calls_of_unknown_cost_are_counted_beside_the_cost(officer, sql) -> None:
    of_case, of_message = "case_id", "message_id"
    for target, table in (
        (of_case, "cases where city_case_id = 'K-1'"),
        (of_message, "messages where message_id = 'MSG-101'"),
    ):
        sql(
            f"insert into llm_calls ({target}, purpose, model, latency_ms, status)"
            f" select id, 'triage', 'm', 9, 'TIMEOUT' from {table}"
        )
    [case] = get(officer("BCB"), "/cases")
    assert (case["cost_usd"], case["calls_of_unknown_cost"]) == ("0.005000", 2)


OF_THE_THEFT = "update freezes set case_id = (select id from cases where city_case_id = 'K-1')"


@pytest.mark.parametrize("belongs_to", ["update freezes set case_id = null", OF_THE_THEFT])
def test_a_complaint_shows_its_freeze_as_its_own(officer, sql, belongs_to: str) -> None:
    sql(f"{belongs_to} where freeze_id = 'FZ-9'")
    sql("update freezes set status = 'ACTIVE', basis = 'SAMPLE-NEON-FREEZE'")
    complaint, theft = case_id(sql, "K-3"), case_id(sql, "K-1")
    sky = officer("SKY")
    case = get(sky, f"/cases/{complaint}")
    assert (case["disputed"], case["frozen"]) == (18_000, 0)  # the totals count it once
    [freeze] = case["freezes"]
    assert (freeze["freeze_id"], freeze["case_id"]) == ("FZ-9", str(complaint))
    assert freeze["rule"]["title"] == "Temporary freeze after a fraud report"
    assert str(theft) not in str(case)
    assert sky.call("GET", f"/api/cases/{theft}").status_code == 404
    # A complaint about an account at another bank shows that account masked.
    sql("update freezes set account_id = 'NB-7204', bank_id = 'NEON' where freeze_id = 'FZ-9'")
    [freeze] = get(sky, f"/cases/{complaint}")["freezes"]
    assert freeze["account_id"] == "NB-••04"
    assert get(officer("BCB"), "/cases")[0]["disputed"] is None


def test_a_step_says_how_often_its_action_was_sent(officer, sql) -> None:
    sql("update actions set attempts = 3 where type = 'ASK_CALLER'")
    steps = get(officer("BCB"), f"/cases/{case_id(sql, 'K-1')}")["steps"]
    assert next(s for s in steps if s["status"] == "WAITING")["action"]["attempts"] == 3


def test_linked_cases(officer, sql) -> None:
    neon = get(officer("NEON"), f"/cases/{case_id(sql, 'K-1')}")
    assert [link["city_case_id"] for link in neon["links"]] == ["K-2"]
    assert neon["links_at_other_banks"] == 0
    bcb = get(officer("BCB"), f"/cases/{case_id(sql, 'K-1')}")
    assert bcb["links"] == []
    assert bcb["links_at_other_banks"] == 1


def test_money_map(officer, sql) -> None:
    money = get(officer("NEON"), f"/cases/{case_id(sql, 'K-1')}/money")
    assert [(p["account"], p["is_start"], p["frozen"]) for p in money["places"]] == [
        ("BC-••01", True, 0),
        ("NB-7204", False, 35_000),
        ("DW-••15", False, 5_000),
        (None, False, 0),
    ]
    assert money["places"][3]["kind"] == "CASH"
    assert [(m["from_place"], m["to_place"], m["stolen"]) for m in money["moves"]] == [
        (0, 1, 60_000),
        (1, 2, 25_000),
        (2, 3, 20_000),
    ]
    assert (money["stolen"], money["frozen"], money["cashed_out"]) == (60_000, 40_000, 20_000)


def test_freezes_are_seen_by_the_banks_of_the_case(officer) -> None:
    def seen_by(bank: str) -> dict[str, str]:
        return {freeze["freeze_id"]: freeze["whose"] for freeze in get(officer(bank), "/freezes")}

    assert seen_by("NEON")["FZ-1"] == "OUR_ACCOUNT"
    # Its customer's money is frozen elsewhere, so it sees that, with hidden account numbers.
    assert set(seen_by("BCB").values()) == {"OUR_CUSTOMERS_MONEY"}
    assert seen_by("SKY") == {"FZ-9": "OUR_ACCOUNT"}  # from another case


def test_answered_questions_show_their_source(officer) -> None:
    messages = get(officer("NEON"), "/messages")
    assert [message["message_id"] for message in messages] == ["MSG-104"]
    assert messages[0]["sources"] == [
        {"kind": "DOCUMENT", "title": "Temporary freeze after a fraud report"}
    ]
    assert get(officer("BCB"), "/messages") == []


def test_documents_change_only_in_their_run(officer, sql) -> None:
    neon = officer("NEON")
    run = sql("select id from runs")[0][0]
    sql(
        "insert into documents (run_id, document_id, issuer, title, issued, effective, body,"
        " extraction_method, content_hash) values (:run, 'SAMPLE-NEW', 'NEON', 'New rule',"
        " '2027-01-01', '2027-01-01', 'text', 'ORIGINAL', 'x')",
        run=run,
    )
    sql(
        "insert into document_withdrawals values (:run, 'SAMPLE-NEON-FREEZE', 'SAMPLE-NEW', now())",
        run=run,
    )
    in_run = {d["document_id"]: d for d in get(neon, f"/documents?issuer=NEON&run={run}")}
    assert in_run["SAMPLE-NEON-FREEZE"]["withdrawn_at"]
    assert in_run["SAMPLE-NEW"]["only_in_this_run"] is True
    library = {d["document_id"]: d for d in get(neon, "/documents?issuer=NEON")}
    assert "SAMPLE-NEW" not in library
    assert library["SAMPLE-NEON-FREEZE"]["withdrawn_at"] is None

    old = library["SAMPLE-NEON-FREEZE"]["id"]
    assert get(neon, f"/documents/{old}?run={run}")["withdrawn_at"]
    assert get(neon, f"/documents/{old}")["withdrawn_at"] is None

    found = get(neon, "/documents?q=স্থগিত")
    assert [d["document_id"] for d in found] == ["SAMPLE-DOEL-FREEZE"]
    assert "লেনদেনের" in get(neon, f"/documents/{found[0]['id']}")["text"]
    assert neon.call("GET", f"/api/documents/{found[0]['id']}/pdf").status_code == 404
    assert get(neon, "/documents?q=%25") == []


def test_only_the_callers_bank_opens_the_file(officer, sql) -> None:
    file = sql("select id from files where file_id = 'F-1'")[0][0]
    answer = officer("BCB").call("GET", f"/api/files/{file}/pdf")
    assert answer.headers["content-type"] == "application/pdf"
    assert answer.content.startswith(b"%PDF")
    assert officer("NEON").call("GET", f"/api/files/{file}/pdf").status_code == 404


def test_steps_are_recorded_in_order_and_without_phones(client, sample, sql) -> None:
    from app.db.session import new_session
    from app.records.steps import add_step, finish_step

    case = case_id(sql, "K-2")

    async def work() -> int:
        async with new_session.begin() as db:
            return await add_step(
                db,
                case,
                "QUESTION",
                "Called 01711223344",
                city_at=datetime.now(UTC),
                status="WAITING",
            )

    async def finish(step: int) -> None:
        async with new_session.begin() as db:
            await finish_step(db, step)

    step = client.portal.call(work)
    query = "select title, status, finished_at from case_steps where id = :id"
    assert sql(query, id=step)[0] == ("Called •••44", "WAITING", None)
    client.portal.call(finish, step)
    title, status, finished_at = sql(query, id=step)[0]
    assert status == "DONE" and finished_at is not None


def test_sample_data_can_be_loaded_again(client, sample, sql) -> None:
    from app.db.session import new_session
    from app.sample_data import fill

    async def again() -> None:
        async with new_session.begin() as db:
            await fill(db)

    client.portal.call(again)
    assert sql("select count(*) from cases")[0][0] == 3


def test_sample_data_refuses_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import sample_data

    class Production:
        app_env = "production"

    monkeypatch.setattr(sample_data, "get_settings", Production)
    with pytest.raises(SystemExit):
        asyncio.run(sample_data.main())
