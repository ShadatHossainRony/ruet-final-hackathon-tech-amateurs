"""Finds the transfer that a caller means, in the bank's records."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import combinations

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import aliased

from app.city.errors import CityError
from app.city.models import AccountTransfer, Transfer
from app.db.models import Case, CaseTransfer, Evidence
from app.documents.rules import CITY_TIME
from app.engine.context import RunContext
from app.engine.understanding import Understanding
from app.engine.words import taka

# Marks the transfer that the caller reported, among all transfers of a case.
REPORTED = "REPORTED"

LOOK_BACK = timedelta(hours=24)
# People round: "20 hajar" for 20,400.
MOST_DIFFERENCE = 0.05
MINUTES_OFF, MOST_MINUTES_OFF = 20, 120
# One theft in several payments.
TOGETHER, TWICE_WITHIN = timedelta(minutes=30), timedelta(minutes=10)
KNOWN_FOR = timedelta(days=60)
LEAST_PART, MOST_PARTS = 500, 8
NOT_THEIRS = "The money left an account that isn't the caller's, so we tell them nothing about it."


@dataclass(frozen=True)
class Found:
    transfer: Transfer | None
    how: str
    doubt: str | None = None
    is_theirs: bool = True  # the money left an account of the caller


async def find_transfer(
    run: RunContext, accounts: list[str], claims: Understanding, ref: str | None = None
) -> Found:
    """`accounts` are the caller's own. Only there do we search for what they describe."""
    for named in dict.fromkeys(name for name in (ref, *claims.transfer_ids) if name):
        transfer = await look_up(run, named)
        if transfer:
            is_theirs = transfer.from_account in accounts
            doubt = _doubt(transfer, claims) if is_theirs else NOT_THEIRS
            others = {name.upper() for name in claims.transfer_ids} - {transfer.ref}
            if is_theirs and others and doubt is None:
                doubt = f"The caller also names {', '.join(sorted(others))}. We follow one."
            return Found(transfer, "The caller named this transfer.", doubt, is_theirs)
    receivers = set(claims.account_ids) - set(accounts)
    if claims.amount_taka or receivers:
        return await _search(run, accounts, claims, receivers)
    return Found(None, "The caller named neither a transfer, an amount nor a receiver.")


def follows(ref: str) -> ColumnElement[bool]:
    """Is it a case where this payment left the caller's account?

    Also if the caller named another payment of the same theft. Two cases about the same
    payment would freeze the money twice.
    """
    taken, reported = aliased(CaseTransfer), aliased(CaseTransfer)
    return (
        select(taken.ref)
        .join(
            reported,
            (reported.case_id == taken.case_id) & (reported.from_account == taken.from_account),
        )
        .join(
            Evidence,
            (Evidence.case_id == reported.case_id) & (Evidence.evidence_id == reported.ref),
        )
        .where(
            taken.case_id == Case.id,
            taken.ref == ref,
            taken.stolen > 0,
            Evidence.info == REPORTED,
        )
        .correlate(Case)
        .exists()
    )


async def taken_with_it(run: RunContext, reported: Transfer, claimed: int | None) -> list[Transfer]:
    """The other payments of the same theft. A caller who lost money in three often names one.

    Only payments to people whom the caller never paid before, and only if together they make
    the amount that the caller speaks of. Without an amount: the same sum again at once.
    """
    if claimed and claimed <= reported.amount * (1 + MOST_DIFFERENCE):
        return []
    sent = [
        transfer
        for transfer in await run.city.transfers(
            reported.from_account, since=reported.at - KNOWN_FOR
        )
        if transfer.dir == "OUT" and transfer.ref != reported.ref
    ]
    known = {t.other for t in sent if t.at < reported.at - TOGETHER} - {None}
    near = [
        transfer
        for transfer in sent
        if abs(transfer.at - reported.at) <= TOGETHER
        and transfer.amount >= LEAST_PART
        and "CASH" not in (transfer.other, transfer.other_bank)
        and not transfer.dealt_before
        and transfer.other not in known
        and (transfer.other or transfer.dealt_before is False)
    ]
    if claimed is None:
        chosen = [
            transfer
            for transfer in near
            if transfer.amount == reported.amount and abs(transfer.at - reported.at) <= TWICE_WITHIN
        ]
    else:
        near = sorted(near, key=lambda transfer: abs(transfer.at - reported.at))[:MOST_PARTS]
        chosen = _that_make(claimed - reported.amount, near, claimed * MOST_DIFFERENCE)
    found = [await look_up(run, transfer.ref) for transfer in chosen]
    return [transfer for transfer in found if transfer]


def _that_make(
    amount: int, transfers: list[AccountTransfer], most_off: float
) -> list[AccountTransfer]:
    """Those whose sum comes closest to the amount, if any come close enough."""

    def off(some: tuple[AccountTransfer, ...]) -> int:
        return abs(sum(transfer.amount for transfer in some) - amount)

    groups = [
        group
        for size in range(1, len(transfers) + 1)
        for group in combinations(transfers, size)
        if off(group) <= most_off
    ]
    return list(min(groups, key=off)) if groups else []


async def look_up(run: RunContext, ref: str) -> Transfer | None:
    try:
        return await run.city.transfer(ref)
    except CityError as error:
        if error.code == "TRANSFER_NOT_FOUND":
            return None
        raise


async def _search(
    run: RunContext, accounts: list[str], claims: Understanding, receivers: set[str]
) -> Found:
    since = run.clock.now() - LOOK_BACK
    fitting = [
        transfer
        for account_id in accounts
        for transfer in await run.city.transfers(account_id, since=since)
        if transfer.dir == "OUT" and _fits(transfer, claims.amount_taka, receivers)
    ]
    if claims.time:
        # One that fits only the amount may be an honest payment of the same day.
        off = MINUTES_OFF if len(fitting) > 1 else MOST_MINUTES_OFF
        fitting = [transfer for transfer in fitting if _is_near(transfer.at, claims.time, off)]
    if len(fitting) == 1:
        transfer = await look_up(run, fitting[0].ref)
        return Found(
            transfer,
            "The caller named no transfer. Only this one of the last 24 hours fits what they said.",
            "We chose the transfer by what the caller said about it.",
        )
    return Found(None, f"{len(fitting)} transfers of the last 24 hours fit what the caller said.")


def _fits(transfer: AccountTransfer, amount: int | None, receivers: set[str]) -> bool:
    if receivers and transfer.other not in receivers:
        return False
    return amount is None or abs(transfer.amount - amount) <= amount * MOST_DIFFERENCE


def _is_near(at: datetime, time: str, most: int = MINUTES_OFF) -> bool:
    hours, minutes = map(int, time.split(":"))
    local = at.astimezone(CITY_TIME)
    apart = abs(local.hour * 60 + local.minute - hours * 60 - minutes)
    return min(apart, 24 * 60 - apart) <= most


def _doubt(transfer: Transfer, claims: Understanding) -> str | None:
    claimed = claims.amount_taka
    if claimed and abs(transfer.amount - claimed) > transfer.amount * MOST_DIFFERENCE:
        return (
            f"The caller speaks of {taka(claimed)}, but the bank's record says "
            f"{taka(transfer.amount)}. We use the record."
        )
    return None
