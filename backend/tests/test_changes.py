# ruff: noqa: F811 (the fixtures of the other files)
"""Money that moves, freezes that end, rules that change, and banks that don't answer."""

from tests.test_first_case import TRANSFER, message, model, near_the_end  # noqa: F401
from tests.test_freezes import FROZEN, STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

AT = "2027-01-01T23:05:00+06:00"


def event(n: int, kind: str, **fields) -> dict:
    return {"run_id": "R-1", "n": n, "kind": kind, "at": AT, **fields}


def new_rule(*freezes: str) -> dict:
    document = {"id": "X-2", "issuer": "NEON", "title": "Freezes", "issued": "2027-01-01",
                "effective": "2027-01-01", "replaces": "X-1", "body": "Needs more.",
                "attachment": None}  # fmt: skip
    return event(60, "RULE_CHANGE", bank="NEON", withdrawn="X-1", document=document,
                 freezes_under_review=list(freezes))  # fmt: skip


def test_a_closed_case_confirms_its_freeze_under_the_new_rule(
    city, model, work, bank_rule, sql
) -> None:
    bank_rule("X-1", rule())
    city.results = {
        "ASK_CALLER": [STATEMENT],
        "REQUEST_FREEZE": [FROZEN],
        "CONFIRM_FREEZE": [{"status": "ACCEPTED"}],
    }
    work(joined(), STARTED, message())
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]
    bank_rule("X-2", rule(needs=["TRACE", "STATEMENT"]))
    work(new_rule("FZ-1"))
    [request] = city.requests("CONFIRM_FREEZE")
    assert request["basis"] == "X-2" and set(request["evidence"]) == {"TX-1", "ST-1"}
    assert sql("select status, basis from freezes") == [("ACTIVE", "X-2")]
    assert sql("select count(*) from case_steps where kind = 'RULE_CHANGE'") == [(1,)]
    assert len(city.closed) == 1


def test_a_freeze_that_ended_is_asked_for_again(city, model, work, bank_rule, sql) -> None:
    confirm = ["TRACE", ("POLICE_REPORT", 1_000)]
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=confirm, asking_again="RENEWS"))
    temporary = FROZEN | {"kind": "TEMPORARY"}
    city.results = {"REQUEST_FREEZE": [temporary, temporary | {"freeze_id": "FZ-2"}]}
    work(joined(), STARTED, message())
    work(event(61, "FREEZE_LAPSED", freeze_id="FZ-1", account_id="NB-2000", amount=20_400))
    assert sql("select freeze_id, status from freezes order by 1") == [
        ("FZ-1", "LAPSED"), ("FZ-2", "ACTIVE")
    ]  # fmt: skip


def test_money_that_moves_on_is_followed(city, model, work, bank_rule, sql) -> None:
    work(joined(), STARTED, message())  # no rule yet, so nothing is frozen
    city.accounts["NB-3000"] = city.accounts["NB-2000"] | {"account_id": "NB-3000"}
    city.accounts["NB-2000"]["balance"] = 100
    city.transfers = [TRANSFER, TRANSFER | {
        "ref": "TX-2", "at": AT, "from_account": "NB-2000", "to_account": "NB-3000",
        "from_bank": "NEON"}]  # fmt: skip
    bank_rule("X-1", rule())
    work(event(62, "TRANSFER_SEEN", action_id="A-1", account_id="NB-2000", transfer={}))
    [request] = city.requests("REQUEST_FREEZE")
    assert (request["account_id"], request["evidence"]) == ("NB-3000", ["TX-2"])


def test_a_seen_transfer_wakes_only_cases_with_money_there(city, model, work) -> None:
    work(joined(), STARTED, message())
    work(event(62, "TRANSFER_SEEN", action_id="A-1", account_id="BC-7", transfer={}))


def test_a_lost_confirmation_is_looked_up_at_the_freeze(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=["TRACE"]))
    city.results = {"REQUEST_FREEZE": [FROZEN | {"kind": "TEMPORARY"}]}
    city.lost = ["CONFIRM_FREEZE"]
    work(joined(), STARTED, message())
    assert len(city.requests("CONFIRM_FREEZE")) == 1  # the freeze already lasts
    assert sql("select kind from freezes") == [("PERMANENT",)]
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_crash_while_sending_asks_the_bank_first(city, model, work, bank_rule, sql) -> None:
    """The bank has the freeze, but we stopped before we could save its answer."""
    bank_rule("X-1", rule())
    work(joined(), STARTED, message())
    sql("update actions set status = 'UNKNOWN', city_action_id = null, ready_at = null "
        "where type = 'REQUEST_FREEZE'")  # fmt: skip
    city.results = {"LIST_REQUESTS": [{"requests": [
        {"sent_at": AT, "account_id": "NB-2000", "amount": 20_400, "basis": "X-1",
         "status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "PERMANENT"}]}]}  # fmt: skip
    work()
    assert len(city.requests("REQUEST_FREEZE")) == 1
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_second_report_of_a_closed_theft_is_a_duplicate(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message(6))
    work(message(7, at="2027-01-01T23:10:00+06:00"))
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED", "DUPLICATE"]
    assert len(city.requests("REQUEST_FREEZE")) == 1
