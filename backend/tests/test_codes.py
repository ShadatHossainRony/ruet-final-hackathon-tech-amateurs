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
