# ruff: noqa: F811 (the fixtures of the other files)
"""Who may have what: releases, strangers, relatives and questions."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_first_case import THEFT, TRANSFER, message, model  # noqa: F401
from tests.test_freezes import STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

COMPLAINT = THEFT | {"intent": "FREEZE_COMPLAINT", "story": "UNCLEAR"}
RELEASED = {"status": "ACCEPTED"}
SILENT = {"status": "NO_ANSWER"}
HELD = {"freeze_id": "FZ-9", "account_id": "BC-1000", "amount": 8_000, "kind": "PERMANENT",
        "basis": "OLD", "status": "ACTIVE"}  # fmt: skip


def paid(ref: str, at: str, amount: int = 8_000, payer: str = "OH-77", to: str = "BC-1000") -> dict:
    return TRANSFER | {"ref": ref, "at": f"{at}T10:00:00+06:00", "amount": amount,
                       "from_account": payer, "to_account": to}  # fmt: skip


REGULAR = [paid("TX-11", "2026-10-31"), paid("TX-12", "2026-11-30"), paid("TX-13", "2026-12-31")]


@pytest.fixture
def release_needs() -> list[str]:
    return ["ACCOUNT_CHECK", "STATEMENT"]


@pytest.fixture
def complaint(city, model, release_needs, monkeypatch):
    """A customer whose money is frozen, and a bank that says what a release needs."""
    from app.documents import freeze_check
    from app.documents.freeze_rules import BankRules

    async def rules_of(run_id, bank_id, at):
        needs = [{"evidence": evidence, "above": 0} for evidence in release_needs]
        return BankRules.model_validate(
            {"freezes": [rule() | {"basis": "X-1"}], "channels": [],
             "release": {"document": "X-1", "needs": needs}}
        )  # fmt: skip

    monkeypatch.setattr(freeze_check, "rules_of", rules_of)
    model.claims = COMPLAINT
    model.verdict = {"verdict": "SUPPORTED", "reason": "It fits."}
    city.accounts["BC-1000"] = {
        "account_id": "BC-1000", "bank": "BCB", "view": "FULL", "type": "PERSONAL",
        "opened": "2022-01-01", "monthly": [], "balance": 9_000, "freezes": [dict(HELD)],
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


@pytest.mark.parametrize(
    ("verdict", "answer", "outcome"),
    [("UNCLEAR", STATEMENT, "RELEASED"), ("UNCLEAR", SILENT, "RELEASE_REFUSED"),
     ("SUPPORTED", SILENT, "RELEASED"), ("CONTRADICTED", SILENT, "RELEASE_REFUSED")],
)  # fmt: skip
def test_without_an_answer_only_clear_records_are_enough(
    city, complaint, model, work, release_needs, verdict, answer, outcome
) -> None:
    release_needs[:] = ["ACCOUNT_CHECK"]
    model.verdict = {"verdict": verdict, "reason": "Because."}
    city.results["ASK_CALLER"] = [answer] * 3
    work(joined(), STARTED, complaint, rounds=8)
    assert [closed["outcome"] for closed in city.closed] == [outcome]


def test_a_bank_that_wants_a_statement_keeps_the_money_without_one(city, complaint, work) -> None:
    city.results["ASK_CALLER"] = [SILENT] * 3
    work(joined(), STARTED, complaint, rounds=8)
    assert city.requests("RELEASE_FREEZE") == []
    assert [closed["outcome"] for closed in city.closed] == ["RELEASE_REFUSED"]


def test_when_the_model_is_down_we_try_again_later(city, complaint, model, work) -> None:
    good, model.verdict = model.verdict, None
    work(joined(), STARTED, complaint)
    assert city.closed == [] and city.requests("RELEASE_FREEZE") == []
    model.verdict = good
    work()
    assert [closed["outcome"] for closed in city.closed] == ["RELEASED"]


def test_we_wait_for_an_answer_that_was_promised(city, complaint, work) -> None:
    city.results["ASK_CALLER"] = [{"status": "LATER", "text": "I look for it"}]
    work(joined(), STARTED, complaint)
    assert city.closed == [] and city.requests("RELEASE_FREEZE") == []
    assert len(city.requests("ASK_CALLER")) == 1


def test_a_report_that_we_did_not_believe_keeps_nothing_frozen(
    city, complaint, model, work, sql
) -> None:
    work(joined(), STARTED, complaint, rounds=1)
    sql("insert into cases (run_id, kind, opened_at) select id, 'THEFT', now() from runs")
    sql("insert into case_transfers (case_id, ref, from_account, from_bank, to_account, to_bank,"
        " amount, stolen, city_at) select id, 'TX-13', 'OH-77', 'OHB', 'BC-1000', 'BCB', 8000, 8000, now()"
        " from cases where kind = 'THEFT'")  # fmt: skip
    sql("insert into case_steps (case_id, kind, title, city_at, detail) select id, 'DECISION',"
        " 'Do not freeze', now(), '{\"decision\": \"NO_FREEZE\", \"points\": -2}' from cases"
        " where kind = 'THEFT'")  # fmt: skip
    work(rounds=6)
    assert len(city.requests("RELEASE_FREEZE")) == 1


def test_the_freeze_that_the_caller_means_and_its_bank(city, complaint, model, work, sql) -> None:
    other = HELD | {"freeze_id": "FZ-8", "amount": 50_000}
    city.accounts["BC-1000"]["freezes"] = [other, dict(HELD)]
    model.claims = COMPLAINT | {"amount_taka": 8_000}
    work(joined(), STARTED, complaint)
    assert [request["freeze_id"] for request in city.requests("RELEASE_FREEZE")] == ["FZ-9"]
    assert ("BCB", "HOLDER") in sql("select bank_id, role from case_banks")


def test_an_officer_can_correct_a_release(city, complaint, work, sql) -> None:
    work(joined(), STARTED, complaint)
    sql("insert into users (email, name, password_hash, role, bank_id, status) values"
        " ('o@example.test', 'Officer', 'x', 'OFFICER', 'BCB', 'APPROVED')")  # fmt: skip
    sql("insert into corrections (step_id, bank_id, created_by, right_answer, reason, features)"
        " select s.id, 'BCB', u.id, 'REFUSE_RELEASE', 'This payer was a fraud', s.features"
        " from case_steps s, users u where s.kind = 'DECISION'")  # fmt: skip
    frozen = HELD | {"freeze_id": "FZ-10", "account_id": "BC-1001"}
    account = {"account_id": "BC-1001", "freezes": [frozen]}
    city.accounts["BC-1001"] = city.accounts["BC-1000"] | account
    city.transfers += [paid(f"TX-2{n}", f"2026-{day}", to="BC-1001")
                       for n, day in enumerate(["10-31", "11-30", "12-31"])]  # fmt: skip
    other = {"id": "C-2", "name": "Another", "accounts": ["BC-1001"]}
    work(message(7, transfer_ref=None, customer=other))
    [(reason, effect)] = sql(
        "select s.reason, u.effect from correction_uses u join case_steps s on s.id = u.step_id"
    )
    assert "-3 points" in effect and "officer of BCB" in reason


def test_the_comparison_sees_what_the_bank_calls_usual(city, complaint, model, work, sql) -> None:
    sql("insert into documents (document_id, issuer, title, issued, effective, body,"
        " extraction_method, content_hash) values"
        " ('X-7', 'BCB', 'Limits', '2026-01-01', '2026-01-01',"
        "  'The usual monthly total for a student account is 60,000 Tk', 'ORIGINAL', 'a'),"
        " ('X-8', 'NEON', 'Limits', '2026-01-01', '2026-01-01',"
        "  'The usual monthly total for a student account is 10,000 Tk', 'ORIGINAL', 'b')")  # fmt: skip
    work(joined(), STARTED, complaint)
    [request] = [request for request in model.asked if request.purpose == "decide"]
    assert "60,000 Tk" in request.user and "10,000 Tk" not in request.user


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
    city.accounts["BC-5555"] = city.accounts["BC-1000"] | {"account_id": "BC-5555", "freezes": []}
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


def test_a_statement_is_read_together_with_the_first_message(city, model, work, sql) -> None:
    city.results = {"ASK_CALLER": [STATEMENT]}
    work(joined(), STARTED, message(text="A fake supplier wrote to me"))
    last = [request for request in model.asked if request.purpose == "triage"][-1]
    assert "A fake supplier wrote to me" in last.user and "they called" in last.user
