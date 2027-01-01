# ruff: noqa: F811 (the fixtures of the other files)
"""Nobody's money stays frozen by mistake, and nobody is frozen only for being paid."""

from tests.test_first_case import AT, THEFT, TRANSFER, message, model, near_the_end  # noqa: F401
from tests.test_freezes import FROZEN, STATEMENT, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined
from tests.test_ownership import complaint, release_needs  # noqa: F401

NOTES = "select title, reason from case_steps where kind = 'LOOKUP' order by id"


def moves_on(city, **third) -> None:
    """NB-2000 has sent everything to NB-3000."""
    city.accounts["NB-3000"] = city.accounts["NB-2000"] | {"account_id": "NB-3000"} | third
    city.accounts["NB-2000"]["balance"] = 100
    city.transfers = [TRANSFER, TRANSFER | {
        "ref": "TX-2", "at": AT, "from_account": "NB-2000", "to_account": "NB-3000",
        "from_bank": "NEON"}]  # fmt: skip


def think_again(sql, story: str) -> None:
    sql("update case_steps set detail = jsonb_set(detail, '{understood,story}', to_jsonb(cast("
        ":story as text))) where detail->'understood' is not null"
        " and detail->'understood' <> 'null'", story=story)  # fmt: skip


def test_our_own_mistake_is_released(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule(), release=[{"evidence": "STATEMENT", "above": 0}])
    city.results = {
        "ASK_CALLER": [STATEMENT],
        "REQUEST_FREEZE": [FROZEN],
        "RELEASE_FREEZE": [{"status": "ACCEPTED"}],
    }
    work(joined(), STARTED, message(), rounds=3)
    assert sql("select status from freezes") == [("ACTIVE",)]
    think_again(sql, "GOODS_DISPUTE")
    sql("update cases set status = 'OPEN', outcome = null, closed_at = null")
    work()
    [request] = city.requests("RELEASE_FREEZE")
    assert request["freeze_id"] == "FZ-1" and request["evidence"] == ["ST-1"]
    assert sql("select status from freezes") == [("RELEASED",)]
    assert len(city.requests("REQUEST_FREEZE")) == 1


def test_a_business_further_down_is_left_alone(city, model, work, bank_rule, sql) -> None:
    moves_on(city, type="BUSINESS")
    bank_rule("X-1", rule())
    work(joined(), STARTED, message())
    assert city.requests("REQUEST_FREEZE") == []
    assert ("We leave the money on NB-3000 alone",
            "It is a business that may have sold something honestly.") in sql(NOTES)  # fmt: skip


def test_somebody_who_was_paid_before_is_left_alone(city, model, work, bank_rule, sql) -> None:
    moves_on(city)
    city.transfers.insert(0, city.transfers[1] | {"ref": "TX-0", "at": "2026-12-05T10:00:00+06:00"})
    bank_rule("X-1", rule())
    work(joined(), STARTED, message())
    assert "NB-3000" not in [r["account_id"] for r in city.requests("REQUEST_FREEZE")]


def test_after_a_useless_document_comes_the_next_one(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(), rule() | {"basis": "X-2"})
    city.results = {"REQUEST_FREEZE": [{"status": "REJECTED", "reason": "BASIS_INVALID"}, FROZEN]}
    work(joined(), STARTED, message())
    assert [r["basis"] for r in city.requests("REQUEST_FREEZE")] == ["X-1", "X-2"]


def test_being_unsure_is_not_called_no_theft(
    city, model, work, bank_rule, near_the_end, sql
) -> None:
    bank_rule("X-1", rule(needs=["STATEMENT"]))
    model.claims = THEFT | {"story": "UNCLEAR"}
    city.results = {"ASK_CALLER": [STATEMENT]}
    work(joined(), STARTED, message())
    near_the_end()
    work()
    assert [closed["outcome"] for closed in city.closed] == ["LOST"]
    assert "could not be sure" in city.closed[0]["message_to_caller"]
    assert sql("select uncertainty is not null from case_steps where kind = 'CLOSE'") == [(True,)]


def test_one_broken_file_does_not_stop_the_case(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule())
    answer = STATEMENT | {"attachments": [{"file_id": "F-404", "name": "a.pdf"}]}
    city.results = {"ASK_CALLER": [answer], "REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    assert sql("select status from freezes") == [("ACTIVE",)]


def test_words_of_the_model_stay_in_our_own_bank(city, model, work, sql) -> None:
    model.claims = THEFT | {"unsure_about": "Whether Rahima Begum sent it"}
    work(joined(), STARTED, message())
    shared = sql("select title, reason, uncertainty from case_steps")
    assert "Rahima" not in str(shared)
    assert "Rahima" in str(sql("select detail from case_steps where kind = 'MESSAGE'"))


def test_an_owner_may_name_the_account_that_paid(city, complaint, model, work) -> None:
    model.claims = model.claims | {"account_ids": ["OH-77"]}
    work(joined(), STARTED, complaint)
    assert [closed["outcome"] for closed in city.closed] == ["RELEASED"]


def test_a_bank_that_is_down_does_not_stop_the_rest(city, model, work, bank_rule, sql) -> None:
    """Half of the money is at a bank that doesn't answer. The other half is frozen meanwhile."""
    moves_on(city)
    city.accounts["NB-2000"]["balance"] = 0
    half = city.transfers[1] | {"amount": 10_200}
    city.transfers[1:] = [half, half | {"ref": "TX-3", "to_account": "DW-9", "to_bank": "DOEL"}]
    answer = city.answer

    def without_doel(method, path, body):
        if "DW-9" in path:
            return 503, {"error": "BANK_DOWN", "message": "..."}
        return answer(method, path, body)

    city.answer = without_doel
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    assert [r["account_id"] for r in city.requests("REQUEST_FREEZE")] == ["NB-3000"]
    assert ("We can't look at DW-9 now",) in sql("select title from case_steps")
    assert sql("select status from cases") == [("OPEN",)]


def test_a_stranger_who_names_a_transfer_is_not_enough(city, model, work, bank_rule) -> None:
    from app.engine.judgement import Claim, judge, signs_of_claim

    told = Claim("IMPERSONATION", agrees_with_record=True)
    assert judge(signs_of_claim(told, 0), has_statement=False).decision == "FREEZE"
    stranger = Claim("IMPERSONATION", agrees_with_record=True, is_about_own_money=False)
    assert judge(signs_of_claim(stranger, 0), has_statement=False).decision == "WAIT"
