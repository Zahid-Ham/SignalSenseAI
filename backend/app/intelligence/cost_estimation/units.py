"""Unit-safe Decimal financial arithmetic and byte/time conversions."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

DECIMAL_KB = Decimal("1000")
DECIMAL_MB = Decimal("1000000")
DECIMAL_GB = Decimal("1000000000")

BINARY_KIB = Decimal("1024")
BINARY_MIB = Decimal("1048576")
BINARY_GIB = Decimal("1073741824")

MILLION = Decimal("1000000")
SECONDS_PER_DAY = Decimal("86400")

SUPPORTED_CURRENCIES = frozenset({"USD", "EUR", "GBP", "INR", "JPY", "CAD", "AUD"})


def to_decimal(value: Decimal | int | float | str, *, field_name: str = "value") -> Decimal:
    """Convert numeric input to a finite Decimal without float binary rounding surprises."""
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be boolean.")
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{field_name} must be finite, got {value!r}.")
        dec = Decimal(str(value))
    elif isinstance(value, str):
        try:
            dec = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal for {field_name}: {value!r}") from exc
    else:
        raise ValueError(f"Unsupported type for {field_name}: {type(value).__name__}")

    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite.")
    return dec


def require_non_negative(
    value: Decimal | int | float | str, *, field_name: str = "value"
) -> Decimal:
    """Validate and return a non-negative finite Decimal."""
    dec = to_decimal(value, field_name=field_name)
    if dec < Decimal("0"):
        raise ValueError(f"{field_name} must be non-negative, got {dec}.")
    return dec


def require_fraction(
    value: Decimal | int | float | str, *, field_name: str = "fraction"
) -> Decimal:
    """Validate and return a Decimal in [0, 1]."""
    dec = to_decimal(value, field_name=field_name)
    if dec < Decimal("0") or dec > Decimal("1"):
        raise ValueError(f"{field_name} must be between 0 and 1 inclusive, got {dec}.")
    return dec


def validate_currency_code(code: str) -> str:
    """Validate an ISO-style 3-letter currency code."""
    cleaned = code.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError(f"Currency code must be a 3-letter alphabetic code, got {code!r}.")
    return cleaned


def bytes_to_decimal_gb(num_bytes: Decimal | int | float) -> Decimal:
    """Convert bytes to decimal gigabytes (1 GB = 1,000,000,000 bytes)."""
    b = require_non_negative(num_bytes, field_name="bytes")
    return b / DECIMAL_GB


def bytes_to_binary_gib(num_bytes: Decimal | int | float) -> Decimal:
    """Convert bytes to binary gibibytes (1 GiB = 1,073,741,824 bytes)."""
    b = require_non_negative(num_bytes, field_name="bytes")
    return b / BINARY_GIB


def count_to_millions(count: Decimal | int | float) -> Decimal:
    """Convert an item count into millions of units."""
    c = require_non_negative(count, field_name="count")
    return c / MILLION


def round_money(amount: Decimal, places: int = 4) -> Decimal:
    """Round a monetary Decimal at a reporting boundary using ROUND_HALF_UP."""
    quant = Decimal("1") if places == 0 else Decimal(f"1e-{places}")
    return amount.quantize(quant, rounding=ROUND_HALF_UP)


def project_quantity(
    observed_quantity: Decimal,
    *,
    observation_seconds: Decimal,
    projection_seconds: Decimal,
) -> Decimal:
    """Project an observed quantity linearly over a target duration."""
    if observation_seconds <= Decimal("0"):
        raise ValueError("observation_seconds must be positive.")
    if projection_seconds < Decimal("0"):
        raise ValueError("projection_seconds must be non-negative.")
    return (observed_quantity * projection_seconds) / observation_seconds
