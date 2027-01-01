"""Following the money, deciding, and freezing under a bank's own rules."""

# ruff: noqa: F811 (the fixtures of the other file)

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from tests.test_first_case import TRANSFER, City, message, model, near_the_end  # noqa: F401
from tests.test_loop import STARTED, joined

NOW = datetime(2027, 1, 1, 17, 0, tzinfo=UTC)


def move(ref, minutes, direction, amount, other, **more):
    from app.city.models import AccountTransfer

    return AccountTransfer(
        ref=ref, at=NOW + timedelta(minutes=minutes), dir=direction, amount=amount,
        other_bank="BCB", other=other, **more,
    )  # fmt: skip


def arrival(ref, minutes, stolen):
    from app.engine.tracing import Arrival

    return Arrival(ref, NOW + timedelta(minutes=minutes), stolen)


# Following


def test_money_that_leaves_is_stolen_money_first() -> None:
    from app.engine.tracing import follow

    flow = follow(
        [move("TX-1", 0, "IN", 20_000, "BC-1"), move("TX-2", 5, "OUT", 15_000, "BC-9")],
        balance=8_000,
        arrivals=[arrival("TX-1", 0, 20_000)],
    )
    assert flow.left == {"TX-1": 5_000}
    assert [(t.ref, parts) for t, parts in flow.moved] == [("TX-2", {"TX-1": 15_000})]


def test_a_usual_payment_uses_the_accounts_own_money() -> None:
    from app.engine.tracing import follow

    rent = [move("TX-0", -9000, "OUT", 3_000, "BC-5"), move("TX-2", 5, "OUT", 3_000, "BC-5")]
    flow = follow(
        [rent[0], move("TX-1", 0, "IN", 20_000, "BC-1"), rent[1]],
        balance=22_000,  # 5,000 before the stolen money came
        arrivals=[arrival("TX-1", 0, 20_000)],
    )
    assert flow.left == {"TX-1": 20_000} and flow.moved == []


def test_cash_is_never_a_usual_receiver() -> None:
    from app.engine.tracing import follow

    flow = follow(
        [move("TX-0", -9000, "OUT", 100, "CASH"), move("TX-1", 0, "IN", 500, "BC-1"),
         move("TX-2", 1, "OUT", 500, "CASH")],
        balance=9_000, arrivals=[arrival("TX-1", 0, 500)],
    )  # fmt: skip
    assert flow.left == {"TX-1": 0}


def test_frozen_money_cannot_leave() -> None:
    from app.engine.tracing import follow

    flow = follow(
        [move("TX-1", 0, "IN", 12_000, "BC-1"), move("TX-2", 30, "OUT", 7_000, "CASH")],
        balance=12_000, arrivals=[arrival("TX-1", 0, 12_000)], frozen=12_000,
    )  # fmt: skip
    assert flow.left == {"TX-1": 12_000} and flow.moved == []


def test_the_money_of_two_victims_is_counted_once() -> None:
    from app.engine.tracing import follow

    flow = follow(
        [move("TX-1", 0, "IN", 10_000, "BC-1"), move("TX-2", 1, "IN", 10_000, "BC-2"),
         move("TX-3", 2, "OUT", 12_000, "BC-9")],
        balance=8_000, arrivals=[arrival("TX-1", 0, 10_000), arrival("TX-2", 1, 10_000)],
    )  # fmt: skip
    assert flow.left == {"TX-1": 0, "TX-2": 8_000}


# Deciding


def sign(family, points):
    from app.engine.judgement import Sign

    return Sign(family, points, family.lower())


@pytest.mark.parametrize(
    ("signs", "decision"),
    [
        ([("STORY", 3), ("RELATIONSHIP", 1)], "FREEZE"),
        ([("STORY", 4)], "NO_FREEZE"),  # one kind of sign proves nothing
        ([("STORY", 4), ("FLOW", 4), ("HONEST", -3)], "NO_FREEZE"),
        ([("STORY", 1), ("RELATIONSHIP", 1)], "NO_FREEZE"),
    ],
)
def test_decisions(signs, decision) -> None:
    from app.engine.judgement import judge

    assert judge([sign(*s) for s in signs], has_statement=True).decision == decision
    if decision == "NO_FREEZE":
        assert judge([sign(*s) for s in signs], has_statement=False).decision == "WAIT"


def account(**changes):
    from app.city.models import Account

    return Account.model_validate(
        {"account_id": "BC-2", "bank": "BCB", "view": "FULL", "type": "BUSINESS",
         "opened": date(2020, 1, 1), "balance": 0,
         "monthly": [{"month": f"2026-{m:02}", "in": 50_000, "out": 40_000, "count": 9}
                     for m in range(12, 6, -1)]} | changes
    )  # fmt: skip


def test_only_an_established_business_counts_as_honest() -> None:
    from app.engine.judgement import honest_signs
    from app.engine.tracing import Place

    assert honest_signs(Place(account(), []), NOW)
    assert not honest_signs(Place(account(opened=date(2026, 12, 1)), []), NOW)
    assert not honest_signs(Place(account(type="PERSONAL"), []), NOW)
    assert not honest_signs(Place(account(monthly=[]), []), NOW)


# Rules


def rule(kind="PERMANENT", needs=("TRACE",), confirm=(), **changes) -> dict:
    """`needs` are kinds of evidence, or (kind, above this amount)."""

    def read(needs) -> list[dict]:
        pairs = [(need, 0) if isinstance(need, str) else need for need in needs]
        return [{"evidence": kind, "above": above} for kind, above in pairs]

    return {
        "kind": kind, "needs": read(needs), "confirm_needs": read(confirm),
        "most_per_request": None, "asking_again": "ALLOWED",
        "lasts_minutes": 30 if kind == "TEMPORARY" else None, **changes,
    }  # fmt: skip


# The whole way, with a pretended bank


class CityWithBanks(City):
    """Answers every action in the next round, as the test wants it."""

    def __init__(self) -> None:
        super().__init__()
        self.accounts = {
            "NB-2000": {"account_id": "NB-2000", "bank": "NEON", "view": "FULL", "type": "STUDENT",
                        "opened": "2026-12-10", "monthly": [], "balance": 20_500, "freezes": []},
        }  # fmt: skip
        self.sent: list[dict] = []
        self.keys: list[str] = []
        self.pending: list[dict] = []
        self.results: dict[str, list[dict]] = {}
        self.lost: list[str] = []  # kinds of actions whose next answer gets lost
        self.n = 100
        self.freeze_statuses: list[str] = []

    def __call__(self, request):
        import httpx

        if request.url.path.endswith("/actions") and request.method == "POST":
            self.keys.append(request.headers["Idempotency-Key"])
            body = json.loads(request.content)
            case_id = request.url.path.split("/")[-2]
            assert case_id in self.cases, f"no such case: {case_id}"
            status, answer = self.answer("POST", ["cases", case_id, "actions"], body)
            if body["type"] in self.lost:
                self.lost.remove(body["type"])
                return httpx.Response(504, json={"error": "BANK_TIMEOUT", "message": "..."})
            return httpx.Response(status, json=answer)
        return super().__call__(request)

    def answer(self, method, path, body):
        match [method, *path]:
            case ["GET", "accounts", id_]:
                return 200, self.accounts[id_]
            case ["GET", "accounts", id_, "transfers"] if id_ in self.accounts:
                return 200, {"transfers": [
                    {"ref": t["ref"], "at": t["at"], "amount": t["amount"],
                     "dir": "IN" if t["to_account"] == id_ else "OUT",
                     "other": t["from_account"] if t["to_account"] == id_ else t["to_account"],
                     "other_bank": "BCB"}
                    for t in self.transfers if id_ in (t["from_account"], t["to_account"])
                ]}  # fmt: skip
            case ["GET", "freezes", id_]:
                return 200, {"freeze_id": id_, "account_id": "NB-2000", "amount": 1, "basis": "X",
                             "kind": "PERMANENT", "status": self.freeze_statuses.pop(0)
                             if len(self.freeze_statuses) > 1 else "ACTIVE"}  # fmt: skip
            case ["GET", "actions", id_]:
                kind = self.sent[int(id_[2:]) - 1]["type"]
                return 200, {"action_id": id_, "case_id": "K-1", "type": kind,
                             "ready_at": "2027-01-01T23:10:00+06:00", "result": None}  # fmt: skip
            case ["POST", "cases", _, "actions"]:
                self.sent.append(body)
                if body["type"] == "RELEASE_FREEZE":
                    for account in self.accounts.values():
                        account["freezes"] = []
                id_ = f"A-{len(self.sent)}"
                waiting = self.results.get(body["type"], [])
                if waiting:
                    self.n += 1
                    self.pending.append({
                        "run_id": "R-1", "n": self.n, "kind": "ACTION_RESULT",
                        "at": "2027-01-01T23:00:00+06:00", "action_id": id_,
                        "result": waiting.pop(0),
                    })  # fmt: skip
                return 202, {"action_id": id_, "ready_at": "2027-01-01T23:50:00+06:00"}
        return super().answer(method, path, body)

    def requests(self, kind: str) -> list[dict]:
        return [action for action in self.sent if action["type"] == kind]


@pytest.fixture
def city() -> CityWithBanks:
    return CityWithBanks()


@pytest.fixture
def work(city, sql):
    def run_engine(*events: dict, rounds: int = 5) -> None:
        import asyncio

        import httpx

        from app.city.client import new_connection
        from app.db.session import engine as database_engine
        from app.db.session import new_session
        from app.engine.loop import Engine
        from app.events.inbox import save_event

        async def save(events) -> None:
            for event in events:
                async with new_session.begin() as db:
                    await save_event(db, event)

        async def run() -> None:
            await save(events)
            async with new_connection(httpx.MockTransport(city)) as connection:
                engine = Engine(connection)
                for _ in range(rounds):
                    await engine.handle_new_events()
                    for context in engine._runs.values():
                        context._due.clear()
                    await engine.start_due_work()
                    await engine.desk.finish()
                    await save([city.pending.pop(0) for _ in list(city.pending)])
            await database_engine.dispose()

        asyncio.run(run())

    return run_engine


@pytest.fixture
def bank_rule(monkeypatch):
    """What a bank wants, as if it had been read from its documents."""
    from app.documents import freeze_check
    from app.documents.freeze_rules import BankRules
    from app.engine import theft

    known: dict[str, BankRules] = {}

    async def rules_of(run_id, bank_id, at, patient=False):
        return known.get(bank_id)

    monkeypatch.setattr(freeze_check, "rules_of", rules_of)
    monkeypatch.setattr(theft, "rules_of", rules_of)

    def add(document_id: str, rule: dict | None, bank: str = "NEON") -> None:
        if rule is None:  # nobody can read it
            known.pop(bank)
            return
        known[bank] = BankRules.model_validate(
            {"freezes": [rule | {"basis": document_id}], "release": None, "channels": []}
        )

    return add


STATEMENT = {"status": "AVAILABLE", "evidence_id": "ST-1", "text": "they called", "attachments": []}
FROZEN = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "PERMANENT"}


def test_a_theft_is_frozen_and_closed_as_recovered(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    [request] = city.requests("REQUEST_FREEZE")
    assert request == {"type": "REQUEST_FREEZE", "account_id": "NB-2000", "amount": 20_400,
                       "basis": "X-1", "evidence": ["TX-1"]}  # fmt: skip
    assert sql("select freeze_id, amount, kind, status, basis from freezes") == [
        ("FZ-1", 20_400, "PERMANENT", "ACTIVE", "X-1")
    ]
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_freeze_that_starts_later_still_counts(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN]}
    city.freeze_statuses = ["STARTING", "STARTING", "ACTIVE"]
    work(joined(), STARTED, message(), rounds=6)
    assert sql("select status from freezes") == [("ACTIVE",)]
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def part(ref: str, minute: int, amount: int, to: str, **changes) -> dict:
    return TRANSFER | {"ref": ref, "at": f"2027-01-01T22:{minute}:00+06:00", "amount": amount,
                       "to_account": to} | changes  # fmt: skip


@pytest.fixture
def split_theft(city, model):
    """60,400 Tk left in three transfers. The caller names the first, or none."""
    city.transfers = [
        TRANSFER,
        part("TX-2", 42, 22_000, "NB-3000"),
        part("TX-3", 43, 18_000, "NB-4000"),
        part("TX-4", 44, 700, "NB-5000"),  # a usual payment, to somebody the caller knows
        part("TX-0", 41, 900, "NB-5000", at="2026-12-01T12:00:00+06:00"),
    ]
    for id_ in ("NB-3000", "NB-4000", "NB-5000"):
        city.accounts[id_] = city.accounts["NB-2000"] | {"account_id": id_, "balance": 30_000}
    city.accounts["BC-1000"] = city.accounts["NB-2000"] | {"account_id": "BC-1000"}
    model.claims = model.claims | {"amount_taka": 60_000}


@pytest.mark.parametrize("ref", ["TX-1", None])
def test_all_transfers_of_one_theft_are_frozen(
    city, model, work, bank_rule, split_theft, sql, ref
) -> None:
    bank_rule("X-1", rule())
    city.results = {"REQUEST_FREEZE": [FROZEN | {"freeze_id": f"FZ-{n}"} for n in (1, 2, 3)]}
    work(joined(), STARTED, message(transfer_ref=ref), rounds=7)
    asked = {r["account_id"]: (r["amount"], r["evidence"]) for r in city.requests("REQUEST_FREEZE")}
    assert asked == {"NB-2000": (20_400, ["TX-1"]), "NB-3000": (22_000, ["TX-2"]),
                     "NB-4000": (18_000, ["TX-3"])}  # fmt: skip
    assert sql("select stolen_amount from cases") == [(60_400,)]
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_case_closes_when_all_money_is_frozen_or_cashed_out(
    city, model, work, bank_rule, split_theft
) -> None:
    bank_rule("X-1", rule())
    city.transfers.append(part("TX-9", 44, 20_400, "CASH", from_account="NB-2000"))
    city.accounts["NB-2000"]["balance"] = 0
    city.results = {"REQUEST_FREEZE": [FROZEN | {"freeze_id": f"FZ-{n}"} for n in (1, 2)]}
    work(joined(), STARTED, message(), rounds=6)
    [closed] = city.closed
    assert closed["outcome"] == "PARTIAL" and "20,400 Tk" in closed["message_to_caller"]


def test_other_payments_stay_out_when_the_sum_does_not_fit(
    city, model, work, bank_rule, split_theft, sql
) -> None:
    bank_rule("X-1", rule())
    model.claims = model.claims | {"amount_taka": 50_000}
    work(joined(), STARTED, message())
    assert [r["account_id"] for r in city.requests("REQUEST_FREEZE")] == ["NB-2000"]
    assert sql("select stolen_amount from cases") == [(20_400,)]


def test_a_message_about_another_part_joins_the_case(
    city, model, work, bank_rule, split_theft, sql
) -> None:
    work(joined(), STARTED, message())
    work(message(7, transfer_ref="TX-2"))
    assert city.cases["K-1"]["message_ids"] == ["MSG-6", "MSG-7"] and len(city.cases) == 1


def test_only_what_is_left_is_frozen(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule())
    city.transfers.append(TRANSFER | {"ref": "TX-2", "at": "2027-01-01T22:45:00+06:00",
                          "amount": 15_000, "from_account": "NB-2000", "from_bank": "NEON",
                          "to_account": "CASH", "to_bank": "CASH"})  # fmt: skip
    city.accounts["NB-2000"]["balance"] = 5_500
    work(joined(), STARTED, message())
    assert [request["amount"] for request in city.requests("REQUEST_FREEZE")] == [5_400]
    city.transfers.pop()


def test_an_honest_shop_is_never_frozen(city, model, work, bank_rule, near_the_end) -> None:
    bank_rule("X-1", rule())
    months = [{"month": f"2026-{m:02}", "in": 50_000, "out": 9, "count": 9} for m in range(6, 13)]
    city.accounts["NB-2000"] |= {"type": "BUSINESS", "opened": "2019-01-01", "monthly": months}
    city.results = {"ASK_CALLER": [STATEMENT]}
    work(joined(), STARTED, message())
    assert city.requests("REQUEST_FREEZE") == []
    near_the_end()
    work()
    assert [closed["outcome"] for closed in city.closed] == ["REJECTED"]


def test_no_freeze_without_a_rule_of_that_bank(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(), bank="BCB")
    work(joined(), STARTED, message())
    assert city.requests("REQUEST_FREEZE") == []


def test_a_bank_that_wants_a_statement_gets_it(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(needs=["TRACE", "STATEMENT", "ACCOUNT_CHECK"]))
    city.results = {"ASK_CALLER": [STATEMENT], "REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    assert [set(request["evidence"]) for request in city.requests("REQUEST_FREEZE")] == [
        {"TX-1", "ST-1", "NB-2000"}
    ]


def test_a_large_amount_is_split_where_the_bank_allows_it(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(most_per_request=15_000))
    city.results = {"REQUEST_FREEZE": [FROZEN, FROZEN | {"freeze_id": "FZ-2"}]}
    work(joined(), STARTED, message())
    assert [request["amount"] for request in city.requests("REQUEST_FREEZE")] == [15_000, 5_400]


def test_approval_comes_first_where_the_bank_wants_it(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(needs=["TRACE", ("APPROVAL", 10_000)], asking_again="REFUSED"))
    approved = {"status": "APPROVED", "evidence_id": "AP-1", "account_id": "NB-2000",
                "amount": 20_400}  # fmt: skip
    city.results = {"ESCALATE": [approved], "REQUEST_FREEZE": [FROZEN]}
    work(joined(), STARTED, message())
    assert [request["amount"] for request in city.requests("ESCALATE")] == [20_400]
    [request] = city.requests("REQUEST_FREEZE")
    assert request["amount"] == 20_400 and set(request["evidence"]) == {"AP-1", "TX-1"}


def test_a_refused_approval_leaves_what_the_bank_allows(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule(needs=["TRACE", ("APPROVAL", 10_000)], asking_again="REFUSED"))
    city.results = {
        "ESCALATE": [{"status": "REFUSED", "reason": "TOO_MUCH"}],
        "REQUEST_FREEZE": [FROZEN],
    }
    work(joined(), STARTED, message(), rounds=7)
    assert len(city.requests("ESCALATE")) == 1
    assert [request["amount"] for request in city.requests("REQUEST_FREEZE")] == [10_000]


def test_a_temporary_freeze_is_confirmed(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=["TRACE"]))
    city.results = {
        "REQUEST_FREEZE": [FROZEN | {"kind": "TEMPORARY"}],
        "CONFIRM_FREEZE": [{"status": "ACCEPTED"}],
    }
    work(joined(), STARTED, message())
    assert city.requests("CONFIRM_FREEZE") == [
        {"type": "CONFIRM_FREEZE", "freeze_id": "FZ-1", "basis": "X-1", "evidence": ["TX-1"]}
    ]
    assert sql("select kind, expires_at from freezes") == [("PERMANENT", None)]
    assert [closed["outcome"] for closed in city.closed] == ["RECOVERED"]


def test_a_freeze_without_its_confirmation_is_renewed(city, model, work, bank_rule, sql) -> None:
    confirm = ["TRACE", ("POLICE_REPORT", 1_000)]
    bank_rule("X-1", rule(kind="TEMPORARY", confirm=confirm, asking_again="RENEWS"))
    temporary = FROZEN | {"kind": "TEMPORARY"}
    city.results = {"REQUEST_FREEZE": [temporary]}
    work(joined(), STARTED, message())
    assert len(city.requests("REQUEST_FREEZE")) == 1 and city.requests("CONFIRM_FREEZE") == []
    sql("update freezes set expires_at = '2027-01-01T22:58:00+06:00'")
    city.results = {"REQUEST_FREEZE": [temporary | {"renewed": True}]}
    work()
    assert len(city.requests("REQUEST_FREEZE")) == 2
    assert sql("select count(*) from freezes") == [(1,)]
    assert city.closed == []


def test_the_same_refused_request_is_not_sent_for_ever(city, model, work, bank_rule) -> None:
    bank_rule("X-1", rule())
    refused = {"status": "REJECTED", "reason": "BASIS_INVALID"}
    city.results = {"REQUEST_FREEZE": [refused] * 9}
    work(joined(), STARTED, message(), rounds=8)
    assert len(city.requests("REQUEST_FREEZE")) == 3


def test_a_lost_answer_is_looked_up_before_asking_again(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule())
    city.lost = ["REQUEST_FREEZE"]
    city.results = {"LIST_REQUESTS": [{"requests": [
        {"sent_at": "2027-01-01T22:57:00+06:00", "account_id": "NB-2000", "amount": 20_400,
         "basis": "X-1", "status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "PERMANENT"}]}]}  # fmt: skip
    work(joined(), STARTED, message())
    assert len(city.requests("REQUEST_FREEZE")) == 1
    assert sql("select freeze_id, status from freezes") == [("FZ-1", "ACTIVE")]


def test_a_request_that_never_arrived_is_sent_with_the_same_key(
    city,
    model,
    work,
    bank_rule,
) -> None:
    bank_rule("X-1", rule())
    city.lost = ["REQUEST_FREEZE"]
    city.results = {"LIST_REQUESTS": [{"requests": []}]}
    work(joined(), STARTED, message())
    keys = [key for key, sent in zip(city.keys, city.sent, strict=True)
            if sent["type"] == "REQUEST_FREEZE"]  # fmt: skip
    assert len(keys) == 2 and keys[0] == keys[1]


def test_two_victims_of_one_account_are_linked(city, model, work, bank_rule, sql) -> None:
    bank_rule("X-1", rule())
    second = TRANSFER | {"ref": "TX-5", "from_account": "BC-1001", "amount": 3_000,
                         "at": "2027-01-01T22:42:00+06:00"}  # fmt: skip
    city.transfers = [TRANSFER, second]
    city.accounts["NB-2000"]["balance"] = 23_500
    other = {"id": "C-2", "name": "Another", "accounts": ["BC-1001"]}
    work(joined(), STARTED, message(6), message(7, transfer_ref="TX-5", customer=other))
    assert sql("select account_id from case_links") == [("NB-2000",)]
    assert sorted(r["amount"] for r in city.requests("REQUEST_FREEZE")) == [3_000, 20_400]
