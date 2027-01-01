"""US dollars per million tokens, from GET https://api.tokens.bd/v1/models on 1 January 2027."""

from decimal import Decimal
from typing import NamedTuple


class Price(NamedTuple):
    input: Decimal
    output: Decimal


PRICES = {
    "claude-haiku-5-5": Price(Decimal("0.12"), Decimal("0.55")),
    "openai/gpt-6-luna": Price(Decimal("0.09"), Decimal("0.36")),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price = PRICES[model]
    return (input_tokens * price.input + output_tokens * price.output) / 1_000_000
