from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from app.core.config import settings

COST_QUANTUM = Decimal("0.00000001")
TOKENS_PER_MILLION = Decimal("1000000")


def quantize_cost(value: Decimal) -> Decimal:
    return value.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def calculate_cost(
    input_tokens: int,
    output_tokens: int,
    input_price: Decimal,
    output_price: Decimal,
) -> Decimal:
    """Calculate cost from token counts and a per-million-token price snapshot."""
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("Token counts cannot be negative")
    if input_price < 0 or output_price < 0:
        raise ValueError("Model prices cannot be negative")

    return quantize_cost(
        (
            Decimal(input_tokens) * input_price
            + Decimal(output_tokens) * output_price
        )
        / TOKENS_PER_MILLION
    )


def calculate_reservation_cost(
    input_tokens: int,
    output_tokens: int,
    input_price: Decimal,
    output_price: Decimal,
) -> Decimal:
    """Cost reserved before a provider call, including a safety buffer."""
    return quantize_cost(
        calculate_cost(
            input_tokens,
            output_tokens,
            input_price,
            output_price,
        )
        * settings.RESERVATION_BUFFER
    )


def validate_token_counts(input_tokens: int, output_tokens: int) -> None:
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("Token counts cannot be negative")
    if input_tokens > settings.MAX_INPUT_TOKENS:
        raise ValueError("Input token count exceeds configured limit")
    if output_tokens > settings.MAX_OUTPUT_TOKENS:
        raise ValueError("Output token count exceeds configured limit")
