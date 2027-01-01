"""The models we use. US dollars per million tokens, from GET /v1/models on 1 January 2027."""

from decimal import Decimal
from typing import NamedTuple


class Model(NamedTuple):
    input: Decimal
    cached_input: Decimal
    output: Decimal
    effort: str | None = None  # how much it thinks before it answers, if we can choose
    thinking_tokens: int = 0  # room for that, because thinking counts as output


MODELS = {
    "openai/gpt-5.6-luna": Model(Decimal("0.5"), Decimal("0.2"), Decimal("3"), "none", 1000),
    "openai/gpt-6.3-astra": Model(Decimal("4"), Decimal("0.4"), Decimal("20"), "low", 3000),
    "openai/gpt-6-luna": Model(Decimal("0.09"), Decimal("0.011"), Decimal("0.36"), "none", 1000),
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
