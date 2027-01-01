"""Decides whether money is frozen. Plain arithmetic, so that an officer can follow it.

No single sign proves anything. A freeze needs signs of at least two kinds, and never
happens to an account that behaves like an honest shop or agent.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from app.city.models import Account
from app.documents.rules import CITY_TIME
from app.engine.tracing import CASH, Place
from app.engine.understanding import TRICKED

ENOUGH = 4
CERTAIN = 6
WEIGHT_OF_AN_OFFICER = 3
TOO_LITTLE = 1

_STORIES = {
    "CODE_SHARED": (2, "the caller was tricked into giving away a code"),
    "IMPERSONATION": (2, "somebody pretended to be a person or office the caller trusts"),
    "PRIZE_OR_JOB": (2, "the caller paid for a promised prize, job or profit"),
    "UNKNOWN_PAYMENT": (1, "the caller says they did not make the payment"),
    "SENT_BY_MISTAKE": (-3, "the caller sent the money themselves, by mistake"),
    "GOODS_DISPUTE": (-3, "the caller paid for goods or services"),
}


@dataclass(frozen=True)
class Sign:
    family: str  # STORY, RELATIONSHIP, FLOW, PROFILE, NETWORK, HONEST or OFFICER
    points: int
    text: str


@dataclass(frozen=True)
class Claim:
    """What the caller says, from the message and a later statement."""

    story: str
    has_statement: bool = False
    statement_is_clear: bool = True
    contradicts_itself: bool = False
    agrees_with_record: bool = False
    is_about_own_money: bool = True


@dataclass(frozen=True)
class Judgement:
    decision: str  # FREEZE, WAIT or NO_FREEZE
    confidence: str
    points: int
    signs: list[Sign]

    @property
    def reason(self) -> str:
        if not self.signs:
            return "Nothing speaks for or against a theft."
        texts = [f"{sign.text} ({sign.points:+})" for sign in self.signs]
        return "; ".join(texts)[:1].upper() + "; ".join(texts)[1:] + f". Total {self.points}."


def signs_of_claim(claim: Claim, earlier_payments: int | None) -> list[Sign]:
    signs = []
    if claim.story in _STORIES:
        signs.append(Sign("STORY", *_STORIES[claim.story]))
    if claim.agrees_with_record:
        signs.append(Sign("STORY", 1, "the amount in the message agrees with the record"))
    if claim.contradicts_itself:
        signs.append(Sign("STORY", -2, "the statement contradicts the message"))
    elif claim.has_statement and claim.statement_is_clear and claim.story in TRICKED:
        signs.append(Sign("STORY", 1, "the statement supports the message"))
    if not claim.is_about_own_money:
        signs.append(Sign("STORY", -1, "the money left an account of somebody else"))
    if earlier_payments == 0:
        signs.append(Sign("RELATIONSHIP", 1, "the two accounts never dealt before"))
    elif earlier_payments and earlier_payments >= 2:
        text = f"the caller had paid this account {earlier_payments} times before"
        signs.append(Sign("RELATIONSHIP", -3, text))
    return signs


def signs_of_account(place: Place, now: datetime) -> list[Sign]:
    return [*_flow(place, now), *_profile(place, now), *_network(place), *honest_signs(place, now)]


def _flow(place: Place, now: datetime) -> list[Sign]:
    signs = []
    arrived = sum(arrival.stolen for arrival in place.arrivals.values())
    soon = place.first_arrival + timedelta(minutes=60)
    gone = taken_out = 0
    for transfer, parts in place.flow.moved:
        part = sum(part for ref, part in parts.items() if ref in place.arrivals)
        gone += part if transfer.at <= soon else 0
        taken_out += part if CASH in (transfer.other, transfer.other_bank) else 0
    if gone >= 0.8 * arrived:
        signs.append(Sign("FLOW", 2, "most of the money left again within an hour"))
    if taken_out:
        signs.append(Sign("FLOW", 1, "money was taken out as cash after it arrived"))
    week_ago = now - timedelta(days=7)
    before = {t.other for t in place.transfers if t.dir == "IN" and t.at < week_ago}
    new = {
        t.other
        for t in place.transfers
        if t.dir == "IN" and t.at >= week_ago and t.other not in {None, CASH, *before}
    }
    # A shop has new customers every day, so there this says nothing.
    if len(new) >= 3 and place.account.type not in ("BUSINESS", "AGENT"):
        text = "at least three people paid this account for the first time in the last seven days"
        signs.append(Sign("FLOW", 2, text))
    return signs


def _profile(place: Place, now: datetime) -> list[Sign]:
    account, signs = place.account, []
    if (now.date() - account.opened).days <= 90:
        signs.append(Sign("PROFILE", 1, "the account is less than 90 days old"))
    changed = day_of(account.sim_changed)
    if changed and (now - changed).days <= 7:
        signs.append(Sign("PROFILE", 1, "its SIM card was changed in the last seven days"))
    *earlier, latest = _monthly_income(account)
    if earlier and latest > 3 * max(median(earlier), 1):
        signs.append(Sign("PROFILE", 1, "it received far more this month than it usually does"))
    return signs


def _monthly_income(account: Account) -> list[int]:
    """The oldest first. The last one is the month that has just begun."""
    months = sorted(account.monthly, key=lambda month: month.month)
    return [month.money_in for month in months] or [0]


def _network(place: Place) -> list[Sign]:
    if not place.others:
        return []
    return [Sign("NETWORK", 3, "stolen money of another customer reached this account too")]


def honest_signs(place: Place, now: datetime) -> list[Sign]:
    account = place.account
    if (now.date() - account.opened).days <= 90:
        return []
    *earlier, latest = _monthly_income(account)
    busy = [amount for amount in earlier if amount > 0]
    steady = len(busy) >= 4 and latest <= 3 * median(busy)
    if account.type == "BUSINESS" and steady:
        return [Sign("HONEST", -3, "it is a business with steady income over months")]
    passes_on = sum(month.money_out > 0 for month in account.monthly) >= 4
    if account.type == "AGENT" and steady and passes_on:
        return [Sign("HONEST", -2, "it is an agent, where money always goes in and out")]
    return []


def what_speaks_for_it(place: Place, now: datetime) -> str:
    """For an account that nobody reported. An officer there wants to know why."""
    signs = [*_flow(place, now), *_profile(place, now), *_network(place)]
    texts = "; ".join(sign.text for sign in signs)
    return f"What speaks for it: {texts}." if texts else "It shows no other sign of a theft."


def why_spared(place: Place, now: datetime) -> str | None:
    """Money that was spent honestly is not frozen at the person who earned it.

    For accounts after the first one. Nobody reported them, so they need a sign of their own.
    """
    if honest_signs(place, now):
        return "It behaves like an honest shop or agent, with steady income over months."
    if any(sign.points > 1 for sign in [*_flow(place, now), *_network(place)]):
        return None
    if place.account.type == "BUSINESS":
        return "It is a business that may have sold something honestly."
    if _was_paid_before(place):
        return "The same payer had paid it before, like rent or a salary."
    return None


def _was_paid_before(place: Place) -> bool:
    payers = {t.other for t in place.transfers if t.ref in place.arrivals and t.other}
    return any(
        (t.ref in place.arrivals and t.dealt_before)
        or (t.dir == "IN" and t.other in payers and t.at < place.first_arrival)
        for t in place.transfers
    )


def sign_of_correction(bank_id: str, right_answer: str) -> Sign:
    """It changes how sure we are. An honest shop, a bank's rule and missing evidence stay."""
    for_it = right_answer in ("FREEZE", "RELEASE")
    points = WEIGHT_OF_AN_OFFICER if for_it else -WEIGHT_OF_AN_OFFICER
    return Sign("OFFICER", points, f"an officer of {bank_id} corrected us in a similar case")


def judge(signs: list[Sign], has_statement: bool) -> Judgement:
    points = sum(sign.points for sign in signs)
    # An officer's word changes how sure we are, but it is no sign in this case.
    families = {sign.family for sign in signs if sign.points > 0} - {"OFFICER"}
    is_honest = any(sign.family == "HONEST" for sign in signs)
    if points >= ENOUGH and len(families) >= 2 and not is_honest:
        confidence = "HIGH" if points >= CERTAIN else "MEDIUM"
        return Judgement("FREEZE", confidence, points, signs)
    if not has_statement:
        return Judgement("WAIT", "LOW", points, signs)
    if points <= TOO_LITTLE:
        return Judgement("NO_FREEZE", "MEDIUM", points, signs)
    return Judgement("NO_FREEZE", "LOW", points, signs)


def features(judgement: Judgement, story: str, account: Account, now: datetime) -> dict:
    """What similar cases are compared by, when an officer has corrected a decision."""
    texts = {sign.text for sign in judgement.signs}
    days = (now.date() - account.opened).days
    return {
        "decision": "FREEZE" if judgement.decision == "FREEZE" else "NO_FREEZE",
        "case_kind": "THEFT",
        "how": story,
        "account_type": account.type,
        "account_age": "UNDER_90_DAYS"
        if days <= 90
        else "UNDER_3_YEARS"
        if days < 3 * 365
        else "OLDER",
        "moved_on_fast": "most of the money left again within an hour" in texts,
        "dealt_before": any(s.family == "RELATIONSHIP" and s.points < 0 for s in judgement.signs),
    }


def day_of(text: str | None) -> datetime | None:
    try:
        found = datetime.fromisoformat(text) if text else None
    except ValueError:
        return None
    return found.replace(tzinfo=CITY_TIME) if found and found.tzinfo is None else found
