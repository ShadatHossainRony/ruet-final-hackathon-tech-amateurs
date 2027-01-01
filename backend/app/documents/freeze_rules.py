"""What a bank asks for before it freezes or releases money.

The model reads the bank's documents and fills in a form. That happens once for each set of
texts, before a run or when a rule changes. Every decision about a request is made by code,
in freeze_check.py.
"""

import asyncio
import hashlib
import logging
import re
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Bank, Document, FreezeRules
from app.db.session import new_session
from app.documents.library import NOT_READ_YET
from app.documents.rules import documents_in_force
from app.llm import client as llm

log = logging.getLogger(__name__)

READING = "1"  # change it with the instructions or the form, and all documents are read again
SECONDS_TO_READ = 80
MOST_READINGS = 2  # the second one is told what was wrong with the first
SECONDS_BEFORE_READING_AGAIN = 60
SECONDS_BEFORE_READING_AGAIN_IN_A_RUN = 10
SECONDS_BEFORE_A_SECOND_CALL = 12  # a reading takes about ten

# Many manuals only mention freezes. Those that regulate them name what a request must contain.
_FREEZE = re.compile(r"freez|froze|ফ্রিজ|স্থগিত", re.IGNORECASE)
_REQUEST = re.compile(r"\btrace\b|account check|\bbasis\b|ভিত্তি|\bchannel\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,]*")

INSTRUCTIONS = """You read the fraud rules of one bank and fill in a form for the program that
sends freeze requests to this bank. Write down only what the documents say.

All documents you get are in force together. If two of them disagree, the later effective date
wins, and a circular wins over a manual. A document can replace only one section of another one.
Then the other sections of the old document still count.

freezes: one entry for every way in which a fraud freeze can be requested now.
- If a newer document replaces an older way, leave out the older one. If it adds a second way
  next to the older one, such as a temporary freeze with other evidence, write down both.
- basis: the id of the document that the bank wants to see in the request.
- kind: TEMPORARY if the freeze ends by itself unless it is confirmed, otherwise PERMANENT.
- needs: the evidence. TRACE is the transfer that reached the account. ACCOUNT_CHECK is a look
  at the account. STATEMENT is what the caller or customer says. APPROVAL is given by the bank
  for a large freeze. POLICE_REPORT is also called GD copy.
  above: 0 if it is always needed. If it is needed only for amounts above a limit, the limit.
- most_per_request: the highest amount of one request. null if there is no such limit, or if a
  larger amount only needs more evidence.
- asking_again, for the same account in the same case: REFUSED, ALLOWED (also if a larger amount
  has to be split into several requests), RENEWS (a new request extends the freeze), NOT_SAID.
- lasts_minutes and confirm_needs: only for TEMPORARY, otherwise null and an empty list.
  confirm_needs is the evidence for making the freeze permanent.

release: the evidence for lifting a freeze, and the document that says so. null if nothing is said.
channels: only if requests must use a special channel at some hours. Times as HH:MM, 24 hours."""

EvidenceKind = Literal["TRACE", "ACCOUNT_CHECK", "STATEMENT", "APPROVAL", "POLICE_REPORT"]
ClockTime = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class _Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Need(_Form):
    evidence: EvidenceKind
    above: int = Field(ge=0)  # only for amounts above this one. 0: always


class FreezeRule(_Form):
    basis: str
    kind: Literal["PERMANENT", "TEMPORARY"]
    needs: list[Need]
    most_per_request: int | None = Field(ge=1)
    asking_again: Literal["REFUSED", "ALLOWED", "RENEWS", "NOT_SAID"]
    lasts_minutes: int | None = Field(ge=1)
    confirm_needs: list[Need]


class ReleaseRule(_Form):
    document: str
    needs: list[Need]


class ChannelRule(_Form):
    document: str
    channel: Literal["NIGHT"]  # the only one that the city knows
    start: ClockTime
    end: ClockTime


class BankRules(_Form):
    freezes: list[FreezeRule] = Field(min_length=1)
    release: ReleaseRule | None
    channels: list[ChannelRule]


# Two cases at the same bank must not pay for the same reading.
_one_at_a_time: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
# When texts that nobody could read may be tried again. Each try costs money.
_not_before: dict[bytes, float] = {}


async def prepare_freeze_rules() -> bool:
    """Reads the rules of all banks before a run needs them. False if some are missing."""
    found = [await rules_of(None, bank_id, datetime.now(UTC)) for bank_id in await _banks()]
    return all(found)


async def count_prepared_banks() -> tuple[int, int]:
    """How many banks have a saved reading of the rules that count now, and how many there are."""
    banks = await _banks()
    async with new_session() as db:
        keys = [
            _hash(await _documents_about_requests(db, None, bank_id, datetime.now(UTC)))
            for bank_id in banks
        ]
        saved = await db.scalars(
            select(FreezeRules.documents_hash).where(FreezeRules.documents_hash.in_(keys))
        )
        return len(set(saved)), len(banks)


async def _banks() -> list[str]:
    async with new_session() as db:
        return list(await db.scalars(select(Bank.id).order_by(Bank.id)))


async def _documents_about_requests(
    db: AsyncSession, run_id: uuid.UUID | None, bank_id: str, at: datetime
) -> list[Document]:
    return [
        document
        for document in await documents_in_force(db, run_id, bank_id, at)
        if document.issuer == bank_id and _is_about_requests(document)
    ]


async def rules_of(run_id: uuid.UUID | None, bank_id: str, at: datetime) -> BankRules | None:
    """None if the bank has no such rules, or if nobody could read them."""
    async with new_session() as db:
        documents = await _documents_about_requests(db, run_id, bank_id, at)
    if not documents:
        log.warning("%s has no document about freezes", bank_id)
        return None
    if any(document.content_hash == NOT_READ_YET for document in documents):
        log.info("A new rule of %s is still being read", bank_id)
        return None
    key = _hash(documents)
    if saved := await _saved_rules(key):
        return saved
    async with _one_at_a_time[bank_id]:
        if saved := await _saved_rules(key):
            return saved
        if time.monotonic() < _not_before.get(key, 0):
            return None
        rules = await _read(documents, run_id)
        if rules is None:
            log.error("Nobody could read the freeze rules of %s", bank_id)
            pause = (
                SECONDS_BEFORE_READING_AGAIN_IN_A_RUN if run_id else SECONDS_BEFORE_READING_AGAIN
            )
            _not_before[key] = time.monotonic() + pause
            return None
        async with new_session.begin() as db:
            await db.execute(
                insert(FreezeRules)
                .values(
                    documents_hash=key,
                    bank_id=bank_id,
                    document_ids=[document.document_id for document in documents],
                    rules=rules.model_dump(),
                )
                .on_conflict_do_nothing()
            )
    return rules


def _is_about_requests(document: Document) -> bool:
    # A rule that changed tonight is always read, however it is worded.
    return document.run_id is not None or bool(
        _FREEZE.search(document.body) and _REQUEST.search(document.body)
    )


def _hash(documents: list[Document]) -> bytes:
    parts = sorted(document.content_hash for document in documents)
    return hashlib.sha256(READING.encode() + b"".join(parts)).digest()


async def _saved_rules(key: bytes) -> BankRules | None:
    async with new_session() as db:
        saved = await db.get(FreezeRules, key)
    return BankRules.model_validate(saved.rules) if saved else None


async def _read(documents: list[Document], run_id: uuid.UUID | None) -> BankRules | None:
    text = "\n\n".join(_with_heading(document) for document in documents)
    mistakes: list[str] = []
    for _ in range(MOST_READINGS):
        problems = f"\n\nAn earlier reading had these mistakes: {'; '.join(mistakes)}"
        result = await _ask_without_hanging(
            llm.LLMRequest(
                purpose="read_rule",
                system=INSTRUCTIONS,
                user=text + (problems if mistakes else ""),
                schema=BankRules.model_json_schema(),
                timeout_s=SECONDS_TO_READ,
                max_tokens=2000,
                run_id=run_id,
            )
        )
        if result.status != "OK":
            return None  # complete() has already tried twice
        rules = BankRules.model_validate(result.data)
        mistakes = find_mistakes(rules, documents)
        if not mistakes:
            return rules
        log.warning("The reading doesn't fit the documents: %s", "; ".join(mistakes))
    return None


_slow_calls: set[asyncio.Task[llm.LLMResult]] = set()


async def _ask_without_hanging(request: llm.LLMRequest) -> llm.LLMResult:
    """Sometimes a call hangs. Frozen money waits for this one, so a second call is worth it.

    The slower one may finish, so that its cost is recorded too.
    """
    first = asyncio.create_task(llm.complete(request))
    await asyncio.wait({first}, timeout=SECONDS_BEFORE_A_SECOND_CALL)
    if first.done():
        return first.result()
    running = {first, asyncio.create_task(llm.complete(request))}
    while True:
        done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
        result = done.pop().result()
        if result.status == "OK" or not running:
            _slow_calls.update(running)
            for call in running:
                call.add_done_callback(_slow_calls.discard)
            return result


def _with_heading(document: Document) -> str:
    return (
        f"=== Document {document.document_id}, in force from {document.effective}\n"
        f"Title: {document.title}\n{document.body}"
    )


def find_mistakes(rules: BankRules, documents: list[Document]) -> list[str]:
    """What the model wrote but the documents don't say. Models sometimes invent a number."""
    ids = {document.document_id for document in documents}
    named = {rule.basis for rule in rules.freezes} | {rule.document for rule in rules.channels}
    if rules.release:
        named.add(rules.release.document)
    mistakes = [f"{id_} is not one of them" for id_ in sorted(named - ids)]

    written = {
        int(number.replace(",", ""))  # also understands Bangla digits
        for document in documents
        for number in _NUMBER.findall(document.body)
    }
    for rule in rules.freezes:
        needs = [*rule.needs, *rule.confirm_needs]
        # "From 5,000 Tk" is the same as above 4,999.
        limits = {need.above for need in needs if need.above}
        mistakes += [
            f"no limit of {limit} Tk"
            for limit in sorted(limits)
            if not _is_written(limit, written) and not _is_written(limit + 1, written)
        ]
        if rule.most_per_request and not _is_written(rule.most_per_request, written):
            mistakes.append(f"no highest amount of {rule.most_per_request} Tk")
        if rule.lasts_minutes and not {rule.lasts_minutes, rule.lasts_minutes / 60} & written:
            mistakes.append(f"no freeze of {rule.lasts_minutes} minutes")
        if (rule.kind == "TEMPORARY") != (rule.lasts_minutes is not None):
            mistakes.append(f"{rule.basis}: only a temporary freeze has an end")
    return mistakes


def _is_written(amount: int, written: set[int]) -> bool:
    """25,000 may also be written as 25 thousand or 25 hajar, and 100,000 as 1 lakh."""
    return bool({amount, amount / 1_000, amount / 100_000} & written)
