"""Activity, failures and costs for the admin."""

from decimal import Decimal

from fastapi.testclient import TestClient

from tests.people import Person


def add_calls_and_failures(sql) -> None:
    run = "(select id from runs limit 1)"
    k1 = "(select id from cases where city_case_id = 'K-1')"
    question = "(select id from messages where case_id is null limit 1)"
    sql(
        "insert into llm_calls (run_id, case_id, message_id, purpose, model, input_tokens,"
        " output_tokens, cost_usd, latency_ms, status) values"
        f" (null, {k1}, null, 'decide', 'm', 10, 1, 0.5, 9, 'OK'),"
        f" ({run}, null, {question}, 'answer', 'm', 10, 1, 0.25, 9, 'INVALID'),"
        f" ({run}, null, null, 'answer', 'm', null, null, 0, 9, 'TIMEOUT'),"
        " (null, null, null, 'eval', 'm', 10, 1, 0.125, 9, 'OK')"
    )
    sql(
        "insert into inbox_events (run_id, n, kind, city_at, payload, payload_hash, status, last_error)"
        f" values ({run}, 900, 'MESSAGE', now(), '{{}}', 'x', 'FAILED', 'KeyError')"
    )
    sql(
        "insert into actions (case_id, type, idempotency_key, request, status, reason)"
        f" values ({k1}, 'REQUEST_FREEZE', 'test', '{{}}', 'UNKNOWN', 'BANK_TIMEOUT')"
    )


def test_the_total_is_the_sum_of_its_parts(admin: Person, sample, sql) -> None:
    add_calls_and_failures(sql)
    run = sql("select id from runs")[0][0]
    for path, in_database in (
        ("/api/admin/costs", sql("select sum(cost_usd), count(*) from llm_calls")[0]),
        (
            f"/api/admin/costs?run={run}",
            sql("select sum(cost_usd), count(*) from llm_calls where purpose <> 'eval'")[0],
        ),
    ):
        costs = admin.call("GET", path).json()
        of_cases = sum(Decimal(row["cost_usd"]) for row in costs["by_case"])
        total = Decimal(costs["total_usd"])
        assert (total, costs["calls"]) == in_database
        rest = Decimal(costs["without_case_usd"]) + Decimal(costs["shared_usd"])
        assert total == of_cases + rest
        # One call for a question, and the others for no message at all.
        assert costs["calls_without_case"] == 1
        assert costs["calls_shared"] == (1 if "run=" in path else 2)
        assert total == sum(Decimal(row["cost_usd"]) for row in costs["by_purpose"])
        assert (
            costs["calls_of_unknown_cost"]
            == sql("select count(*) from llm_calls where status = 'TIMEOUT'")[0][0]
        )
        # The list of cases and the schema's view must tell the same story.
        for row in costs["by_case"]:
            view = sql("select cost_usd from case_costs where case_id = :id", id=row["case_id"])
            assert Decimal(row["cost_usd"]) == view[0][0]


def test_failures_of_every_kind(admin: Person, sample, sql) -> None:
    add_calls_and_failures(sql)
    run = sql("select id from runs")[0][0]
    failures = admin.call("GET", f"/api/admin/failures?run={run}").json()
    found = {(row["kind"], row["what"], row["status"], row["reason"]) for row in failures}
    assert found >= {
        ("EVENT", "MESSAGE", "FAILED", "KeyError"),
        ("ACTION", "REQUEST_FREEZE", "UNKNOWN", "BANK_TIMEOUT"),
        ("MODEL_CALL", "answer", "INVALID", None),
        ("MODEL_CALL", "answer", "TIMEOUT", None),
    }
    overview = admin.call("GET", f"/api/admin/overview?run={run}").json()
    assert overview["failures"] == len(failures)


def test_overview_counts(admin: Person, sample, sql) -> None:
    overview = admin.call("GET", "/api/admin/overview").json()
    assert sum(overview["cases_by_status"].values()) == sql("select count(*) from cases")[0][0]
    assert overview["messages"] == sql("select count(*) from messages")[0][0]
    frozen = "select sum(amount) from freezes where status in ('ACTIVE', 'UNDER_REVIEW')"
    assert overview["frozen"] == sql(frozen)[0][0]


def test_overview_of_an_empty_system(admin: Person, client: TestClient) -> None:
    overview = admin.call("GET", "/api/admin/overview").json()
    assert (overview["messages"], overview["frozen"], overview["cases_by_status"]) == (0, 0, {})
    costs = admin.call("GET", "/api/admin/costs").json()
    assert (Decimal(costs["total_usd"]), costs["by_case"]) == (0, [])


def test_connection_of_each_bank(admin: Person, sample, sql) -> None:
    sql("delete from run_banks")
    sql(
        "insert into run_banks (run_id, bank_id, connected_at)"
        " select id, 'NEON', now() from runs union all select id, 'BCB', null from runs"
    )
    banks = {bank["id"]: bank for bank in admin.call("GET", "/api/admin/banks").json()}
    assert banks["NEON"]["connection"] == "CONNECTED"
    assert banks["BCB"]["connection"] == "JOINING"
    assert banks["SKY"]["connection"] == "NOT_IN_RUN"
    assert banks["NEON"]["open_cases"] >= 1
