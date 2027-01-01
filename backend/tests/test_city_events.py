# ruff: noqa: F811 (the fixtures of the other files)
"""What the city tells us by itself: moved money, ended freezes and changed rules."""

from tests.test_first_case import TRANSFER, message, model  # noqa: F401
from tests.test_freezes import FROZEN, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

TEMPORARY = FROZEN | {"kind": "TEMPORARY"}


def event(n: int, kind: str, **payload) -> dict:
    return {"run_id": "R-1", "n": n, "kind": kind, "at": "2027-01-01T23:05:00+06:00", **payload}


def lapsed(n: int = 20) -> dict:
    return event(n, "FREEZE_LAPSED", freeze_id="FZ-1", account_id="NB-2000", amount=20_400)


def rule_changed(n: int = 20) -> dict:
    return event(
        n, "RULE_CHANGE", bank="NEON", withdrawn="X-1", freezes_under_review=["FZ-1"],
        document={"id": "X-2", "issuer": "NEON", "title": "New rule", "issued": "2027-01-01",
                  "effective": "2027-01-01", "replaces": "X-1", "body": "...", "attachment": None},
    )  # fmt: skip


def test_an_ended_freeze_is_recorded_and_asked_again(city, model, work, bank_rule, sql) -> None:
    confirm = ["TRACE", ("POLICE_REPORT", 1_000)]
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=confirm))
    city.results = {"REQUEST_FREEZE": [TEMPORARY]}
    work(joined(), STARTED, message())
    city.results = {"REQUEST_FREEZE": [TEMPORARY | {"freeze_id": "FZ-2"}]}
    work(lapsed(), lapsed(21))
    assert sql("select freeze_id, status from freezes order by freeze_id") == [
        ("FZ-1", "LAPSED"), ("FZ-2", "ACTIVE")]  # fmt: skip
    assert len(city.requests("REQUEST_FREEZE")) == 2
    assert sql("select count(*) from case_steps where title like '%ended%'") == [(1,)]


def test_moved_money_wakes_the_case(city, model, work, sql) -> None:
    from app.engine.context import RunContext

    work(joined(), STARTED, message())
    woken = []
    original = RunContext.wake
    RunContext.wake = lambda run, id_: woken.append(str(id_)) or original(run, id_)
    try:
        work(event(20, "TRANSFER_SEEN", action_id="A-1", account_id="NB-2000", transfer=TRANSFER))
        work(event(21, "TRANSFER_SEEN", action_id="A-1", account_id="OH-1", transfer=TRANSFER))
    finally:
        RunContext.wake = original
    assert woken == [sql("select id::text from cases")[0][0]]


def test_a_new_rule_is_met_even_after_the_case_was_closed(
    city, model, work, bank_rule, sql
) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    assert sql("select status from cases") == [("CLOSED",)]
    bank_rule("X-2", rule())
    city.results = {"CONFIRM_FREEZE": [{"status": "ACCEPTED"}]}
    work(rule_changed())
    assert [(r["freeze_id"], r["basis"]) for r in city.requests("CONFIRM_FREEZE")] == [
        ("FZ-1", "X-2")]  # fmt: skip
    assert sql("select status, kind, basis from freezes") == [("ACTIVE", "PERMANENT", "X-2")]
    assert sql("select status from cases") == [("CLOSED",)] and len(city.closed) == 1
    assert sql("select count(*) from case_steps where kind = 'RULE_CHANGE'") == [(1,)]


def test_an_approval_that_the_new_rule_wants_is_asked_for(
    city, model, work, bank_rule, sql
) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    bank_rule("X-2", rule(needs=["TRACE", "APPROVAL"]))
    approval = {"status": "APPROVED", "evidence_id": "AP-1", "account_id": "NB-2000",
                "amount": 20_400}  # fmt: skip
    city.results = {"ESCALATE": [approval], "CONFIRM_FREEZE": [{"status": "ACCEPTED"}]}
    work(rule_changed(), rounds=6)
    assert len(city.requests("ESCALATE")) == 1
    assert [sorted(r["evidence"]) for r in city.requests("CONFIRM_FREEZE")] == [["AP-1", "TX-1"]]
