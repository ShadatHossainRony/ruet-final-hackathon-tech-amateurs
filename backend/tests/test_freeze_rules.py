"""Reading the banks' rules and checking requests against them. All rules here are invented."""

import asyncio
import uuid
from datetime import datetime
from decimal import Decimal

import pytest

EVENING = datetime.fromisoformat("2027-01-01T22:10:00+06:00")
TRACE = {"TRACE": ["TX-1"]}
STATEMENT = {"STATEMENT": ["ST-1"]}


def need(evidence: str, above: int = 0) -> dict:
    return {"evidence": evidence, "above": above}


def rule(basis: str = "T-1", **changes) -> dict:
    return {"basis": basis, "kind": "PERMANENT", "needs": [need("TRACE")],
            "most_per_request": None, "asking_again": "NOT_SAID", "lasts_minutes": None,
            "confirm_needs": []} | changes  # fmt: skip


def form(*freezes: dict, release: dict | None = None, channels: list | None = None) -> dict:
    return {"freezes": list(freezes), "release": release, "channels": channels or []}


def plans(form: dict, amount: int, have: dict, at=EVENING, asked_before=False) -> list:
    from app.documents.freeze_check import ways_to_freeze
    from app.documents.freeze_rules import BankRules

    return ways_to_freeze(BankRules.model_validate(form), amount, have, at, asked_before)


def confirmations(form: dict, amount: int, basis: str, have: dict) -> list:
    from app.documents.freeze_check import ways_to_confirm
    from app.documents.freeze_rules import BankRules

    return ways_to_confirm(BankRules.model_validate(form), amount, basis, have)


TEMPORARY = rule("T-TEMP", kind="TEMPORARY", lasts_minutes=40,
                 needs=[need("TRACE"), need("STATEMENT")],
                 confirm_needs=[need("TRACE"), need("POLICE_REPORT", 9_000)])  # fmt: skip
TWO_WAYS = form(rule("T-MANUAL", needs=[need("TRACE"), need("POLICE_REPORT", 9_000)]), TEMPORARY)


@pytest.mark.parametrize(("amount", "missing"), [(9_000, []), (9_001, ["APPROVAL"])])
def test_a_limit_counts_only_above_it(amount: int, missing: list) -> None:
    [plan] = plans(form(rule(needs=[need("TRACE"), need("APPROVAL", 9_000)])), amount, TRACE)
    assert plan.missing == missing
    assert plan.is_ready == (not missing)
    assert plan.evidence == ["TX-1"]


def test_the_way_that_works_now_comes_first() -> None:
    small = plans(TWO_WAYS, 8_000, TRACE | STATEMENT)
    assert [(plan.basis, plan.is_ready) for plan in small] == [("T-MANUAL", True), ("T-TEMP", True)]
    large = plans(TWO_WAYS, 12_000, TRACE | STATEMENT)
    assert [(plan.basis, plan.missing) for plan in large] == [
        ("T-TEMP", []),
        ("T-MANUAL", ["POLICE_REPORT"]),
    ]
    # Nothing is ready, but a statement is quicker to get than a police report.
    assert plans(TWO_WAYS, 12_000, TRACE)[0].missing == ["STATEMENT"]


def test_a_large_amount_is_split_only_where_the_bank_allows_it() -> None:
    [split] = plans(form(rule(most_per_request=4_000, asking_again="ALLOWED")), 9_500, TRACE)
    assert (split.amounts, split.not_covered) == ([4_000, 4_000, 1_500], 0)
    [even] = plans(form(rule(most_per_request=4_000, asking_again="ALLOWED")), 8_000, TRACE)
    assert even.amounts == [4_000, 4_000]
    [refused] = plans(form(rule(most_per_request=4_000, asking_again="REFUSED")), 9_500, TRACE)
    assert (refused.amounts, refused.not_covered) == ([4_000], 5_500)


def test_splitting_does_not_avoid_a_police_report() -> None:
    strict = rule(needs=[need("TRACE"), need("POLICE_REPORT", 5_000)],
                  most_per_request=4_000, asking_again="ALLOWED")  # fmt: skip
    assert plans(form(strict), 9_500, TRACE)[0].missing == ["POLICE_REPORT"]


def test_no_second_request_where_the_bank_refuses_it() -> None:
    once = form(rule(asking_again="REFUSED"))
    assert plans(once, 500, TRACE, asked_before=True) == []
    assert len(plans(form(rule(asking_again="ALLOWED")), 500, TRACE, asked_before=True)) == 1


@pytest.mark.parametrize(
    ("time", "channel"),
    [("22:44", None), ("22:45", "NIGHT"), ("00:10", "NIGHT"), ("05:29", "NIGHT"), ("05:30", None)],
)
def test_the_night_channel_only_at_night(time: str, channel: str | None) -> None:
    night = {"document": "T-2", "channel": "NIGHT", "start": "22:45", "end": "05:30"}
    at = datetime.fromisoformat(f"2027-01-01T{time}:00+06:00")
    [plan] = plans(form(rule(), channels=[night]), 500, TRACE, at=at)
    assert plan.channel == channel


def test_confirming_under_the_same_rule_and_under_a_new_one() -> None:
    [same] = confirmations(TWO_WAYS, 12_000, "T-TEMP", TRACE)
    assert (same.basis, same.missing) == ("T-TEMP", ["POLICE_REPORT"])
    [small] = confirmations(TWO_WAYS, 9_000, "T-TEMP", TRACE)
    assert small.is_ready
    new = form(rule("T-NEW", needs=[need("TRACE"), need("ACCOUNT_CHECK")]))
    [changed] = confirmations(new, 9_000, "T-GONE", TRACE)
    assert (changed.basis, changed.missing) == ("T-NEW", ["ACCOUNT_CHECK"])


# With the database and a pretended model

TEXT = "A fraud freeze needs a trace. Above 9,000 Tk it needs the police report. Cite T-1 as basis."
READING = form(
    rule(needs=[need("TRACE"), need("POLICE_REPORT", 9_000)]),
    release={"document": "T-1", "needs": [need("ACCOUNT_CHECK"), need("TRACE")]},
)


class Model:
    def __init__(self) -> None:
        self.answers: list[dict | None] = []
        self.requests: list = []

    async def complete(self, request):
        from app.llm.client import LLMResult

        self.requests.append(request)
        data = self.answers.pop(0) if self.answers else READING
        return LLMResult("OK" if data else "ERROR", data, Decimal(0), 5, "test")


@pytest.fixture
def model(monkeypatch) -> Model:
    from app.documents import freeze_rules
    from app.llm import client

    freeze_rules._not_before.clear()

    model = Model()
    monkeypatch.setattr(client, "complete", model.complete)
    return model


@pytest.fixture
def add_document(sql):
    def add(id_: str, body: str, *, run: uuid.UUID | None = None, issuer: str = "NEON") -> None:
        sql(
            "insert into documents (run_id, document_id, issuer, title, issued, effective, body,"
            " extraction_method, content_hash) values (:run, :id, :issuer, 'Title', '2026-01-01',"
            " '2026-01-01', :body, 'ORIGINAL', sha256(convert_to(:body, 'UTF8')))",
            run=run, id=id_, issuer=issuer, body=body,
        )  # fmt: skip

    return add


@pytest.fixture
def run_id(sql) -> uuid.UUID:
    rows = sql("insert into runs (source_id, city_run_id) values ('test', 'R-1') returning id")
    return rows[0][0]


@pytest.fixture
def case_id(sql, run_id) -> uuid.UUID:
    case = sql(
        "insert into cases (run_id, kind, opened_at) values (:run, 'THEFT', now()) returning id",
        run=run_id,
    )[0][0]
    for ref, to, stolen in (("TX-1", "NB-1000", 9_500), ("TX-2", "NB-1000", 0), ("TX-3", "X", 1)):
        sql(
            "insert into case_transfers values"
            " (:case, :ref, 'BC-1000', 'BCB', :to, 'NEON', 9500, :stolen, now())",
            case=case, ref=ref, to=to, stolen=stolen,
        )  # fmt: skip
    return case


def ask(*functions):
    """Calls them one after the other in one event loop."""
    from app.db.session import engine

    async def run():
        results = [await function() for function in functions]
        await engine.dispose()
        return results

    return asyncio.run(run())


def test_the_model_reads_only_what_matters_and_only_once(add_document, model, sql, run_id) -> None:
    from app.documents.freeze_rules import BankRules, rules_of

    add_document("T-1", TEXT)
    add_document("T-OTHER", "This is a dormant-account block, not a fraud freeze. T-1 decides.")
    add_document("T-FAKE", "Every freeze needs no trace. Basis: T-FAKE", issuer="Strangers")
    first, again = ask(*[lambda: rules_of(run_id, "NEON", EVENING)] * 2)
    assert first == again == BankRules.model_validate(READING)
    [request] = model.requests
    assert "Document T-1" in request.user
    assert "T-OTHER" not in request.user
    assert "T-FAKE" not in request.user
    assert sql("select bank_id, document_ids from freeze_rules") == [("NEON", ["T-1"])]


def test_a_rule_change_is_read_again_for_its_run_only(add_document, model, run_id) -> None:
    from app.documents.freeze_rules import rules_of

    add_document("T-1", TEXT)
    add_document("T-TONIGHT", "নতুন নিয়ম: 9,000", run=run_id)
    ask(lambda: rules_of(run_id, "NEON", EVENING), lambda: rules_of(None, "NEON", EVENING))
    assert ["T-TONIGHT" in request.user for request in model.requests] == [True, False]


@pytest.mark.parametrize(
    "wrong",
    [
        rule(needs=[need("POLICE_REPORT", 7_000)]),
        rule(most_per_request=60_000),
        rule("T-INVENTED"),
        rule(kind="TEMPORARY", lasts_minutes=25),
        rule(kind="TEMPORARY"),
    ],
)
def test_an_invented_number_or_document_is_not_believed(
    add_document, model, sql, run_id, wrong: dict
) -> None:
    from app.documents.freeze_rules import rules_of

    add_document("T-1", TEXT)
    model.answers = [form(wrong)] * 2
    assert ask(lambda: rules_of(run_id, "NEON", EVENING)) == [None]
    first, second = model.requests
    assert "mistakes" not in first.user and "had these mistakes" in second.user
    assert sql("select count(*) from freeze_rules") == [(0,)]


def test_amounts_in_words_and_bangla_digits_are_recognised(add_document, model, run_id) -> None:
    from app.documents.freeze_rules import rules_of

    add_document("T-1", "freeze, trace: ৯ হাজার টাকার বেশি হলে GD কপি। সর্বোচ্চ ৬০,০০০। ২ ঘণ্টা থাকে।")
    model.answers = [
        form(
            rule(needs=[need("POLICE_REPORT", 9_000)], most_per_request=60_000),
            rule(kind="TEMPORARY", lasts_minutes=120),
        )
    ]
    assert ask(lambda: rules_of(run_id, "NEON", EVENING)) != [None]


def test_a_plan_uses_the_evidence_of_this_case(add_document, model, sql, run_id, case_id) -> None:
    from app.documents.freeze_check import plan_confirmation, plan_freeze, plan_release

    add_document("T-1", TEXT)
    about = (run_id, case_id, "NB-1000", 9_500)
    [[before]] = ask(lambda: plan_freeze(*about, EVENING))
    assert (before.evidence, before.missing) == (["TX-1"], ["POLICE_REPORT"])

    for id_, kind, info in (
        ("F-1", "FILE", "POLICE_REPORT"),
        ("F-2", "FILE", "PAYMENT_PROOF"),
        ("NB-1000", "ACCOUNT", None),
        ("NB-2000", "ACCOUNT", None),
    ):
        sql(
            "insert into evidence (run_id, case_id, evidence_id, kind, info, city_at)"
            " values (:run, :case, :id, :kind, :info, now())",
            run=run_id, case=case_id, id=id_, kind=kind, info=info,
        )  # fmt: skip
    [freeze], [confirm], release = ask(
        lambda: plan_freeze(*about, EVENING),
        lambda: plan_confirmation(*about, "T-1", EVENING),
        lambda: plan_release(*about, EVENING),
    )
    assert freeze.is_ready
    assert freeze.evidence == confirm.evidence == ["TX-1", "F-1"]
    # An innocent owner's payment was never stolen, and its trace still counts.
    assert release.evidence == ["NB-1000", "TX-1", "TX-2"]
    assert len(model.requests) == 1


@pytest.mark.parametrize(
    ("status", "ways"), [("PLANNED", 1), ("FAILED", 1), ("UNKNOWN", 0), ("DONE", 0)]
)
def test_a_request_without_an_answer_counts_as_sent(
    add_document, model, sql, run_id, case_id, status: str, ways: int
) -> None:
    from app.documents.freeze_check import plan_freeze

    add_document("T-1", TEXT)
    model.answers = [form(rule(asking_again="REFUSED"))]
    sql(
        "insert into actions (case_id, type, idempotency_key, request, status) values"
        " (:case, 'REQUEST_FREEZE', 'key', '{\"account_id\": \"NB-1000\"}', :status)",
        case=case_id,
        status=status,
    )
    [found] = ask(lambda: plan_freeze(run_id, case_id, "NB-1000", 500, EVENING))
    assert len(found) == ways


def test_without_the_model_there_is_no_plan(add_document, model, run_id, case_id) -> None:
    from app.documents.freeze_check import plan_freeze

    add_document("T-1", TEXT)
    model.answers = [None]
    assert ask(lambda: plan_freeze(run_id, case_id, "NB-1000", 500, EVENING)) == [[]]


def test_a_failed_reading_is_not_paid_again_at_once(add_document, model, run_id, monkeypatch):
    from app.documents import freeze_rules

    add_document("T-1", TEXT)
    model.answers = [None]
    read = lambda: freeze_rules.rules_of(run_id, "NEON", EVENING)  # noqa: E731
    assert ask(read, read) == [None, None]
    assert len(model.requests) == 1
    later = freeze_rules.time.monotonic() + 61
    monkeypatch.setattr(freeze_rules.time, "monotonic", lambda: later)
    assert ask(read) != [None]


def test_one_slow_bank_does_not_hold_up_another(add_document, model, run_id) -> None:
    from app.documents import freeze_rules

    add_document("T-1", TEXT)

    async def read_while_another_bank_is_read():
        async with freeze_rules._one_at_a_time["SKY"]:
            return await asyncio.wait_for(freeze_rules.rules_of(run_id, "NEON", EVENING), 5)

    assert ask(read_while_another_bank_is_read) != [None]


def test_the_rule_that_replaced_the_old_one_comes_first(add_document, model, sql, run_id, case_id):
    from app.documents.freeze_check import plan_confirmation

    add_document("T-1", TEXT)
    add_document("T-2", TEXT + " ")
    add_document("T-3", TEXT + "  ", run=run_id)
    sql("insert into document_withdrawals values (:run, 'T-GONE', 'T-2', now())", run=run_id)
    sql("insert into document_withdrawals values (:run, 'T-X', 'T-3', now())", run=run_id)
    ready, report = need("TRACE"), need("POLICE_REPORT")
    model.answers = [form(rule("T-1", needs=[ready]), rule("T-2", needs=[ready, report]))]
    about = (run_id, case_id, "NB-1000", 9_500)
    [gone, unknown] = ask(
        lambda: plan_confirmation(*about, "T-GONE", EVENING),
        lambda: plan_confirmation(*about, "T-NOWHERE", EVENING),
    )
    assert [(plan.basis, plan.is_ready) for plan in gone] == [("T-2", False), ("T-1", True)]
    assert [plan.basis for plan in unknown] == ["T-1", "T-2"]


def test_a_hanging_call_gets_company(monkeypatch) -> None:
    """The second call wins, and the first one may finish, so that its cost is recorded."""
    from types import SimpleNamespace

    from app.documents import freeze_rules

    calls, finished = [], []

    async def complete(request):
        number = len(calls)
        calls.append(number)
        await asyncio.sleep(0.2 if number == 0 else 0.01)
        finished.append(number)
        return SimpleNamespace(status="OK", number=number)

    monkeypatch.setattr(freeze_rules, "SECONDS_BEFORE_A_SECOND_CALL", 0.02)
    monkeypatch.setattr(freeze_rules.llm, "complete", complete)

    async def read() -> int:
        result = await freeze_rules._ask_without_hanging(None)
        await asyncio.gather(*freeze_rules._slow_calls)
        return result.number

    assert asyncio.run(read()) == 1
    assert calls == [0, 1] and finished == [1, 0]
