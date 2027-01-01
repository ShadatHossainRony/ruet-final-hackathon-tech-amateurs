"""Ends a case: the outcome from the freezes, a message to the caller, a report to the bank."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.errors import CityError, MaybeHappened
from app.db.models import Case, CaseStep, CaseTransfer, Evidence, Freeze, Message
from app.db.session import new_session
from app.engine import words
from app.engine.answers import everything_said, first_message
from app.engine.context import RunContext
from app.engine.transfers import MOST_DIFFERENCE, REPORTED, follows
from app.engine.understanding import Understanding
from app.engine.words import Say, taka
from app.records.steps import add_step

SECONDS_TO_SEND = 15  # keep these free at the end, for the request itself


async def close_theft(run: RunContext, case_id: uuid.UUID) -> None:
    said = await everything_said(case_id)
    async with new_session() as db:
        case = await db.get_one(Case, case_id)
        language = await _language_of(db, case_id)
        is_theirs = await _callers_own_the_money(db, case_id, said)
        # A temporary freeze ends by itself, so it has saved nothing.
        frozen = await db.scalar(
            select(func.coalesce(func.sum(Freeze.amount), 0)).where(
                Freeze.case_id == case_id, Freeze.kind == "PERMANENT", Freeze.status == "ACTIVE"
            )
        )
        last = await db.scalar(
            select(CaseStep)
            .where(CaseStep.case_id == case_id, CaseStep.kind == "DECISION")
            .order_by(CaseStep.id.desc())
            .limit(1)
        )
    frozen = int(frozen)
    decision = last.detail["decision"] if last else None
    was_unsure = decision == "WAIT" or bool(decision == "NO_FREEZE" and last.uncertainty)
    if not frozen and decision == "NO_FREEZE" and not was_unsure:
        say = SENT_BY_MISTAKE if said.story == "SENT_BY_MISTAKE" else NOT_A_THEFT
        await _reject(run, case, last, language, say if is_theirs else words.REPORT_RECEIVED)
        return
    about_the_money = _about_the_money(case.stolen_amount, frozen)
    uncertainty = last.uncertainty if last else None
    if not frozen and was_unsure:
        about_the_money = _not_sure(case.stolen_amount)
        uncertainty = "It may have been a theft. Somebody at the bank should look at it."
    if case.stolen_amount is None:
        reason = "We could not find a payment that fits what the caller said."
    else:
        reason = f"{taka(frozen)} of {taka(case.stolen_amount)} is frozen for good."
    await close(
        run,
        case,
        outcome=outcome_of_theft(case.stolen_amount, frozen),
        say=about_the_money if is_theirs else words.REPORT_RECEIVED,
        language=language,
        report=f"{_report(case, frozen)} {uncertainty or ''}".strip(),
        reason=reason,
        uncertainty=uncertainty,
    )


async def _reject(run: RunContext, case: Case, decision: CaseStep, language: str, say: Say) -> None:
    await close(
        run,
        case,
        outcome="REJECTED",
        say=say,
        language=language,
        report=f"{case.summary} Nothing was frozen. {decision.reason}",
        reason=decision.reason or "The records don't show a theft.",
        uncertainty=decision.uncertainty,
    )


NOT_A_THEFT = Say(
    facts=[],
    bn="ব্যাংকের রেকর্ড দেখে আমরা চুরির যথেষ্ট প্রমাণ পাইনি, তাই কারও টাকা আটকাইনি। নতুন তথ্য বা কাগজ "
    "থাকলে আপনার ব্যাংকে জানান।",
    banglish="Bank er record dekhe amra churir jothesto proman paini, tai karo taka atkaini. Notun "
    "tothyo ba kagoj thakle apnar bank ke janan.",
    en="The bank's records don't show enough signs of a theft, so we have not frozen anybody's "
    "money. If you have new information or papers, please tell your bank.",
)


SENT_BY_MISTAKE = Say(
    facts=[],
    bn="আপনি নিজে ভুল নম্বরে টাকা পাঠিয়েছেন বলে জানিয়েছেন, তাই অন্য কারও টাকা আমরা আটকাতে পারি না। ভুল "
    "লেনদেন ফেরতের জন্য আপনার ব্যাংকে আবেদন করুন।",
    banglish="Apni nije bhul number e taka pathiyechen bole janiyechen, tai onno karo taka amra "
    "atkate pari na. Bhul transaction ferot er jonno apnar bank e abedon korun.",
    en="You told us that you sent the money to a wrong number yourself, so we can't freeze "
    "another person's money. Please ask your bank about returning a payment sent by mistake.",
)


def _not_sure(amount: int) -> Say:
    return Say(
        facts=[],
        bn=f"আপনার {taka(amount)} এর লেনদেনটি ব্যাংকের রেকর্ডে পেয়েছি, কিন্তু এটি চুরি কি না আমরা নিশ্চিত হতে "
        "পারিনি, তাই কারও টাকা আটকাইনি। থানায় জিডি করে কপি রাখুন এবং আপনার ব্যাংকে দেখান।",
        banglish=f"Apnar {taka(amount)} er transaction bank er record e peyechi, kintu eta churi "
        "kina amra nishchit hote parini, tai karo taka atkaini. Thanay GD kore copy rakhun ebong "
        "apnar bank e dekhan.",
        en=f"We found your payment of {taka(amount)} in the bank's records, but we could not be "
        "sure that it was a theft, so we have not frozen anybody's money. Please report it to the "
        "police and show the report to your bank.",
    )


async def close_complaint(run: RunContext, case_id: uuid.UUID) -> None:
    """Nobody has shown that the money may be released, so it stays where it is."""
    async with new_session() as db:
        case = await db.get_one(Case, case_id)
        language = await _language_of(db, case_id)
    await close(
        run,
        case,
        outcome="RELEASE_REFUSED",
        say=words.NOT_RELEASED,
        language=language,
        report=f"{case.summary} Nothing was released, because the checks were not completed.",
        reason="The checks that a release needs were not completed.",
        uncertainty="The customer may be right. Somebody at the bank should look at it.",
    )


def outcome_of_theft(stolen: int | None, frozen: int) -> str:
    if stolen is None:
        return "REJECTED"  # nothing shows that money left
    if not frozen:
        return "LOST"
    return "RECOVERED" if frozen >= (stolen or 0) else "PARTIAL"


def _about_the_money(stolen: int | None, frozen: int) -> Say:
    """Fixed texts only. A model might promise a call or a date that nobody has agreed to."""
    if stolen is None:
        return Say(
            facts=[],
            bn="আপনি যে লেনদেনের কথা বলেছেন, তা ব্যাংকের রেকর্ডে খুঁজে পাইনি। তাই কিছু আটকাতে পারিনি। "
            "লেনদেনের আইডি পেলে আবার লিখুন।",
            banglish="Apni je transaction er kotha bolechen, ta bank er record e khuje paini. Tai "
            "kichu atkate parini. Transaction id pele abar likhun.",
            en="We could not find the payment you wrote about in the bank's records, so we could "
            "not freeze anything. Please write again if you find the transaction id.",
        )
    if not frozen:
        return Say(
            facts=[],
            bn=f"আপনার {taka(stolen)} এর লেনদেনটি ব্যাংকের রেকর্ডে পেয়েছি, কিন্তু টাকা আটকানো যায়নি। "
            "আমরা দুঃখিত। থানায় জিডি করে কপি রাখুন।",
            banglish=f"Apnar {taka(stolen)} er transaction bank er record e peyechi, kintu taka "
            "atkano jayni. Amra dukkhito. Thanay GD kore copy rakhun.",
            en=f"We found your payment of {taka(stolen)}, but none of it is frozen. We are sorry. "
            "Please report it to the police and keep the report.",
        )
    if frozen >= stolen:
        return Say(
            facts=[],
            bn=f"আপনার {taka(stolen)} এর পুরোটাই আটকানো হয়েছে। যে অ্যাকাউন্টে টাকা গেছে, সেখান থেকে কেউ "
            "তা তুলতে পারবে না। টাকা ফেরতের বিষয়টি ব্যাংক দেখবে, তবে তারিখ আমরা এখন বলতে পারছি না।",
            banglish=f"Apnar {taka(stolen)} er purotai atkano hoyeche. Je account e taka geche, "
            "shekhan theke keu ta tulte parbe na. Taka ferot er bishoy ta bank dekhbe, tobe "
            "tarikh amra ekhon bolte parchi na.",
            en=f"All of your {taka(stolen)} is now frozen. Nobody can take it out of the account "
            "that it went to. The banks will decide about returning it. We can't give you a date "
            "yet.",
        )
    lost = taka(stolen - frozen)
    return Say(
        facts=[],
        bn=f"আপনার {taka(stolen)} এর মধ্যে {taka(frozen)} আটকানো হয়েছে, কেউ তুলতে পারবে না। টাকা ফেরতের "
        f"বিষয়টি ব্যাংক দেখবে। দুঃখিত, বাকি {lost} আটকানো যায়নি। থানায় জিডি করে কপি রাখুন।",
        banglish=f"Apnar {taka(stolen)} er moddhe {taka(frozen)} atkano hoyeche, keu tulte parbe "
        f"na. Taka ferot er bishoy ta bank dekhbe. Dukkhito, baki {lost} atkano jayni. Thanay "
        "GD kore copy rakhun.",
        en=f"Of your {taka(stolen)}, {taka(frozen)} is now frozen and can't be taken out. The "
        f"banks will decide about returning it. We are sorry: the other {lost} could not be "
        "frozen. Please report it to the police and keep the report.",
    )


def _report(case: Case, frozen: int) -> str:
    if case.stolen_amount is None:
        return f"{case.summary} The transfer was not found in the records. Nothing was frozen."
    return (
        f"{case.summary} Reported and found in the records: {taka(case.stolen_amount)}. "
        f"Frozen for good: {taka(frozen)}."
    )


async def close(
    run: RunContext,
    case: Case,
    *,
    outcome: str,
    say: Say,
    language: str,
    report: str,
    reason: str,
    uncertainty: str | None = None,
) -> None:
    time_left = run.clock.seconds_until(run.clock.ends_at) - SECONDS_TO_SEND
    to_caller = await words.write(
        say, language, run_id=run.run_id, case_id=case.id, timeout_s=min(20, time_left)
    )
    async with new_session() as db:
        evidence = list(
            await db.scalars(
                select(Evidence.evidence_id)
                .where(Evidence.case_id == case.id)
                .order_by(Evidence.city_at)
            )
        )
    try:
        await run.city.close(case.city_case_id, outcome, to_caller, report, evidence)
    except MaybeHappened:
        known = {found.case_id: found for found in (await run.city.run()).cases}
        if known[case.city_case_id].closed_at is None:
            raise
    except CityError as error:
        if error.code != "CASE_CLOSED":  # closed before a restart
            raise
    async with new_session.begin() as db:
        saved = await db.get_one(Case, case.id)
        saved.status = "CLOSED"
        saved.outcome = outcome
        saved.message_to_caller = to_caller
        saved.report_to_bank = report
        saved.closed_at = run.clock.now()
        await add_step(
            db,
            case.id,
            "CLOSE",
            f"Case closed: {outcome.replace('_', ' ').lower()}",
            city_at=run.clock.now(),
            reason=reason,
            uncertainty=uncertainty,
            evidence_ids=evidence,
        )


async def _language_of(db: AsyncSession, case_id: uuid.UUID) -> str:
    language = await db.scalar(
        select(Message.language)
        .where(Message.case_id == case_id)
        .order_by(Message.city_at)
        .limit(1)
    )
    return language or "en"


async def close_if_known(run: RunContext, case: Case) -> None:
    """A relative often reports the same theft as the owner. One case follows the money."""
    said = await everything_said(case.id)
    if said.about != "SOMEONE_ELSES_ACCOUNT":
        return
    async with new_session() as db:
        message = await first_message(db, case.id)
        rows = await db.execute(
            select(Case, Message.customer_name, Message.customer_accounts)
            .join(Message, Message.case_id == Case.id)
            .where(
                Case.run_id == run.run_id,
                Case.kind == "THEFT",
                Case.id != case.id,
                Case.stolen_amount.is_not(None),
            )
        )
        same = next(
            (
                other
                for other, name, accounts in rows.all()
                if name.lower() in message.body.lower() or set(accounts) & set(said.account_ids)
                if said.amount_taka is None
                or abs(other.stolen_amount - said.amount_taka)
                <= other.stolen_amount * MOST_DIFFERENCE
            ),
            None,
        )
    if same is None:
        return
    await close(
        run,
        case,
        outcome="DUPLICATE",
        say=words.REPORT_RECEIVED,
        language=said.language,
        report=f"{case.summary} The owner of the account has reported the same theft. "
        f"{same.city_case_id} follows the money.",
        reason=f"The owner of the account has reported the same theft in {same.city_case_id}.",
    )


async def close_if_followed(run: RunContext, case: Case, ref: str) -> bool:
    """Two cases about one transfer would freeze the money twice."""
    said = await everything_said(case.id)
    async with new_session() as db:
        earlier = await db.scalar(
            select(Case)
            .where(
                Case.run_id == run.run_id,
                Case.kind == "THEFT",
                Case.opened_at < case.opened_at,
                follows(ref),
            )
            .order_by(Case.opened_at)
            .limit(1)
        )
        if earlier is None:
            return False
        language = await _language_of(db, case.id)
        is_theirs = await _callers_own_the_money(db, case.id, said)
    await close(
        run,
        case,
        outcome="DUPLICATE",
        say=ALREADY_FOLLOWED if is_theirs else words.REPORT_RECEIVED,
        language=language,
        report=f"{case.summary} {earlier.city_case_id} already follows {ref}.",
        reason=f"{earlier.city_case_id} already follows {ref}.",
    )
    return True


ALREADY_FOLLOWED = Say(
    facts=[],
    bn="এই লেনদেনের অভিযোগ আমরা আগেই পেয়েছি এবং সেটি নিয়ে কাজ করেছি। নতুন করে কিছু করতে হবে না।",
    banglish="Ei transaction er ovijog amra agei peyechi ar sheta niye kaj korechi. Notun kore "
    "kichu korte hobe na.",
    en="We already have a report about this payment and have worked on it. You don't need to do "
    "anything more.",
)


async def _callers_own_the_money(db: AsyncSession, case_id: uuid.UUID, said: Understanding) -> bool:
    """Everybody in the case gets the same message, so one stranger is enough to say less."""
    from_account = await db.scalar(
        select(CaseTransfer.from_account)
        .join(
            Evidence,
            (Evidence.case_id == CaseTransfer.case_id) & (Evidence.evidence_id == CaseTransfer.ref),
        )
        .where(CaseTransfer.case_id == case_id, Evidence.info == REPORTED)
    )
    if from_account is None:
        # Nothing to give away. Otherwise the record decides: "my son sent me money, and it is
        # gone" is about the caller's own account, however a model reads it.
        return said.about != "SOMEONE_ELSES_ACCOUNT"
    accounts = await db.scalars(select(Message.customer_accounts).where(Message.case_id == case_id))
    return all(from_account in own for own in accounts)
