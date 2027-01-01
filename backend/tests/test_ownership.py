# ruff: noqa: F811 (the fixtures of the other files)
"""Who may have what: releases, strangers, relatives and questions."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_first_case import QUESTION, THEFT, TRANSFER, message, model  # noqa: F401
from tests.test_freezes import STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

COMPLAINT = THEFT | {"intent": "FREEZE_COMPLAINT", "story": "UNCLEAR"}
RELEASED = {"status": "ACCEPTED"}
HELD = {"freeze_id": "FZ-9", "account_id": "BC-1000", "amount": 8_000, "kind": "PERMANENT",
        "basis": "OLD", "status": "ACTIVE"}  # fmt: skip


def paid(ref: str, at: str, amount: int = 8_000, payer: str = "OH-77", to: str = "BC-1000") -> dict:
    return TRANSFER | {"ref": ref, "at": f"{at}T10:00:00+06:00", "amount": amount,
                       "from_account": payer, "to_account": to}  # fmt: skip


REGULAR = [paid("TX-11", "2026-10-31"), paid("TX-12", "2026-11-30"), paid("TX-13", "2026-12-31")]


@pytest.fixture
def complaint(city, model, monkeypatch):
    """A customer whose money is frozen. The release rule wants a check and a statement."""
    from app.documents import freeze_check
    from app.documents.freeze_rules import BankRules

    rules = BankRules.model_validate(
        {"freezes": [rule() | {"basis": "X-1"}], "channels": [],
         "release": {"document": "X-1", "needs": [{"evidence": "ACCOUNT_CHECK", "above": 0},
                                                  {"evidence": "STATEMENT", "above": 0}]}}
    )  # fmt: skip

    async def rules_of(run_id, bank_id, at):
        return rules

    monkeypatch.setattr(freeze_check, "rules_of", rules_of)
    model.claims = COMPLAINT
    model.verdict = {"verdict": "SUPPORTED", "reason": "It fits."}
    city.accounts["BC-1000"] = {
        "account_id": "BC-1000", "bank": "BCB", "view": "FULL", "type": "PERSONAL",
        "opened": "2022-01-01", "monthly": [], "balance": 9_000, "freezes": [HELD],
    }  # fmt: skip
    city.transfers = list(REGULAR)
    city.results = {"ASK_CALLER": [STATEMENT] * 3, "RELEASE_FREEZE": [RELEASED]}
    return message(transfer_ref=None)


def test_a_regular_income_is_released(city, complaint, work, sql) -> None:
    work(joined(), STARTED, complaint)
    [request] = city.requests("RELEASE_FREEZE")
    assert request["freeze_id"] == "FZ-9" and set(request["evidence"]) == {"BC-1000", "ST-1"}
    assert [closed["outcome"] for closed in city.closed] == ["RELEASED"]
    assert sql("select status from freezes") == [("RELEASED",)]


def test_a_first_payment_from_a_stranger_stays_frozen(city, complaint, work) -> None:
    city.transfers = [paid("TX-13", "2026-12-31")]
    work(joined(), STARTED, complaint)
    assert city.requests("RELEASE_FREEZE") == []
    assert [closed["outcome"] for closed in city.closed] == ["RELEASE_REFUSED"]


def test_an_explanation_that_the_records_contradict_is_refused(
    city, complaint, model, work
) -> None:
    model.verdict = {"verdict": "CONTRADICTED", "reason": "It doesn't fit."}
    work(joined(), STARTED, complaint)
    assert city.requests("RELEASE_FREEZE") == []


def test_money_that_somebody_reported_as_stolen_stays_frozen(
    city, complaint, model, work, monkeypatch
) -> None:
    other = {"id": "C-2", "name": "Victim", "accounts": ["OH-77"]}
    theft = message(7, transfer_ref="TX-13", customer=other, text="stolen from me")
    from app.llm import client

    original = model.complete

    async def complete(request):
        model.claims = THEFT if "stolen from me" in request.user else COMPLAINT
        return await original(request)

    monkeypatch.setattr(client, "complete", complete)
    work(joined(), STARTED, theft, rounds=2)
    work(complaint, rounds=6)
    assert city.requests("RELEASE_FREEZE") == []
    assert "RELEASE_REFUSED" in [closed["outcome"] for closed in city.closed]


def test_an_unsure_comparison_gets_a_second_look(city, complaint, model, work) -> None:
    model.verdict = {"verdict": "UNCLEAR", "reason": "Hard to say."}
    work(joined(), STARTED, complaint)
    assert [r.strong for r in model.asked if r.purpose == "decide"] == [False, True]


def test_a_stranger_gets_no_release(city, complaint, model, work) -> None:
    model.claims = COMPLAINT | {"about": "SOMEONE_ELSES_ACCOUNT"}
    work(joined(), STARTED, complaint)
    assert city.requests("RELEASE_FREEZE") == [] == city.requests("SEND_CODE")
    assert "8,000" not in str(city.closed)


@pytest.mark.parametrize(
    ("code", "activity", "outcome"),
    [
        ("my code is 569847", "I got 8,000 on the 31st", "RELEASED"),
        ("569848", "I got 8,000 on the 31st", "RELEASE_REFUSED"),
        ("569847", "I don't remember", "RELEASE_REFUSED"),
    ],
)
def test_somebody_else_has_to_prove_the_account_is_theirs(
    city, complaint, model, work, sql, code, activity, outcome
) -> None:
    model.claims = COMPLAINT | {"account_ids": ["BC-1000"]}
    answers = [STATEMENT | {"evidence_id": f"ST-{n}", "text": text}
               for n, text in enumerate([code, activity, "my income"])]  # fmt: skip
    city.results = {
        "SEND_CODE": [{"phone": "01XXX-110234", "code": "569847"}],
        "ASK_CALLER": answers,
        "RELEASE_FREEZE": [RELEASED],
    }
    signed_in_elsewhere = {"id": "C-5", "name": "Somebody", "accounts": ["BC-5555"]}
    work(joined(), STARTED, complaint | {"customer": signed_in_elsewhere}, rounds=8)
    assert [closed["outcome"] for closed in city.closed] == [outcome]
    ours = str(sql("select body from evidence")) + str(sql("select detail from case_steps"))
    assert "569847" not in ours


NOW = datetime(2027, 1, 1, 17, tzinfo=UTC)


@pytest.mark.parametrize(
    ("right", "facts", "sim_days", "proven"),
    [(True, 1, None, True), (True, 0, None, False), (False, 5, None, False),
     (True, 1, 1, False), (False, 2, 1, True), (True, 1, 5, True)],
)  # fmt: skip
def test_a_new_sim_makes_the_code_worthless(right, facts, sim_days, proven) -> None:
    from app.engine.complaints import is_proven

    changed = NOW - timedelta(days=sim_days) if sim_days else None
    assert proven == is_proven(code_is_right=right, facts_known=facts, sim_changed=changed, now=NOW)


def test_a_relative_reports_the_same_theft_as_the_owner(
    city, model, work, monkeypatch, bank_rule
) -> None:
    from app.llm import client

    original = model.complete

    async def complete(request):
        model.claims = THEFT
        if "my mother" in request.user:
            model.claims = THEFT | {"about": "SOMEONE_ELSES_ACCOUNT", "amount_taka": 20_400}
        return await original(request)

    monkeypatch.setattr(client, "complete", complete)
    son = {"id": "C-3", "name": "The Son", "accounts": ["DW-1"]}
    text = "20400 was stolen from my mother, Test Person"
    work(joined(), STARTED, message(6), message(7, transfer_ref=None, customer=son, text=text))
    assert [closed["outcome"] for closed in city.closed] == ["DUPLICATE"]
    told = city.closed[0]["message_to_caller"]
    assert "received your report" in told and "20,400" not in told


def test_the_balance_is_told_only_to_the_owner(city, complaint, model, work) -> None:
    model.claims = QUESTION | {"about": "OWN_ACCOUNT"}
    model.reply = "Your balance is 9,000 Tk."
    work(joined(), STARTED, complaint)
    assert city.replies == [("MSG-6", "Your balance is 9,000 Tk.")]
    facts = next(request.user for request in model.asked if request.purpose == "write_reply")
    assert "9,000 Tk" in facts and "OH-77" not in facts  # nor who the others are


def test_a_bank_question_is_answered_from_a_notice(city, model, work, sql) -> None:
    sql("insert into users (email, name, password_hash, role, status) values "
        "('o@x.com', 'O', 'x', 'ADMIN', 'APPROVED')")  # fmt: skip
    sql("insert into notices (bank_id, title, body, created_by) select 'BCB', 'Hours', "
        "'Closed on 3 January.', id from users")  # fmt: skip
    model.claims = QUESTION
    model.reply = "We are closed on 3 January."
    work(joined(), STARTED, message(transfer_ref=None))
    assert city.replies == [("MSG-6", "We are closed on 3 January.")]
    assert sql("select array_length(reply_sources, 1) from messages") == [(1,)]


def test_a_statement_is_read_together_with_the_first_message(city, model, work, sql) -> None:
    city.results = {"ASK_CALLER": [STATEMENT]}
    work(joined(), STARTED, message(text="A fake supplier wrote to me"))
    last = [request for request in model.asked if request.purpose == "triage"][-1]
    assert "A fake supplier wrote to me" in last.user and "they called" in last.user
