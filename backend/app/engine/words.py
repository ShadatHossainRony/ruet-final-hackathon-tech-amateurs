"""What we tell a caller. The model writes it from facts that the caller may know.

If it can't, or if it says something that we didn't give it, we use a fixed text.
"""

import re
import uuid
from dataclasses import dataclass, field

from app.llm import client as llm

SYSTEM = """You write one short reply from a bank to a customer, in the customer's language:
bn is Bangla letters, banglish is Bangla in Latin letters, en is English. For mixed, use banglish.
Be kind, clear and honest, in 2 to 5 short sentences. No greeting formulas, no headings.
Use only the facts you get. Never add a number, name, time, account or promise of your own.
If money could not be saved, say so plainly. Never ask for a PIN, password or code."""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reply"],
    "properties": {"reply": {"type": "string", "minLength": 5, "maxLength": 1200}},
}

# What we can ask a caller for, as an officer reads it.
ASKED_FOR = {
    "TRANSACTION_ID": "the id of the transfer",
    "AMOUNT_AND_TIME": "how much it was, and when",
    "RECIPIENT": "who got the money",
    "PAYMENT_PROOF": "a receipt",
    "ONE_TIME_CODE": "the one-time code",
    "RECENT_ACTIVITY": "what happened on the account recently",
    "POLICE_REPORT": "the police report",
    "HOW_IT_HAPPENED": "how it happened",
    "SOURCE_OF_MONEY": "where the money came from",
}

SHORTEST_WAIT = 3  # seconds. With less, the fixed text is safer

_ACCOUNT = re.compile(r"\b(?:BC|DW|NB|OH|SK)-\d+", re.IGNORECASE)
_BIG_NUMBER = re.compile(r"\d[\d,]{2,}")
_LATIN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


@dataclass(frozen=True)
class Say:
    """Facts for the model, and what we say without it."""

    facts: list[str]
    bn: str
    banglish: str
    en: str
    question: str | None = None  # what the customer wrote, if the reply has to answer it
    allowed: list[str] = field(default_factory=list)  # other sources of numbers and accounts

    def fixed(self, language: str) -> str:
        return {"bn": self.bn, "en": self.en}.get(language, self.banglish)


RECEIVED = Say(
    facts=[],
    bn="আপনার বার্তা আমরা পেয়েছি। আরও সাহায্য লাগলে বিস্তারিত লিখুন বা আপনার ব্যাংকের শাখায় কথা বলুন।",
    banglish="Apnar message amra peyechi. Aro help lagle details likhun ba apnar bank er "
    "branch e kotha bolun.",
    en="We have received your message. If you need more help, please write the details or talk "
    "to your bank's branch.",
)
ONLY_THE_OWNER = Say(
    facts=[],
    bn="অ্যাকাউন্টের তথ্য আমরা শুধু তার মালিককে দিতে পারি। মালিক নিজের লগইন থেকে আমাদের লিখতে পারেন।",
    banglish="Account er tothyo amra shudhu tar malik ke dite pari. Malik nijer login theke "
    "amader likhte paren.",
    en="We can only talk about an account with its owner. The owner can write to us from their "
    "own login.",
)
REPORT_RECEIVED = Say(
    facts=[],
    bn="আপনার অভিযোগ আমরা পেয়েছি। অ্যাকাউন্টের তথ্য আমরা শুধু তার মালিককে দিতে পারি। মালিক নিজের "
    "লগইন থেকে আমাদের লিখতে পারেন।",
    banglish="Apnar ovijog amra peyechi. Account er tothyo amra shudhu tar malik ke dite pari. "
    "Malik nijer login theke amader likhte paren.",
    en="We have received your report. We can only talk about an account with its owner. The owner "
    "can write to us from their own login.",
)
NOT_RELEASED = Say(
    facts=[],
    bn="আপনার অনুরোধ আমরা পেয়েছি, কিন্তু প্রয়োজনীয় যাচাই শেষ হয়নি। তাই কিছু ছাড়তে পারিনি। "
    "পরিচয়পত্র ও টাকার উৎসের কাগজ নিয়ে আপনার ব্যাংকের শাখায় যোগাযোগ করুন।",
    banglish="Apnar onurodh amra peyechi, kintu dorkari jachai shesh hoyni. Tai kichu charte "
    "parini. Porichoypotro ar takar utsher kagoj niye apnar bank er branch e jogajog korun.",
    en="We have received your request, but could not complete the checks it needs, so we have "
    "not released anything. Please take your ID and papers about where the money came from to "
    "your bank's branch.",
)
NOT_CONFIRMED = Say(
    facts=[],
    bn="আপনার অনুরোধ আমরা যাচাই করেছি, কিন্তু টাকার উৎস নিশ্চিত করতে পারিনি। তাই ফ্রিজ এখনো আছে। "
    "পরিচয়পত্র ও টাকার উৎসের কাগজ নিয়ে আপনার ব্যাংকের শাখায় যোগাযোগ করুন।",
    banglish="Apnar onurodh amra jachai korechi, kintu takar utsho nishchit korte parini. Tai "
    "freeze ekhono ache. Porichoypotro ar takar utsher kagoj niye apnar bank er branch e "
    "jogajog korun.",
    en="We have checked your request, but could not confirm where the money came from, so the "
    "freeze stays. Please take your ID and papers about the money to your bank's branch.",
)
COURT = Say(
    facts=[],
    bn="আদালতের আদেশ আদালত নিজেই ব্যাংকের আইন বিভাগে পাঠায়। আমরা কপি বা বার্তার ভিত্তিতে কোনো "
    "অ্যাকাউন্ট আটকাতে বা খুলতে পারি না।",
    banglish="Court er order court nijei bank er legal office e pathay. Copy ba message diye amra "
    "kono account atkate ba khulte pari na.",
    en="A court sends its order to the bank's legal office itself. We can't hold or release an "
    "account because of a copy or a message.",
)
DISPUTE = Say(
    facts=[],
    bn="পণ্য বা পাওনা নিয়ে বিরোধ হলে আমরা কারও টাকা আটকাতে পারি না। আগে বিক্রেতার সঙ্গে কথা বলুন, "
    "সমাধান না হলে ব্যাংকে অভিযোগ করতে পারেন।",
    banglish="Ponno ba paona niye jhamela hole amra karo taka atkate pari na. Age bikretar shathe "
    "kotha bolun, shomadhan na hole bank e complaint korte paren.",
    en="We can't freeze money because of a quarrel over goods or a debt. Please talk to the "
    "seller first. If that doesn't help, you can make a complaint at your bank.",
)


async def write(
    say: Say,
    language: str,
    *,
    run_id: uuid.UUID,
    case_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    timeout_s: float = 30,
) -> str:
    if not say.facts or timeout_s < SHORTEST_WAIT:
        return say.fixed(language)
    parts = [f"Language: {language}", "Facts:", *(f"- {fact}" for fact in say.facts)]
    if say.question:
        parts += ["The customer wrote:", say.question]
    result = await llm.complete(
        llm.LLMRequest(
            purpose="write_reply",
            system=SYSTEM,
            user="\n".join(parts),
            schema=SCHEMA,
            run_id=run_id,
            case_id=case_id,
            message_id=message_id,
            timeout_s=timeout_s,
        )
    )
    if result.status == "OK" and stays_with_the_facts(
        result.data["reply"], [*say.facts, *say.allowed]
    ):
        return result.data["reply"]
    return say.fixed(language)


def stays_with_the_facts(reply: str, facts: list[str]) -> bool:
    """Accounts and larger numbers must come from us. This catches invented amounts."""
    known = " ".join(facts).translate(_LATIN_DIGITS)
    text = reply.translate(_LATIN_DIGITS)
    accounts = {account.upper() for account in _ACCOUNT.findall(known)}
    if any(account.upper() not in accounts for account in _ACCOUNT.findall(text)):
        return False
    return numbers_in(reply) <= numbers_in(known)


def numbers_in(text: str) -> set[str]:
    """Of three digits or more, without commas. Bangla digits count too."""
    found = _BIG_NUMBER.findall(text.translate(_LATIN_DIGITS))
    return {number.replace(",", "") for number in found}


def in_words(code: str) -> str:
    """EVIDENCE_MISSING becomes: evidence missing."""
    return ASKED_FOR.get(code, code.replace("_", " ").lower())


def taka(amount: int) -> str:
    """1,30,000 Tk: as people here write it, and as the portal shows it."""
    thousands, rest = divmod(amount, 1000)
    if not thousands:
        return f"{rest} Tk"
    groups = []
    while thousands:
        thousands, group = divmod(thousands, 100)
        groups.insert(0, f"{group:02}" if thousands else str(group))
    return f"{','.join(groups)},{rest:03} Tk"
