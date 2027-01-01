import json

import pytest

from app.records.codes import hide_code, says_code

SENT = {"phone": "01XXX-110234", "code": "569847"}


@pytest.mark.parametrize(
    "answer",
    ["569847", "code ta holo 569847.", "569-847", "569 847", "কোড ৫৬৯৮৪৭", "11:30 e 569847 asche"],
)
def test_the_right_code_is_recognised(answer: str) -> None:
    assert says_code(answer, hide_code(SENT)["code_proof"])


@pytest.mark.parametrize("answer", ["", "no code came", "569848", "1569847", "56984", "5698470"])
def test_another_code_is_not(answer: str) -> None:
    assert not says_code(answer, hide_code(SENT)["code_proof"])


def test_neither_code_nor_phone_is_saved(client, sql) -> None:
    event = {"run_id": "R-1", "n": 9, "kind": "ACTION_RESULT", "action_id": "A-1",
             "at": "2027-01-01T23:10:00+06:00", "result": SENT}  # fmt: skip
    headers = {"Authorization": "Bearer city-key"}
    assert client.post("/events", json=event, headers=headers).json() == {"status": "saved"}
    # The city sends it again, and we still recognise it.
    assert client.post("/events", json=event, headers=headers).json() == {"status": "known"}
    payload = sql("select payload::text from inbox_events")[0][0]
    assert "569847" not in payload
    assert "110234" not in payload
    assert "code_proof" in payload


def test_other_results_stay_as_they_are() -> None:
    result = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "TEMPORARY"}
    assert hide_code(result) == result


def test_the_callers_answer_is_hidden_once_it_was_compared(client, sql) -> None:
    from tests.test_loop import PretendedCity, work

    run_id = sql(
        "insert into runs (source_id, city_run_id) values (:source, 'R-1') returning id",
        source=_source_id(),
    )[0][0]
    case_id = sql(
        "insert into cases (run_id, kind, opened_at) values (:run, 'FREEZE_COMPLAINT', now())"
        " returning id",
        run=run_id,
    )[0][0]
    sql(
        "insert into messages (run_id, message_id, case_id, bank_id, customer_id, customer_name,"
        " customer_accounts, body, city_at)"
        " values (:run, 'MSG-1', :case, 'BCB', 'C-1', 'Test', '{}', 'help', now())",
        run=run_id, case=case_id,
    )  # fmt: skip
    for action, type_, request, result in (
        ("A-1", "SEND_CODE", "{}", json.dumps(hide_code(SENT))),
        ("A-2", "ASK_CALLER", '{"info": "ONE_TIME_CODE"}', None),
    ):
        sql(
            "insert into actions (case_id, city_action_id, type, idempotency_key, request, result,"
            " status) values (:case, :id, :type, :id, cast(:request as jsonb),"
            " cast(:result as jsonb), :status)",
            case=case_id, id=action, type=type_, request=request, result=result,
            status="DONE" if result else "STARTED",
        )  # fmt: skip
    at = "2027-01-01T23:10:00+06:00"
    answer = {"evidence_id": "ST-1", "text": "code ta 569847", "attachments": []}
    events = [
        {"run_id": "R-1", "n": 1, "kind": "ACTION_RESULT", "at": at, "action_id": "A-2",
         "result": {"status": "AVAILABLE", **answer}},
        {"run_id": "R-1", "n": 2, "kind": "CALLER_UPDATE", "at": at, "message_id": "MSG-1",
         "info": "ONE_TIME_CODE", **answer, "evidence_id": "ST-2"},
    ]  # fmt: skip
    work(PretendedCity(), *events)
    assert sql("select status from inbox_events") == [("DONE",)] * 2
    assert sql("select body from evidence") == [("The right code",)] * 2
    assert "569847" not in str(sql("select payload::text from inbox_events"))
    work(PretendedCity(), *events)  # both are still known
    assert sql("select count(*) from inbox_events") == [(2,)]


def _source_id() -> str:
    from app.events.inbox import source_id

    return source_id()
