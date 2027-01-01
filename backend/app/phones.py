"""Finds phone numbers in any text, so that logs and pages can hide them."""

import re
from collections.abc import Callable

# Also dashes of other lengths, and characters that nobody sees, such as a zero-width space.
_SEPARATOR = r"[\s().,/_+\-\u2010-\u2015\u2212\u00ad\u200b-\u200f\u2060\ufeff]{0,3}"
# The city writes some phones with hidden digits, such as 01XXX-220871.
# \d also matches Bangla digits, but the fixed digits need both forms.
_PHONE = re.compile(
    rf"(?<!\d)(?:(?:(?:\+|[0০]{{2}}){_SEPARATOR})?[8৮]{_SEPARATOR}[8৮]{_SEPARATOR})?"
    rf"[0০]{_SEPARATOR}[1১](?:{_SEPARATOR}[\dXx]){{9}}(?!\d)"
)


def replace_phones(text: str, replacement: str | Callable[[re.Match[str]], str]) -> str:
    return _PHONE.sub(replacement, text)


def shorten_phones(text: str) -> str:
    """Keeps the last two digits, enough to compare two numbers by eye."""
    return replace_phones(text, lambda phone: "•••" + phone[0][-2:])
