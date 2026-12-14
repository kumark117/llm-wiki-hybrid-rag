"""List prices (USD per million tokens, input / output; checked 13 Dec 2026 in the design). Re-check before budgeting."""
from __future__ import annotations

from app.domain.models import Usage

PRICES = {"claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0), "claude-haiku-5-5": (0.10, 0.50)}


def cost_usd(model: str, usage: Usage) -> float:
    """Estimated cost; thinking tokens bill as output. Unknown models cost 0 (fake adapters)."""
    p = PRICES.get(model)
    if p is None:
        return 0.0
    return (usage.input_tokens * p[0] + (usage.output_tokens + usage.thinking_tokens) * p[1]) / 1_000_000


def estimate_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    return cost_usd(model, Usage(input_tokens=input_tokens, output_tokens=output_tokens))

VOYAGE_EMBED_USD_PER_M = 0.30  # ASSUMED (deliberately high); check Voyage's current price list
VOYAGE_RERANK_USD_PER_M = 0.10  # ASSUMED (deliberately high)


def embedding_usd(tokens: int) -> float:
    """Estimated embedding cost (an assumption, not a quote)."""
    return tokens * VOYAGE_EMBED_USD_PER_M / 1_000_000
