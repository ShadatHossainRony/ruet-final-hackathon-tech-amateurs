"""What one bank may read about the customers of another bank.

Every answer of the portal goes through Mask.clean, whatever it contains.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from app.phones import shorten_phones

_PREFIX_OF_BANK = {"BCB": "BC", "DOEL": "DW", "NEON": "NB", "OHB": "OH", "SKY": "SK"}
# People also write nb-4471 or NB 4471.
_ACCOUNT = re.compile(r"(?<![A-Za-z0-9])(BC|DW|NB|OH|SK)[-\s]?(\d{3,})(?!\d)", re.IGNORECASE)


@dataclass(frozen=True)
class Mask:
    """The view of one bank. Without a bank it is the view of our admin."""

    bank_id: str | None
    # Names of other banks' customers, and what to show instead.
    names: Mapping[str, str] = field(default_factory=dict)

    def clean[T: BaseModel](self, model: T) -> T:
        return type(model).model_validate(self._clean(model.model_dump()))

    def text(self, text: str) -> str:
        text = shorten_phones(text)
        for name, replacement in self.names.items():
            text = re.sub(re.escape(name), lambda _, new=replacement: new, text, flags=re.I)
        return _ACCOUNT.sub(self._account, text)

    def _account(self, account: re.Match[str]) -> str:
        prefix, digits = account[1].upper(), account[2]
        if self.bank_id is None or prefix == _PREFIX_OF_BANK[self.bank_id]:
            return account[0]
        return f"{prefix}-••{digits[-2:]}"

    def _clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self._clean(key): self._clean(part) for key, part in value.items()}
        if isinstance(value, list):
            return [self._clean(part) for part in value]
        return value
