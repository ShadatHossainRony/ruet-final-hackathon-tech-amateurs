"""Officers correct a decision, and a later, similar case learns from it."""

import pytest
from fastapi.testclient import TestClient

from tests.people import Person, approve, sign_up

WRONG = {"right_answer": "NO_FREEZE", "reason": "The account belongs to a small shop."}
FEATURES = {
    "decision": "FREEZE",
    "case_kind": "THEFT",
    "how": "CODE_SHARED",
    "account_type": "STUDENT",
    "account_age": "UNDER_90_DAYS",
    "moved_on_fast": True,
    "dealt_before": False,
}


@pytest.fixture
def officer(client: TestClient, admin: Person, sample: None):
    def of(bank: str) -> Person:
        person = sign_up(client, bank)
        approve(admin, person, bank)
        return person

    return of


def decision_in(sql, case: str) -> int:
    return sql(
        "select s.id from case_steps s join cases c on c.id = s.case_id"
        " where c.city_case_id = :case and s.kind = 'DECISION'",
        case=case,
    )[0][0]


def correct(person: Person, step: int, **change):
    return person.call("POST", f"/api/steps/{step}/corrections", json=WRONG | change)


def decision_seen_by(person: Person, sql, case: str) -> dict:
    id_ = sql("select id from cases where city_case_id = :case", case=case)[0][0]
    steps = person.call("GET", f"/api/cases/{id_}").json()["steps"]
    return next(step for step in steps if step["kind"] == "DECISION")


def reasons_found(client: TestClient, banks: list[str], **change) -> list[str]:
    """What the engine reads."""
    from app.db.session import new_session
    from app.records.corrections import find_corrections

    async def read() -> list[str]:
        async with new_session() as session:
            found = await find_corrections(session, banks, FEATURES | change)
            return [correction.reason for correction in found]

    return client.portal.call(read)


def save_use(client: TestClient, correction_id: str, step: int) -> None:
    from app.db.session import new_session
    from app.records.corrections import save_correction_use

    async def save() -> None:
        async with new_session.begin() as session:
            await save_correction_use(session, correction_id, step, "We became less sure.")
            await save_correction_use(session, correction_id, step, "A second try.")

    client.portal.call(save)


def test_correct_and_remove(client, officer, sql) -> None:
    neon = officer("NEON")
    step = decision_in(sql, "K-1")
    assert decision_seen_by(neon, sql, "K-1")["decision"] == "FREEZE"
    made = correct(neon, step)
    assert made.status_code == 201, made.text
    assert correct(neon, step).status_code == 409
    [seen] = decision_seen_by(neon, sql, "K-1")["corrections"]
    assert seen == made.json()
    assert (seen["officer"], seen["bank_id"], seen["reason"]) == (
        "Officer",
        "NEON",
        WRONG["reason"],
    )
    assert sql("select features from corrections") == [(FEATURES,)]
    assert reasons_found(client, ["BCB", "NEON"]) == [WRONG["reason"]]

    path = f"/api/corrections/{made.json()['id']}"
    assert neon.call("DELETE", path).status_code == 204
    assert neon.call("DELETE", path).status_code == 404
    assert decision_seen_by(neon, sql, "K-1")["corrections"] == []
    assert reasons_found(client, ["NEON"]) == []
    assert correct(neon, step).status_code == 201


def test_another_bank_sees_makes_and_removes_nothing(client, admin, officer, sql) -> None:
    neon, bcb, sky = officer("NEON"), officer("BCB"), officer("SKY")
    step = decision_in(sql, "K-1")
    path = f"/api/corrections/{correct(neon, step).json()['id']}"
    assert correct(sky, step).status_code == 404
    for other in (bcb, sky):
        assert other.call("DELETE", path).status_code == 404
    assert decision_seen_by(bcb, sql, "K-1")["corrections"] == []
    assert len(decision_seen_by(admin, sql, "K-1")["corrections"]) == 1
    assert reasons_found(client, ["BCB", "SKY"]) == []
    # Each bank of the case can correct it once.
    assert correct(bcb, step).status_code == 201


def test_only_approved_officers(client, admin, officer, sql) -> None:
    step = decision_in(sql, "K-1")
    waiting = sign_up(client, "NEON", "waiting@neon-bank.com")
    assert correct(waiting, step).status_code == 403
    assert correct(admin, step).status_code == 403
    neon = officer("NEON")
    path = f"/api/corrections/{correct(neon, step).json()['id']}"
    assert admin.call("DELETE", path).status_code == 403
    assert admin.call("POST", "/api/admin/banks/NEON/suspend").status_code == 200
    assert neon.call("DELETE", path).status_code == 403
    assert correct(neon, step).status_code == 403
    assert client.post(f"/api/steps/{step}/corrections", json=WRONG).status_code == 401


def test_what_can_be_corrected(officer, sql) -> None:
    neon = officer("NEON")
    step = decision_in(sql, "K-1")
    assert correct(neon, step, right_answer="FREEZE").status_code == 422
    assert correct(neon, step, right_answer="WAIT").status_code == 422
    assert correct(neon, step, reason="  ").status_code == 422
    lookup = sql("select min(id) from case_steps where kind = 'LOOKUP'")[0][0]
    assert correct(neon, lookup).status_code == 404
    assert correct(neon, 0).status_code == 404
    # A decision without features can't be compared with later ones.
    assert correct(officer("SKY"), decision_in(sql, "K-3")).status_code == 404


@pytest.mark.parametrize(
    ("change", "is_similar"),
    [
        ({}, True),
        ({"how": "IMPERSONATION", "account_type": "AGENT"}, True),
        ({"how": "IMPERSONATION", "account_type": "AGENT", "dealt_before": True}, False),
        ({"how": None, "account_type": "AGENT", "dealt_before": True}, False),
        ({"decision": "NO_FREEZE"}, True),  # it may be about either answer
        ({"case_kind": "FREEZE_COMPLAINT"}, False),
    ],
)
def test_similar_cases(client, officer, sql, change: dict, is_similar: bool) -> None:
    correct(officer("NEON"), decision_in(sql, "K-1"))
    assert bool(reasons_found(client, ["NEON"], **change)) is is_similar


def test_unknown_features_never_count_as_equal(client, officer, sql) -> None:
    unknown = '{"how": "UNCLEAR", "account_type": null, "account_age": "UNKNOWN"}'
    sql("update case_steps set features = features || cast(:unknown as jsonb)"
        " where kind = 'DECISION' and features is not null", unknown=unknown)  # fmt: skip
    correct(officer("NEON"), decision_in(sql, "K-1"))
    same = {"how": "UNCLEAR", "account_type": None, "account_age": "UNKNOWN"}
    assert reasons_found(client, ["NEON"], **same) == []


def test_a_later_case_shows_what_it_learned(client, admin, officer, sql) -> None:
    neon, ohb = officer("NEON"), officer("OHB")
    correction = correct(neon, decision_in(sql, "K-1")).json()["id"]
    save_use(client, correction, decision_in(sql, "K-2"))
    [use] = decision_seen_by(neon, sql, "K-2")["uses"]
    assert (use["effect"], use["reason"]) == ("We became less sure.", WRONG["reason"])
    assert use["source"]["city_case_id"] == "K-1"
    # The victim's bank learns that it mattered, but not what the officer of NEON wrote.
    [use] = decision_seen_by(ohb, sql, "K-2")["uses"]
    assert (use["bank_id"], use["reason"], use["source"]) == ("NEON", None, None)
    assert decision_seen_by(admin, sql, "K-2")["uses"][0]["reason"] == WRONG["reason"]

    neon.call("DELETE", f"/api/corrections/{correction}")
    assert len(decision_seen_by(neon, sql, "K-2")["uses"]) == 1  # the record stays


def test_sample_data_can_be_loaded_again_after_a_correction(client, officer, sql) -> None:
    from app.db.session import new_session
    from app.sample_data import fill

    made = correct(officer("NEON"), decision_in(sql, "K-1"))
    save_use(client, made.json()["id"], decision_in(sql, "K-2"))

    async def again() -> None:
        async with new_session.begin() as db:
            await fill(db)

    client.portal.call(again)
    assert sql("select count(*) from corrections")[0][0] == 0


def test_the_right_answer_is_the_opposite_of_the_decision(client, officer, sql) -> None:
    neon = officer("NEON")
    step = decision_in(sql, "K-1")
    sql("update case_steps set features = features || '{\"decision\": \"RELEASE\"}'"
        f" where id = {step}")  # fmt: skip
    assert correct(neon, step).status_code == 422
    assert correct(neon, step, right_answer="RELEASE").status_code == 422
    made = correct(neon, step, right_answer="REFUSE_RELEASE")
    assert (made.status_code, made.json()["right_answer"]) == (201, "REFUSE_RELEASE")
