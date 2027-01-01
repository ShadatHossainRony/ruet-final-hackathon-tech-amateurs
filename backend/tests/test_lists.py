"""The lists of cases, freezes and activity: what counts as urgent, and what each bank sees."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.people import Person, approve, sign_up

CASE = "(select id from cases where city_case_id = :name)"


@pytest.fixture
def officer(client: TestClient, admin: Person, sample: None):
    def of(bank: str) -> Person:
        person = sign_up(client, bank)
        approve(admin, person, bank)
        return person

    return of


def cases(person: Person) -> dict[str, dict]:
    return {case["city_case_id"]: case for case in person.call("GET", "/api/cases").json()}


def add_action(sql, case: str, status: str, minute: int, about: str = "{}") -> None:
    sql(
        "insert into actions (case_id, type, bank_id, idempotency_key, request, status, reason,"
        f" created_at) values ({CASE}, 'CONFIRM_FREEZE', 'NEON', :key, cast(:about as jsonb), :status,"
        " 'OVER_LIMIT', now() + make_interval(mins => :minute))",
        name=case,
        key=str(uuid.uuid4()),
        status=status,
        minute=minute,
        about=about,
    )


def test_each_bank_sees_the_freezes_of_its_cases(officer) -> None:
    def seen_by(bank: str) -> dict[str, tuple]:
        rows = officer(bank).call("GET", "/api/freezes").json()
        return {
            row["freeze_id"]: (row["account_id"], row["whose"], row["city_case_id"]) for row in rows
        }

    assert seen_by("BCB") == {
        "FZ-1": ("NB-••04", "OUR_CUSTOMERS_MONEY", "K-1"),
        "FZ-2": ("DW-••15", "OUR_CUSTOMERS_MONEY", "K-1"),
    }
    assert seen_by("NEON") == {
        "FZ-1": ("NB-7204", "OUR_ACCOUNT", "K-1"),
        "FZ-2": ("DW-••15", "SAME_CASE", "K-1"),
    }
    assert seen_by("OHB") == {}
    assert seen_by("SKY") == {"FZ-9": ("SK-6620", "OUR_ACCOUNT", "K-3")}


def test_a_freeze_in_a_case_of_others_does_not_name_the_case(officer, sql) -> None:
    sql("update freezes set case_id = (select id from cases where city_case_id = 'K-3')")
    freezes = officer("NEON").call("GET", "/api/freezes").json()
    assert [(row["freeze_id"], row["case_id"], row["city_case_id"]) for row in freezes] == [
        ("FZ-1", None, None)
    ]


def test_a_freeze_names_its_rule(officer) -> None:
    [freeze] = officer("DOEL").call("GET", "/api/freezes?status=ACTIVE").json()[-1:]
    assert freeze["rule"]["document_id"].startswith("SAMPLE-")
    assert freeze["rule"]["id"] and freeze["rule"]["title"] != freeze["rule"]["document_id"]
    [without] = officer("SKY").call("GET", "/api/freezes").json()
    assert without["rule"] is None


def test_time_left_is_counted_in_city_time(officer, sql) -> None:
    neon = officer("NEON")

    def minutes_left() -> dict[str, int | None]:
        rows = neon.call("GET", "/api/freezes").json()
        return {row["freeze_id"]: row["minutes_left"] for row in rows}

    assert minutes_left() == {"FZ-1": None, "FZ-2": None}  # this run has no start event
    sql(
        "insert into inbox_events (run_id, n, kind, city_at, payload, payload_hash, received_at)"
        " select id, 1, 'RUN_STARTED', starts_at, '{}', 'x', now() - interval '95 seconds' from runs"
    )
    # The run began 10 city minutes of 9 seconds ago, and the freeze ends in minute 45.
    assert minutes_left() == {"FZ-1": 34, "FZ-2": None}


def test_linked_cases_are_counted_also_at_other_banks(officer, admin: Person) -> None:
    for person in (admin, officer("BCB"), officer("NEON")):
        assert cases(person)["K-1"]["linked_cases"] == 1
    assert cases(admin)["K-3"]["linked_cases"] == 0


def test_a_failure_stops_counting_when_a_later_try_worked(admin: Person, sample, sql) -> None:
    add_action(sql, "K-1", "FAILED", 1)
    assert "ACTION_FAILED" in cases(admin)["K-1"]["attention"]
    add_action(sql, "K-1", "DONE", 0)  # earlier
    assert "ACTION_FAILED" in cases(admin)["K-1"]["attention"]
    add_action(sql, "K-1", "DONE", 2)
    assert "ACTION_FAILED" not in cases(admin)["K-1"]["attention"]

    failures = admin.call("GET", "/api/admin/failures").json()
    assert [(row["city_case_id"], row["bank_id"], row["repaired"]) for row in failures] == [
        ("K-1", "NEON", True),
        ("K-2", "NEON", False),
        ("K-2", "OHB", False),  # an error in our own work
    ]
    assert admin.call("GET", "/api/admin/overview").json()["failures"] == 2


@pytest.mark.parametrize("name", ["account_id", "freeze_id", "info"])
def test_success_elsewhere_repairs_nothing(admin: Person, sample, sql, name: str) -> None:
    def about(value: str) -> str:
        return json.dumps({name: value})

    add_action(sql, "K-1", "FAILED", 1, about("first"))
    add_action(sql, "K-1", "DONE", 2, about("second"))
    add_action(sql, "K-1", "DONE", 3)
    assert "ACTION_FAILED" in cases(admin)["K-1"]["attention"]
    add_action(sql, "K-1", "DONE", 4, about("first"))
    assert "ACTION_FAILED" not in cases(admin)["K-1"]["attention"]


def test_an_error_in_our_work_is_a_failure_until_the_work_goes_on(
    admin: Person, sample, sql
) -> None:
    def add_step(kind: str, status: str) -> None:
        sql(
            "insert into case_steps (case_id, kind, status, title, reason, city_at)"
            f" values ({CASE}, :kind, :status, 'The work stopped', 'We try again.', now())",
            name="K-1",
            kind=kind,
            status=status,
        )

    def errors() -> list[tuple]:
        rows = admin.call("GET", "/api/admin/failures").json()
        found = [r for r in rows if r["kind"] == "CASE_WORK" and r["city_case_id"] == "K-1"]
        return [(r["what"], r["reason"], r["bank_id"], r["repaired"]) for r in found]

    add_step("ERROR", "FAILED")
    assert errors() == [("The work stopped", "We try again.", "BCB", False)]
    assert "WORK_FAILED" in cases(admin)["K-1"]["attention"]
    add_step("ERROR", "FAILED")
    assert [repaired for *_, repaired in errors()] == [False, False]
    add_step("LOOKUP", "DONE")
    assert [repaired for *_, repaired in errors()] == [True, True]
    assert "WORK_FAILED" not in cases(admin)["K-1"]["attention"]


def test_waiting_for_the_caller_is_not_a_doubt(admin: Person, sample, sql) -> None:
    def decide(decision: str) -> None:
        sql(
            "insert into case_steps (case_id, kind, title, detail, city_at) values"
            f" ({CASE}, 'DECISION', 'Decided', jsonb_build_object('decision', cast(:decision as text)), now())",
            name="K-1",
            decision=decision,
        )

    def seen() -> tuple[bool, bool]:
        case = cases(admin)["K-1"]
        return case["waits_for_caller"], "UNSURE" in case["attention"]

    sql("update cases set confidence = 'LOW' where city_case_id = 'K-1'")
    decide("WAIT")
    assert seen() == (True, False)
    decide("FREEZE")
    assert seen() == (True, True)  # a real doubt stays visible
    sql(
        "update actions set status = 'DONE', result = '{\"status\": \"LATER\"}'"
        " where type = 'ASK_CALLER'"
    )
    assert seen() == (True, True)
    sql(
        "insert into evidence (run_id, case_id, evidence_id, kind, info, city_at)"
        " select run_id, id, 'ST-9', 'STATEMENT', 'POLICE_REPORT', now() from cases"
        " where city_case_id = 'K-1'"
    )
    assert seen() == (False, True)


def test_a_doubt_at_the_end_makes_a_case_unsure(admin: Person, sample, sql) -> None:
    assert cases(admin)["K-3"]["attention"] == []
    sql(
        "insert into case_steps (case_id, kind, title, uncertainty, city_at)"
        f" values ({CASE}, 'CLOSE', 'Case closed', 'The customer may be right.', now())",
        name="K-3",
    )
    assert cases(admin)["K-3"]["attention"] == ["UNSURE"]
    assert list(cases(admin)) == ["K-1", "K-2", "K-3"]  # urgent, then only unsure


def test_activity_of_each_bank(admin: Person, sample, sql) -> None:
    sql(
        "insert into messages (run_id, message_id, bank_id, customer_id, customer_name,"
        " customer_accounts, body, city_at) select id, 'MSG-900', 'SKY', 'C-1', 'Somebody', '{}',"
        " 'Call me on 01711-223344', now() from runs"
    )
    activity = admin.call("GET", "/api/admin/activity").json()
    banks = {row.pop("bank_id"): tuple(row.values()) for row in activity["banks"]}
    assert banks == {  # cases, open cases, frozen money, failures
        "BCB": (1, 1, 0, 0),
        "DOEL": (1, 1, 5_000, 0),
        "NEON": (2, 2, 35_000, 1),
        "OHB": (1, 1, 0, 1),
        "SKY": (1, 0, 0, 0),
    }
    newest = activity["steps"][0]
    assert (newest["city_case_id"], newest["bank_id"]) == ("K-3", "SKY")
    waiting = [(row["city_case_id"], row["bank_id"]) for row in activity["waiting"]]
    assert waiting == [(None, "SKY"), ("K-1", "BCB"), ("K-2", "OHB")]
    assert "01711" not in str(activity)
    nothing = admin.call("GET", f"/api/admin/activity?run={uuid.uuid4()}").json()
    assert (nothing["steps"], nothing["waiting"]) == ([], [])


def test_a_second_attempt_repairs_a_model_call(admin: Person, sample, sql) -> None:
    def add_call(purpose: str, status: str, seconds: int, latency_ms: int) -> None:
        sql(
            "insert into llm_calls (case_id, purpose, model, latency_ms, status, created_at)"
            f" values ({CASE}, :purpose, 'm', :latency, :status,"
            " now() + make_interval(secs => :seconds))",
            name="K-1",
            purpose=purpose,
            latency=latency_ms,
            status=status,
            seconds=seconds,
        )

    add_call("triage", "INVALID", 0, 900)
    add_call("triage", "OK", 20, 19_500)
    add_call("write_reply", "TIMEOUT", 0, 900)
    add_call("write_reply", "OK", 60, 2_000)  # a minute later, so it is another request
    failures = admin.call("GET", "/api/admin/failures").json()
    calls = {row["what"]: row for row in failures if row["kind"] == "MODEL_CALL"}
    assert calls["triage"]["repaired"] and not calls["write_reply"]["repaired"]
    assert (calls["triage"]["bank_id"], calls["triage"]["model"]) == ("BCB", "m")
