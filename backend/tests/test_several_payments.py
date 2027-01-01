"""One theft is often more than one payment. The caller may name only one of them."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

AT = datetime.fromisoformat("2027-01-01T20:00:00+06:00")
OURS = "BC-1000"


def _sent(ref: str, minutes: float, amount: int, other: str | None, **more):
    from app.city.models import AccountTransfer

    fields = {"ref": ref, "at": AT + timedelta(minutes=minutes), "dir": "OUT", "amount": amount}
    return AccountTransfer(**fields, other=other, other_bank="NEON", **more)


def _others(claimed: int | None, *sent) -> list[str]:
    """What we find besides TX-1, the payment of 20,000 Tk that the caller reported."""
    from app.city.models import Transfer
    from app.engine.transfers import taken_with_it

    reported = _sent("TX-1", 0, 20_000, "NB-1")
    records = {transfer.ref: transfer for transfer in (reported, *sent)}

    async def transfers(account_id, since=None, until=None):
        assert account_id == OURS
        return list(records.values())

    async def transfer(ref):
        found = records[ref]
        return Transfer(
            ref=ref,
            at=found.at,
            amount=found.amount,
            memo="",
            from_account=OURS,
            from_bank="BCB",
            to_account=found.other or "NB-9",
            to_bank="NEON",
        )

    run = SimpleNamespace(city=SimpleNamespace(transfers=transfers, transfer=transfer))

    async def search():
        return await taken_with_it(run, await transfer("TX-1"), claimed)

    return sorted(transfer.ref for transfer in asyncio.run(search()))


def test_three_payments_make_the_amount_the_caller_speaks_of():
    sent = [
        _sent("TX-2", 1, 22_000, "DW-2"),
        _sent("TX-3", 2, 18_000, "NB-3"),
        _sent("TX-4", 13, 3_000, "DW-4"),
    ]
    assert _others(60_000, *sent) == ["TX-2", "TX-3"]


def test_one_payment_that_fits_the_amount_stays_alone():
    assert _others(20_000, _sent("TX-2", 1, 20_000, "DW-2")) == []


def test_without_an_amount_only_the_same_sum_again_at_once_counts():
    again, other = _sent("TX-2", 1, 20_000, "DW-2"), _sent("TX-3", 1, 7_000, "DW-3")
    assert _others(None, again, other) == ["TX-2"]
    assert _others(None, _sent("TX-2", 25, 20_000, "DW-2")) == []


def test_payments_to_people_the_caller_knows_are_their_own():
    rent = [_sent("TX-0", -43_200, 22_000, "DW-2"), _sent("TX-2", 1, 22_000, "DW-2")]
    assert _others(42_000, *rent) == []
    assert _others(42_000, _sent("TX-2", 1, 22_000, None, dealt_before=True)) == []


def test_a_bank_outside_says_only_whether_they_dealt_before():
    assert _others(42_000, _sent("TX-2", 1, 22_000, None, dealt_before=False)) == ["TX-2"]
    assert _others(42_000, _sent("TX-2", 1, 22_000, None)) == []


def test_an_amount_that_no_payments_make_changes_nothing():
    assert _others(90_000, _sent("TX-2", 1, 22_000, "DW-2")) == []
