"""The model we use. US dollars per million tokens, from GET /v1/models on 1 January 2027."""

from decimal import Decimal
from typing import NamedTuple


class Model(NamedTuple):
    input: Decimal
    cached_input: Decimal
    output: Decimal


MODELS = {
    "claude-haiku-5-5": Model(Decimal("0.12"), Decimal("0.3"), Decimal("0.55")),
}


def cost_usd(name: str, input_tokens: int, cached_tokens: int, output_tokens: int) -> Decimal:
    """The input tokens include the cached ones."""
    model = MODELS[name]
    return (
        (input_tokens - cached_tokens) * model.input
        + cached_tokens * model.cached_input
        + output_tokens * model.output
    ) / 1_000_000
