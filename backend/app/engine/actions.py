"""Sends actions to the city and saves their results.

Every action is saved before it is sent. After a crash or a lost answer we therefore know
what we wanted, and find out what happened before we ask again.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.errors import CityError, DidNotHappen, MaybeHappened
from app.db.models import Action, Case, CaseStep, Evidence, Freeze
from app.db.session import new_session
from app.documents.rules import CITY_TIME
from app.engine.answers import save_answer
from app.engine.context import RunContext
from app.engine.words import in_words, taka
from app.records.codes import hide_code
from app.records.steps import StepKind, add_step

log = logging.getLogger(__name__)

OPEN = ("PLANNED", "UNKNOWN", "STARTED")
FREEZING_TAKES = timedelta(minutes=6)
# A result that is this late got lost on the way, so we ask for it.
RESULT_IS_LATE = timedelta(minutes=2)
# An old amount or document would be wrong by now, so these are never sent late.
PLANNED_AGAIN = ("REQUEST_FREEZE", "CONFIRM_FREEZE")
NOT_SENT, SEND_AGAIN = "NOT_SENT", "SEND_AGAIN"
SHORTEST_FREEZE = timedelta(minutes=20)  # when the document doesn't say how long it lasts


async def start(
    run: RunContext,
    case: Case,
    type_: str,
    fields: dict[str, Any],
    title: str,
    *,
    bank_id: str | None = None,
    kind: StepKind = "ACTION",
    reason: str | None = None,
    uncertainty: str | None = None,
    document_ids: list[str] = (),
    evidence_ids: list[str] = (),
    detail: dict[str, Any] | None = None,
) -> None:
    """Saves an action with its step, and sends it."""
    id_ = uuid.uuid4()
    async with new_session.begin() as db:
        action = Action(
            id=id_,
            case_id=case.id,
            type=type_,
            bank_id=bank_id,
            idempotency_key=f"{run.run_id}:{id_}",
            request={"type": type_, **fields},
        )
        db.add(action)
        await db.flush()
        await add_step(
            db,
            case.id,
            kind,
            title,
            city_at=run.clock.now(),
            status="WAITING",
            reason=reason,
            uncertainty=uncertainty,
            bank_id=bank_id if detail else None,
            detail=detail,
            document_ids=document_ids,
            evidence_ids=evidence_ids,
            action_id=id_,
        )
    await _send(run, case, action)


async def ask(run: RunContext, case: Case, info: str, title: str) -> bool:
    """Asks the caller for each thing once. False if we had asked before."""
    asked = await actions_of(case.id, "ASK_CALLER")
    if any(action.request["info"] == info for action in asked):
        return False
    await start(run, case, "ASK_CALLER", {"info": info}, title, kind="QUESTION")
    return True


async def _send(run: RunContext, case: Case, action: Action) -> None:
    values: dict[str, Any] = {"attempts": action.attempts + 1}
    async with new_session.begin() as db:
        # If we crash while sending, nobody knows whether it arrived.
        await db.execute(
            update(Action).where(Action.id == action.id).values(status="UNKNOWN", **values)
        )
    try:
        started = await run.city.act(case.city_case_id, action.request, action.idempotency_key)
        values |= {
            "status": "STARTED",
            "city_action_id": started.action_id,
            "ready_at": started.ready_at,
            "reason": None,
        }
    except DidNotHappen as error:
        values |= {"status": "PLANNED", "reason": error.code}
        run.look_again(case.id, run.clock.seconds_per_minute)
    except MaybeHappened as error:
        values |= {"status": "UNKNOWN", "reason": error.code}
        run.look_again(case.id, run.clock.seconds_per_minute)
    except CityError as error:
        values |= {"status": "FAILED", "reason": error.code}
    async with new_session.begin() as db:
        # The result may be faster than the answer to our request. Then it stays.
        await db.execute(
            update(Action)
            .where(Action.id == action.id, Action.status.in_(("PLANNED", "UNKNOWN")))
            .values(**values)
        )
        if values["status"] == "FAILED":
            await _finish_step(db, action.id, "FAILED")
            log.warning("%s: %s was refused: %s", run.name, action.type, values["reason"])
        elif values["reason"] and values["reason"] != action.reason:
            await _note_problem(db, run, action, values["status"])


async def _note_problem(db: AsyncSession, run: RunContext, action: Action, status: str) -> None:
    who = action.bank_id or "The city"
    title = f"{who} can't be reached. We try again"
    if status == "UNKNOWN":
        title = f"{who} didn't answer. Our request may or may not have arrived"
    await add_step(
        db,
        action.case_id,
        "RESULT",
        title,
        city_at=run.clock.now(),
        status="FAILED",
        action_id=action.id,
    )


async def continue_open_actions(run: RunContext, case: Case) -> None:
    """Sends what was not sent, and finds out about what has no answer."""
    for action in await actions_of(case.id, statuses=OPEN):
        is_old = action.type in PLANNED_AGAIN and action.reason != SEND_AGAIN
        if action.status == "PLANNED" and is_old:
            await _drop(action)
        elif action.status == "PLANNED":
            await _send(run, case, action)
        elif action.status == "UNKNOWN":
            await _find_out(run, case, action)
        elif action.ready_at and run.clock.now() > action.ready_at + RESULT_IS_LATE:
            await _fetch_result(run, action)


async def _drop(action: Action) -> None:
    """It certainly never arrived. The money has moved since, so we plan it again."""
    async with new_session.begin() as db:
        await db.execute(
            update(Action)
            .where(Action.id == action.id, Action.status == "PLANNED")
            .values(status="FAILED", reason=NOT_SENT)
        )
        await _finish_step(db, action.id, "FAILED")


async def _find_out(run: RunContext, case: Case, action: Action) -> None:
    """Asking twice does no harm, except for a freeze: two would hold the money twice."""
    if action.type in ("CONFIRM_FREEZE", "RELEASE_FREEZE"):
        if not await _has_worked(run, action):
            await _send(run, case, action)
        return
    if action.type != "REQUEST_FREEZE":
        await _send(run, case, action)
        return
    lists = await actions_of(case.id, "LIST_REQUESTS", statuses=OPEN)
    if not lists:
        await start(
            run,
            case,
            "LIST_REQUESTS",
            {},
            "We ask the banks which freeze requests they received",
            reason="A bank didn't answer. The freeze may or may not have been requested.",
        )


async def _has_worked(run: RunContext, action: Action) -> bool:
    """The freeze itself shows whether it was confirmed or released."""
    known = await run.city.freeze(action.request["freeze_id"])
    if action.type == "RELEASE_FREEZE":
        worked = known.status == "RELEASED"
    else:
        worked = known.kind == "PERMANENT" and known.status == "ACTIVE"
    if worked:
        async with new_session.begin() as db:
            saved = await db.get_one(Action, action.id, with_for_update=True)
            if saved.status in OPEN:
                await _apply(db, run, saved, {"status": "ACCEPTED"}, run.clock.now())
    return worked


async def _fetch_result(run: RunContext, action: Action) -> None:
    if action.city_action_id is None:
        # The bank had the request on its list, but its result never came.
        async with new_session.begin() as db:
            await db.execute(
                update(Action)
                .where(Action.id == action.id, Action.status == "STARTED")
                .values(status="UNKNOWN")
            )
        return
    known = await run.city.action(action.city_action_id)
    if known.result is not None:
        async with new_session.begin() as db:
            await save_result(db, run, known.action_id, hide_code(known.result), run.clock.now())


async def save_result(
    db: AsyncSession, run: RunContext, city_action_id: str, result: dict[str, Any], at: datetime
) -> None:
    action = await _find_action(db, run, city_action_id, result)
    if action is None:
        log.warning("%s: a result for the unknown action %s", run.name, city_action_id)
        return
    if action.status in ("DONE", "FAILED"):
        return
    action.city_action_id = city_action_id
    await _apply(db, run, action, result, at)


async def _apply(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    failed = result.get("status") in ("REJECTED", "REFUSED")
    is_code = action.request.get("info") == "ONE_TIME_CODE" and "text" in result
    action.result = result | {"text": "[code]"} if is_code else result
    action.status = "FAILED" if failed else "DONE"
    action.reason = result.get("reason")
    await _finish_step(db, action.id, action.status)
    save = _SAVE.get(action.type)
    if save:
        await save(db, run, action, result, at)
    run.wake(action.case_id)


async def _find_action(
    db: AsyncSession, run: RunContext, city_action_id: str, result: dict[str, Any]
) -> Action | None:
    of_this_run = (
        select(Action).join(Case, Case.id == Action.case_id).where(Case.run_id == run.run_id)
    )
    action = await db.scalar(
        of_this_run.where(Action.city_action_id == city_action_id).with_for_update(of=Action)
    )
    if action:
        return action
    # We never got the id of this one, because the bank's answer was lost.
    known = await run.city.action(city_action_id)
    without_id = list(
        await db.scalars(
            of_this_run.where(
                Case.city_case_id == known.case_id,
                Action.type == known.type,
                Action.city_action_id.is_(None),
                Action.status.in_(("UNKNOWN", "STARTED")),
            )
            .order_by(Action.created_at)
            .with_for_update(of=Action)
        )
    )
    if len(without_id) > 1 and "freeze_id" in result:
        freeze = await run.city.freeze(result["freeze_id"])
        wanted = (freeze.account_id, freeze.amount)
        without_id = [
            action
            for action in without_id
            if (action.request.get("account_id"), action.request.get("amount")) == wanted
        ]
    return next(iter(without_id), None)


async def check_starting_freezes(run: RunContext, case_id: uuid.UUID) -> None:
    """An accepted freeze starts a little later, and the city sends no event for it."""
    async with new_session() as db:
        starting = list(
            await db.scalars(
                select(Freeze.freeze_id).where(
                    Freeze.case_id == case_id, Freeze.status == "STARTING"
                )
            )
        )
    for freeze_id in starting:
        known = await run.city.freeze(freeze_id)
        async with new_session.begin() as db:
            await db.execute(
                update(Freeze)
                .where(
                    Freeze.run_id == run.run_id,
                    Freeze.freeze_id == freeze_id,
                    Freeze.status == "STARTING",
                )
                .values(status=known.status)
            )
        if known.status == "STARTING":
            run.look_again(case_id, run.clock.seconds_per_minute)


async def _finish_step(db: AsyncSession, action_id: uuid.UUID, status: str) -> None:
    await db.execute(
        update(CaseStep)
        .where(CaseStep.action_id == action_id, CaseStep.status == "WAITING")
        .values(status=status, finished_at=func.now())
    )


async def actions_of(
    case_id: uuid.UUID, *types: str, statuses: tuple[str, ...] | None = None
) -> list[Action]:
    """The oldest first."""
    async with new_session() as db:
        query = select(Action).where(Action.case_id == case_id).order_by(Action.created_at)
        if types:
            query = query.where(Action.type.in_(types))
        if statuses:
            query = query.where(Action.status.in_(statuses))
        return list(await db.scalars(query))


# What each kind of result changes


async def _freeze_requested(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    account_id, amount = action.request["account_id"], action.request["amount"]
    if result["status"] == "REJECTED":
        await _add_result(
            db, action, at, f"{action.bank_id} refused to freeze {account_id}", result["reason"]
        )
        return
    kind, minutes = result["kind"], await _minutes_of(db, action)
    ends = at + timedelta(minutes=minutes) if kind == "TEMPORARY" and minutes else None
    if kind == "TEMPORARY" and ends is None:
        ends = at + SHORTEST_FREEZE  # the document promised a lasting one. We believe the bank
    try:
        status = (await run.city.freeze(result["freeze_id"])).status
    except CityError:
        status = "ACTIVE"
    values = {
        "case_id": action.case_id,
        "account_id": account_id,
        "bank_id": action.bank_id,
        "amount": amount,
        "kind": kind,
        "status": status,
        "basis": action.request["basis"],
        "expires_at": ends,
    }
    await db.execute(
        insert(Freeze)
        .values(run_id=run.run_id, freeze_id=result["freeze_id"], **values)
        .on_conflict_do_update(index_elements=["run_id", "freeze_id"], set_=values)
    )
    lasts = f", until {ends.astimezone(CITY_TIME):%H:%M}" if ends else ""
    what = "a temporary freeze" if kind == "TEMPORARY" else "a freeze"
    title = f"{action.bank_id} accepted {what} of {taka(amount)} on {account_id}{lasts}"
    await _add_result(db, action, at, title)


async def _minutes_of(db: AsyncSession, action: Action) -> int | None:
    """How long the bank's document says the freeze lasts. We noted it when we asked."""
    detail = await db.scalar(
        select(CaseStep.detail).where(CaseStep.action_id == action.id, CaseStep.kind == "ACTION")
    )
    return (detail or {}).get("lasts_minutes")


async def _freeze_confirmed(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    freeze_id = action.request["freeze_id"]
    if result["status"] == "REJECTED":
        title = f"{action.bank_id} refused to confirm the freeze {freeze_id}"
        await _add_result(db, action, at, title, result["reason"])
        return
    await db.execute(
        update(Freeze)
        .where(Freeze.run_id == run.run_id, Freeze.freeze_id == freeze_id)
        .values(kind="PERMANENT", status="ACTIVE", expires_at=None, basis=action.request["basis"])
    )
    await _add_result(db, action, at, f"The freeze {freeze_id} now lasts")


async def _freeze_released(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    freeze_id = action.request["freeze_id"]
    if result["status"] == "REJECTED":
        title = f"{action.bank_id} refused to release the freeze {freeze_id}"
        await _add_result(db, action, at, title, result["reason"])
        return
    await db.execute(
        update(Freeze)
        .where(Freeze.run_id == run.run_id, Freeze.freeze_id == freeze_id)
        .values(status="RELEASED", expires_at=None)
    )
    await _add_result(db, action, at, f"The freeze {freeze_id} was released")


async def _caller_answered(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    if result["status"] == "AVAILABLE":
        await save_answer(db, run, action.case_id, action.request["info"], result, at)
        return
    later = result["status"] == "LATER"
    title = "The caller will tell us later" if later else "The caller can't tell us"
    what = in_words(action.request["info"])
    await _add_result(db, action, at, f"{title}: {what}", kind="ANSWER")


async def _approval_decided(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    if result["status"] != "APPROVED":
        await _add_result(db, action, at, "The duty manager refused", result.get("reason"))
        return
    await db.execute(
        insert(Evidence)
        .values(
            run_id=run.run_id,
            case_id=action.case_id,
            evidence_id=result["evidence_id"],
            kind="APPROVAL",
            bank_id=action.bank_id,
            info=result["account_id"],
            city_at=at,
        )
        .on_conflict_do_nothing()
    )
    title = f"The duty manager approved {taka(result['amount'])} on {result['account_id']}"
    await _add_result(db, action, at, title)


async def _requests_listed(
    db: AsyncSession, run: RunContext, action: Action, result: dict[str, Any], at: datetime
) -> None:
    """Connects the requests that the banks know with those of ours that got no answer."""
    ours = list(
        await db.scalars(
            select(Action)
            .where(Action.case_id == action.case_id, Action.type == "REQUEST_FREEZE")
            .order_by(Action.created_at)
            .with_for_update()
        )
    )
    theirs = list(result["requests"])
    for request in [r for r in ours if r.status not in ("UNKNOWN", "PLANNED")]:
        match = _same_request(request, theirs)
        if match:
            theirs.remove(match)
    for request in [r for r in ours if r.status == "UNKNOWN"]:
        match = _same_request(request, theirs)
        if match is None:
            # The bank never got it. The same key is safe if it arrives after all.
            request.status, request.reason = "PLANNED", SEND_AGAIN
            title = f"{request.bank_id} never got our request. We send it again"
            await _add_result(db, request, at, title)
            continue
        theirs.remove(match)
        if match["status"] == "PENDING":
            request.status = "STARTED"  # its result finds it by case and type
            request.ready_at = at + FREEZING_TAKES
            continue
        request.status = "DONE" if match["status"] == "ACCEPTED" else "FAILED"
        request.result, request.reason = match, match.get("reason")
        await _finish_step(db, request.id, request.status)
        await _freeze_requested(db, run, request, match, at)


def _same_request(action: Action, theirs: list[dict[str, Any]]) -> dict[str, Any] | None:
    fields = ("account_id", "amount", "basis")
    wanted = [action.request[field] for field in fields]
    return next((r for r in theirs if [r[field] for field in fields] == wanted), None)


async def _add_result(
    db: AsyncSession,
    action: Action,
    at: datetime,
    title: str,
    reason: str | None = None,
    kind: StepKind = "RESULT",
) -> None:
    await add_step(
        db,
        action.case_id,
        kind,
        title,
        city_at=at,
        reason=f"Its reason: {in_words(reason)}." if reason else None,
        status="FAILED" if reason else "DONE",
        action_id=action.id,
    )


_SAVE = {
    "REQUEST_FREEZE": _freeze_requested,
    "CONFIRM_FREEZE": _freeze_confirmed,
    "RELEASE_FREEZE": _freeze_released,
    "ASK_CALLER": _caller_answered,
    "ESCALATE": _approval_decided,
    "LIST_REQUESTS": _requests_listed,
}
