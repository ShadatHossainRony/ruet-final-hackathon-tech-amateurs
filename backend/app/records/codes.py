"""One-time codes. We keep only a proof, so nobody can read a code in our database."""

import hashlib
import hmac
import re
import unicodedata
from typing import Any

from app.config import get_settings

HIDDEN = "[the answer to a one-time code]"

# Callers also write 569-847 or ৫৬৯৮৪৭.
_NUMBER = re.compile(r"\d+")
_NUMBER_WITH_GAPS = re.compile(r"\d(?:[\s-]?\d)+")


def hide_code(result: dict[str, Any]) -> dict[str, Any]:
    """The result of SEND_CODE without the code and the phone. Other results stay as they are."""
    if "code" not in result:
        return result
    return {"code_proof": _prove(result["code"])}


def says_code(answer: str, code_proof: str) -> bool:
    """Whether the caller's answer contains the code that we sent."""
    numbers = _NUMBER.findall(answer) + _NUMBER_WITH_GAPS.findall(answer)
    return any(hmac.compare_digest(_prove(number), code_proof) for number in numbers)


def _prove(code: str) -> str:
    digits = "".join(str(unicodedata.digit(c)) for c in code if c.isdigit())
    key = get_settings().city_key.get_secret_value()
    return hmac.new(key.encode(), digits.encode(), hashlib.sha256).hexdigest()
