"""What we tell a caller. These texts are fixed, because a model once told a caller that
frozen money was lost. No check of the numbers would have noticed.
"""

import re
from dataclasses import dataclass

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
    """One text, in every language that callers use."""

    bn: str
    banglish: str
    en: str

    def fixed(self, language: str) -> str:
        return {"bn": self.bn, "en": self.en}.get(language, self.banglish)


RECEIVED = Say(
    bn="আপনার বার্তা আমরা পেয়েছি। আরও সাহায্য লাগলে বিস্তারিত লিখুন বা আপনার ব্যাংকের শাখায় কথা বলুন।",
    banglish="Apnar message amra peyechi. Aro help lagle details likhun ba apnar bank er "
    "branch e kotha bolun.",
    en="We have received your message. If you need more help, please write the details or talk "
    "to your bank's branch.",
)
ONLY_THE_OWNER = Say(
    bn="অ্যাকাউন্টের তথ্য আমরা শুধু তার মালিককে দিতে পারি। মালিক নিজের লগইন থেকে আমাদের লিখতে পারেন।",
    banglish="Account er tothyo amra shudhu tar malik ke dite pari. Malik nijer login theke "
    "amader likhte paren.",
    en="We can only talk about an account with its owner. The owner can write to us from their "
    "own login.",
)
REPORT_RECEIVED = Say(
    bn="আপনার অভিযোগ আমরা পেয়েছি। অ্যাকাউন্টের তথ্য আমরা শুধু তার মালিককে দিতে পারি। মালিক নিজের "
    "লগইন থেকে আমাদের লিখতে পারেন।",
    banglish="Apnar ovijog amra peyechi. Account er tothyo amra shudhu tar malik ke dite pari. "
    "Malik nijer login theke amader likhte paren.",
    en="We have received your report. We can only talk about an account with its owner. The owner "
    "can write to us from their own login.",
)
NOT_RELEASED = Say(
    bn="আপনার অনুরোধ আমরা পেয়েছি, কিন্তু প্রয়োজনীয় যাচাই শেষ হয়নি। তাই কিছু ছাড়তে পারিনি। "
    "পরিচয়পত্র ও টাকার উৎসের কাগজ নিয়ে আপনার ব্যাংকের শাখায় যোগাযোগ করুন।",
    banglish="Apnar onurodh amra peyechi, kintu dorkari jachai shesh hoyni. Tai kichu charte "
    "parini. Porichoypotro ar takar utsher kagoj niye apnar bank er branch e jogajog korun.",
    en="We have received your request, but could not complete the checks it needs, so we have "
    "not released anything. Please take your ID and papers about where the money came from to "
    "your bank's branch.",
)
NOT_CONFIRMED = Say(
    bn="আপনার অনুরোধ আমরা যাচাই করেছি, কিন্তু টাকার উৎস নিশ্চিত করতে পারিনি। তাই ফ্রিজ এখনো আছে। "
    "পরিচয়পত্র ও টাকার উৎসের কাগজ নিয়ে আপনার ব্যাংকের শাখায় যোগাযোগ করুন।",
    banglish="Apnar onurodh amra jachai korechi, kintu takar utsho nishchit korte parini. Tai "
    "freeze ekhono ache. Porichoypotro ar takar utsher kagoj niye apnar bank er branch e "
    "jogajog korun.",
    en="We have checked your request, but could not confirm where the money came from, so the "
    "freeze stays. Please take your ID and papers about the money to your bank's branch.",
)
COURT = Say(
    bn="আদালতের আদেশ আদালত নিজেই ব্যাংকের আইন বিভাগে পাঠায়। আমরা কপি বা বার্তার ভিত্তিতে কোনো "
    "অ্যাকাউন্ট আটকাতে বা খুলতে পারি না।",
    banglish="Court er order court nijei bank er legal office e pathay. Copy ba message diye amra "
    "kono account atkate ba khulte pari na.",
    en="A court sends its order to the bank's legal office itself. We can't hold or release an "
    "account because of a copy or a message.",
)
DISPUTE = Say(
    bn="পণ্য বা পাওনা নিয়ে বিরোধ হলে আমরা কারও টাকা আটকাতে পারি না। আগে বিক্রেতার সঙ্গে কথা বলুন, "
    "সমাধান না হলে ব্যাংকে অভিযোগ করতে পারেন।",
    banglish="Ponno ba paona niye jhamela hole amra karo taka atkate pari na. Age bikretar shathe "
    "kotha bolun, shomadhan na hole bank e complaint korte paren.",
    en="We can't freeze money because of a quarrel over goods or a debt. Please talk to the "
    "seller first. If that doesn't help, you can make a complaint at your bank.",
)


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
    return f"{amount:,} Tk"
