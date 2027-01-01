# ruff: noqa: F811 (the fixtures of the other files)
"""A later, similar case uses what an officer said about a decision."""

from tests.test_first_case import TRANSFER, message, model  # noqa: F401
from tests.test_freezes import FROZEN, bank_rule, city, rule, work  # noqa: F401
from tests.test_loop import STARTED, joined

SECOND = TRANSFER | {
    "ref": "TX-5", "from_account": "BC-1001", "amount": 3_000, "at": "2027-01-01T22:42:00+06:00",
}  # fmt: skip
OTHER = {"id": "C-2", "name": "Another", "accounts": ["BC-1001"]}


def correct_the_first_decision(sql, bank: str = "NEON") -> None:
    sql("insert into users (email, name, password_hash, role, bank_id, status) values"
        f" ('o@example.test', 'Officer', 'x', 'OFFICER', '{bank}', 'APPROVED')")  # fmt: skip
    sql("insert into corrections (step_id, bank_id, created_by, right_answer, reason, features)"
        f" select s.id, '{bank}', u.id, 'NO_FREEZE', 'A known shop', s.features"
        " from case_steps s, users u where s.kind = 'DECISION' order by s.id limit 1")  # fmt: skip


def decisions(sql) -> list[tuple]:
    return sql(
        "select detail->>'decision', reason like '%officer of NEON corrected us%'"
        " from case_steps where kind = 'DECISION' order by id"
    )


def first_case(city, work, bank_rule, receiver: str = "NB-3000") -> None:
    bank_rule("X-1", rule())
    city.transfers = [TRANSFER, SECOND | {"to_account": receiver}]
    city.accounts["NB-2000"]["balance"] = 23_500
    city.accounts["NB-3000"] = city.accounts["NB-2000"] | {"account_id": "NB-3000"}
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())


def test_a_similar_case_uses_the_correction(city, model, work, bank_rule, sql) -> None:
    first_case(city, work, bank_rule)
    assert decisions(sql)[0] == ("FREEZE", False)
    correct_the_first_decision(sql)
    before = len(city.requests("REQUEST_FREEZE"))
    work(message(7, transfer_ref="TX-5", customer=OTHER))
    assert decisions(sql)[-1][0] != "FREEZE" and decisions(sql)[-1][1]
    assert len(city.requests("REQUEST_FREEZE")) == before
    assert "-3 points" in sql("select effect from correction_uses")[0][0]


def test_a_second_victim_weighs_more_than_a_correction(city, model, work, bank_rule, sql) -> None:
    first_case(city, work, bank_rule, receiver="NB-2000")
    correct_the_first_decision(sql)
    work(message(7, transfer_ref="TX-5", customer=OTHER))
    assert decisions(sql)[-1] == ("FREEZE", True)


def test_a_removed_correction_changes_nothing(city, model, work, bank_rule, sql) -> None:
    first_case(city, work, bank_rule)
    correct_the_first_decision(sql)
    sql("update corrections set removed_at = now()")
    work(message(7, transfer_ref="TX-5", customer=OTHER))
    assert decisions(sql)[-1] == ("FREEZE", False)
    assert sql("select count(*) from correction_uses") == [(0,)]


def test_the_correction_of_a_bank_outside_the_case_is_not_used(
    city, model, work, bank_rule, sql
) -> None:
    first_case(city, work, bank_rule)
    correct_the_first_decision(sql, bank="SKY")
    work(message(7, transfer_ref="TX-5", customer=OTHER))
    assert decisions(sql)[-1][0] == "FREEZE"
