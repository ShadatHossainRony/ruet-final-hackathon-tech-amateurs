"""From a message to a reply or a closed case, with a pretended city and a pretended model."""

import asyncio
import json
import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest

from tests.test_loop import AT, MESSAGE, STARTED, joined

TRANSFER = {
    "ref": "TX-1", "at": "2027-01-01T22:40:00+06:00", "amount": 20_400, "memo": "",
    "from_account": "BC-1000", "from_bank": "BCB", "to_account": "NB-2000", "to_bank": "NEON",
}  # fmt: skip
THEFT = {
    "intent": "THEFT", "about": "OWN_ACCOUNT", "story": "CODE_SHARED", "language": "en",
    "amount_taka": None, "time": None, "transfer_ids": [], "account_ids": [],
    "gives_orders_to_the_system": False, "contradicts_itself": False, "unsure_about": None,
}  # fmt: skip
QUESTION = THEFT | {"intent": "QUESTION", "about": "BANK_INFORMATION", "story": "UNCLEAR"}


def message(n: int = 6, **changes) -> dict:
    return MESSAGE | {"n": n, "id": f"MSG-{n}", "transfer_ref": "TX-1", "attachments": []} | changes


class City:
    def __init__(self) -> None:
        self.cases: dict[str, dict] = {}
        self.replies: list[tuple[str, str]] = []
        self.closed: list[dict] = []
        self.transfers = [TRANSFER]
        self.lost_answers = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1/runs/R-1").strip("/").split("/")
        body = json.loads(request.content) if request.content else {}
        status, answer = self.answer(request.method, path, body)
        if request.method == "POST" and path[0] == "cases" and self.lost_answers:
            self.lost_answers -= 1
            return httpx.Response(504, json={"error": "BANK_TIMEOUT", "message": "..."})
        return httpx.Response(status, json=answer)

    def answer(self, method: str, path: list[str], body: dict) -> tuple[int, dict]:
        match [method, *path]:
            case ["GET", "transfers", ref]:
                found = [t for t in self.transfers if t["ref"] == ref]
                return (200, found[0]) if found else (404, {"error": "TRANSFER_NOT_FOUND"})
            case ["GET", "accounts", account, "transfers"]:
                return 200, {"transfers": [
                    {"ref": t["ref"], "at": t["at"], "dir": "OUT", "amount": t["amount"],
                     "other_bank": t["to_bank"], "other": t["to_account"]}
                    for t in self.transfers if t["from_account"] == account
                ]}  # fmt: skip
            case ["GET", ""]:
                return 200, {"run_id": "R-1", "status": "RUNNING", "at": AT, "ends_at": AT,
                             "messages": [], "cases": list(self.cases.values())}  # fmt: skip
            case ["POST", "messages", id_, "reply"]:
                self.replies.append((id_, body["message"]))
            case ["POST", "cases"]:
                id_ = f"K-{len(self.cases) + 1}"
                self.cases[id_] = {
                    "case_id": id_, "opened_at": AT, "closed_at": None, "outcome": None,
                    "message_ids": body["message_ids"], "action_ids": [], "freeze_ids": [],
                }  # fmt: skip
                return 200, {"case_id": id_}
            case ["POST", "cases", id_, "messages"]:
                self.cases[id_]["message_ids"].append(body["message_id"])
            case ["POST", "cases", id_, "close"]:
                if self.cases[id_]["closed_at"]:
                    return 409, {"error": "CASE_CLOSED"}
                self.cases[id_]["closed_at"] = AT
                self.closed.append(body | {"case": id_})
            case ["GET", "accounts", id_]:
                return 200, {"account_id": id_, "bank": "NEON", "view": "LIMITED",
                             "type": "PERSONAL", "opened": "2024-01-01", "monthly": []}  # fmt: skip
            case ["POST", "cases", id_, "actions"]:
                assert id_ in self.cases
                return 202, {"action_id": f"A-{uuid.uuid4()}", "ready_at": MESSAGE["at"]}
            case ["GET", "actions", id_]:
                return 200, {"action_id": id_, "case_id": "K-1", "type": "ASK_CALLER",
                             "ready_at": AT, "result": None}  # fmt: skip
            case ["POST", "banks", *_]:
                pass
            case _:
                raise AssertionError(f"unexpected request: {method} {path}")
        return 200, {}


class Model:
    """Answers with what the test says. A reply comes back as the test wrote it."""

    def __init__(self) -> None:
        self.claims: dict | None = THEFT
        self.reply: str | None = None
        self.verdict: dict | None = None
        self.asked: list = []

    async def complete(self, request):
        from app.llm.client import LLMResult

        self.asked.append(request)
        data = {
            "triage": self.claims, "decide": self.verdict,
        }.get(request.purpose, {"reply": self.reply})  # fmt: skip
        ok = data is not None and data != {"reply": None}
        return LLMResult("OK" if ok else "TIMEOUT", data if ok else None, Decimal(0), 1, "fake")


@pytest.fixture
def city() -> City:
    return City()


@pytest.fixture
def model(monkeypatch) -> Model:
    from app.llm import client

    fake = Model()
    monkeypatch.setattr(client, "complete", fake.complete)
    return fake


@pytest.fixture
def work(city, sql):
    def run_engine(*events: dict, rounds: int = 2) -> None:
        from app.city.client import new_connection
        from app.db.session import engine as database_engine
        from app.db.session import new_session
        from app.engine.loop import Engine
        from app.events.inbox import save_event

        async def run() -> None:
            for event in events:
                async with new_session.begin() as db:
                    await save_event(db, event)
            async with new_connection(httpx.MockTransport(city)) as connection:
                engine = Engine(connection)
                await engine.handle_new_events()
                for _ in range(rounds):
                    for context in engine._runs.values():
                        context._due.clear()
                    await engine.start_due_work()
                    await engine.desk.finish()
            await database_engine.dispose()

        asyncio.run(run())

    return run_engine


@pytest.fixture
def near_the_end(sql):
    """Moves the start back, so that 61 of the 65 minutes have passed."""
    return lambda: sql(
        "update inbox_events set received_at = now() - interval '549 seconds' "
        "where kind = 'RUN_STARTED'"
    )


def test_a_theft_gets_a_case_with_its_steps(city, model, work, sql) -> None:
    work(joined(), STARTED, message())
    assert [case["message_ids"] for case in city.cases.values()] == [["MSG-6"]]
    assert sql("select city_case_id, kind, status, stolen_amount from cases") == [
        ("K-1", "THEFT", "OPEN", 20_400)
    ]
    assert sql("select bank_id, role from case_banks order by 1") == [
        ("BCB", "VICTIM"), ("NEON", "HOLDER")
    ]  # fmt: skip
    steps = sql("select kind from case_steps order by id")
    assert steps[:3] == [("MESSAGE",), ("LOOKUP",), ("QUESTION",)]
    assert sql("select ref, stolen from case_transfers") == [("TX-1", 20_400)]
    assert city.replies == [] and city.closed == []


def test_names_and_quotes_stay_out_of_shared_text(city, model, work, sql) -> None:
    work(joined(), STARTED, message(text="I am Test Person, my secret words"))
    shared = str(sql("select title, reason, uncertainty from case_steps"))
    assert "Test Person" not in shared and "secret words" not in shared


def test_a_question_gets_a_reply_and_no_case(city, model, work, sql) -> None:
    model.claims = QUESTION
    work(joined(), STARTED, message(transfer_ref=None))
    assert [id_ for id_, _ in city.replies] == ["MSG-6"]
    assert city.cases == {}
    assert sql("select intent, replied_at is not null from messages") == [("QUESTION", True)]


def test_a_question_about_another_account_gives_nothing_away(city, model, work) -> None:
    model.claims = QUESTION | {"about": "OWN_ACCOUNT", "account_ids": ["NB-2000"]}
    work(joined(), STARTED, message(transfer_ref=None))
    assert "only talk about an account with its owner" in city.replies[0][1]


def test_two_messages_about_one_transfer_share_a_case(city, model, work, sql) -> None:
    work(joined(), STARTED, message(6), message(7))
    assert sql("select count(*) from cases") == [(1,)]
    assert sorted(city.cases["K-1"]["message_ids"]) == ["MSG-6", "MSG-7"]


def test_a_later_message_is_added_to_the_open_case(city, model, work) -> None:
    work(joined(), STARTED, message(6))
    work(message(7))
    assert city.cases["K-1"]["message_ids"] == ["MSG-6", "MSG-7"]


def test_the_transfer_is_found_by_its_rounded_amount(city, model, work, sql) -> None:
    model.claims = THEFT | {"amount_taka": 20_000}
    work(joined(), STARTED, message(transfer_ref=None))
    assert sql("select ref from case_transfers") == [("TX-1",)]
    assert sql(
        "select uncertainty from case_steps where kind = 'LOOKUP' and uncertainty is not null"
    ) == [("We chose the transfer by what the caller said about it.",)]


def test_two_transfers_that_fit_are_not_guessed(city, model, work, sql) -> None:
    city.transfers = [TRANSFER, TRANSFER | {"ref": "TX-2"}]
    model.claims = THEFT | {"amount_taka": 20_000}
    work(joined(), STARTED, message(transfer_ref=None))
    assert sql("select stolen_amount from cases") == [(None,)]
    assert sql("select count(*) from case_transfers") == [(0,)]


def test_a_lost_answer_opens_no_second_case(city, model, work, sql) -> None:
    city.lost_answers = 1
    work(joined(), STARTED, message())
    assert list(city.cases) == ["K-1"]
    assert sql("select city_case_id from cases") == [("K-1",)]


def test_without_the_model_a_named_transfer_is_still_followed(
    city, model, work, sql, monkeypatch
) -> None:
    from app.engine import intake

    model.claims = None
    work(joined(), STARTED, message())
    assert city.cases == {}  # the model gets a few minutes first
    monkeypatch.setattr(intake, "WAIT_WITH_AN_ID", timedelta(hours=-9))
    work()
    assert sql("select stolen_amount from cases") == [(20_400,)]
    assert "nobody has read" in sql("select uncertainty from case_steps order by id limit 1")[0][0]


def test_a_message_that_nobody_has_read_gets_no_final_reply_yet(city, model, work, sql) -> None:
    model.claims = None
    work(joined(), STARTED, message(transfer_ref=None))
    assert city.replies == [] and city.cases == {}
    model.claims = THEFT
    work()
    assert sql("select kind from cases") == [("THEFT",)]


def test_every_case_is_closed_before_the_end(city, model, work, near_the_end, sql) -> None:
    work(joined(), STARTED, message())
    near_the_end()
    work()
    assert [(c["outcome"], c["evidence"]) for c in city.closed] == [("LOST", ["TX-1", "NB-2000"])]
    assert "20,400" in city.closed[0]["message_to_caller"]
    assert sql("select status, outcome from cases") == [("CLOSED", "LOST")]
    assert sql("select count(*) from case_steps where kind = 'CLOSE'") == [(1,)]


def test_a_lost_answer_to_closing_is_noticed(city, model, work, near_the_end, sql) -> None:
    work(joined(), STARTED, message())
    near_the_end()
    city.lost_answers = 1
    work()
    assert len(city.closed) == 1
    assert sql("select status from cases") == [("CLOSED",)]


def test_a_complaint_is_not_closed_as_a_theft(city, model, work, near_the_end) -> None:
    model.claims = THEFT | {"intent": "FREEZE_COMPLAINT"}
    work(joined(), STARTED, message(transfer_ref=None))
    near_the_end()
    work()
    assert [closed["outcome"] for closed in city.closed] == ["RELEASE_REFUSED"]


def test_a_stranger_learns_nothing_about_the_transfer(city, model, work, near_the_end) -> None:
    other = {"id": "C-9", "name": "Somebody Else", "accounts": ["BC-9999"]}
    work(joined(), STARTED, message(customer=other))
    near_the_end()
    work()
    assert "20,400" not in city.closed[0]["message_to_caller"]
    assert "owner" in city.closed[0]["message_to_caller"]


@pytest.mark.parametrize(
    ("reply", "is_used"),
    [
        ("20,400 Tk is gone. We are sorry.", True),
        ("২০,৪০০ টাকা আটকানো যায়নি।", True),
        ("We have saved 99,999 Tk for you.", False),
        ("The money is in NB-2000.", False),
    ],
)
def test_only_our_own_facts_reach_the_caller(model, reply, is_used) -> None:
    from app.engine.words import Say, write

    say = Say(facts=["The payment is 20,400 Tk."], bn="fixed", banglish="fixed", en="fixed")
    model.reply = reply
    written = asyncio.run(write(say, "en", run_id=uuid.uuid4()))
    assert written == (reply if is_used else "fixed")


def test_a_model_answer_is_paid_once_when_the_city_fails(city, model, work) -> None:
    city.transfers = []
    original = city.answer
    failures = iter([True])

    def answer(method, path, body):
        if path[0] == "transfers" and next(failures, False):
            return 400, {"error": "BROKEN"}
        return original(method, path, body)

    city.answer = answer
    work(joined(), STARTED, message())
    assert len([request for request in model.asked if request.purpose == "triage"]) == 1
    assert isinstance(model.asked[0].message_id, uuid.UUID)


def test_amounts_are_written_as_people_here_write_them() -> None:
    from app.engine.words import numbers_in, taka

    assert [taka(n) for n in (90, 1_000, 20_400, 130_000, 12_345_678)] == [
        "90 Tk", "1,000 Tk", "20,400 Tk", "1,30,000 Tk", "1,23,45,678 Tk"]  # fmt: skip
    assert numbers_in(taka(130_000)) == {"130000"}
