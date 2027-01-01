"""Finds the transfer that a caller means, in the bank's records."""

from dataclasses import dataclass
from datetime import timedelta

from app.city.errors import CityError
from app.city.models import Transfer
from app.db.models import Message
from app.engine.context import RunContext
from app.engine.understanding import Understanding

# Marks the transfer that the caller reported, among all transfers of a case.
REPORTED = "REPORTED"

LOOK_BACK = timedelta(hours=24)
# People round: "20 hajar" for 20,400.
MOST_DIFFERENCE = 0.05
NOT_THEIRS = "The money left an account that isn't the caller's, so we tell them nothing about it."


@dataclass(frozen=True)
class Found:
    transfer: Transfer | None
    how: str
    doubt: str | None = None
    is_theirs: bool = True  # the money left an account of the caller


async def find_transfer(run: RunContext, message: Message, claims: Understanding) -> Found:
    named = [message.transfer_ref, *claims.transfer_ids]
    for ref in dict.fromkeys(ref for ref in named if ref):
        transfer = await look_up(run, ref)
        if transfer:
            is_theirs = transfer.from_account in message.customer_accounts
            doubt = _doubt(transfer, claims) if is_theirs else NOT_THEIRS
            return Found(transfer, "The caller named this transfer.", doubt, is_theirs)
    if claims.amount_taka:
        return await _search(run, message.customer_accounts, claims.amount_taka)
    return Found(None, "The caller named neither a transfer nor an amount.")


async def look_up(run: RunContext, ref: str) -> Transfer | None:
    try:
        return await run.city.transfer(ref)
    except CityError as error:
        if error.code == "TRANSFER_NOT_FOUND":
            return None
        raise


async def _search(run: RunContext, accounts: list[str], amount: int) -> Found:
    since = run.clock.now() - LOOK_BACK
    found = []
    for account_id in accounts:
        for transfer in await run.city.transfers(account_id, since=since):
            close = abs(transfer.amount - amount) <= amount * MOST_DIFFERENCE
            if transfer.dir == "OUT" and close:
                found.append(transfer.ref)
    if len(found) == 1:
        transfer = await look_up(run, found[0])
        return Found(
            transfer,
            "The caller named no transfer. Only this one of the last 24 hours fits the amount.",
            "We chose the transfer by its amount.",
        )
    return Found(None, f"{len(found)} transfers of the last 24 hours fit the amount.")


def _doubt(transfer: Transfer, claims: Understanding) -> str | None:
    claimed = claims.amount_taka
    if claimed and abs(transfer.amount - claimed) > transfer.amount * MOST_DIFFERENCE:
        return (
            f"The caller speaks of {claimed:,} Tk, but the bank's record says "
            f"{transfer.amount:,} Tk. We use the record."
        )
    return None
