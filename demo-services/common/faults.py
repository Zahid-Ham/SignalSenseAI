"""Bounded local-only fault and telemetry-noise controls for demo microservices."""

import asyncio
import re
from typing import Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

FaultMode = Literal["none", "technical_error", "payment_decline", "slow", "timeout_simulation"]
NoiseMode = Literal["none", "high_cardinality", "repetitive_logs", "all"]

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class FaultDirective(BaseModel):
    """Validated per-request fault and noise directive."""

    fault_mode: FaultMode = "none"
    latency_ms: int = Field(default=0, ge=0, le=10000)
    noise_mode: NoiseMode = "none"


def validate_correlation_id(raw_value: str | None) -> str | None:
    """Return a safe correlation ID or None if absent/invalid."""
    if not raw_value:
        return None
    candidate = raw_value.strip()
    if _REQUEST_ID_PATTERN.fullmatch(candidate):
        return candidate
    return None


def enforce_fault_bounds(
    directive: FaultDirective,
    *,
    fault_controls_enabled: bool,
    max_latency_ms: int,
) -> FaultDirective:
    """Validate that a fault directive is permitted and within configured bounds."""
    has_fault = directive.fault_mode != "none" or directive.latency_ms > 0
    if has_fault and not fault_controls_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Fault controls are disabled in this demo environment.",
        )
    if directive.latency_ms > max_latency_ms:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Requested latency_ms exceeds maximum allowed ({max_latency_ms} ms).",
        )
    return directive


async def apply_bounded_delay(latency_ms: int, max_latency_ms: int) -> None:
    """Apply a non-blocking bounded delay in async handlers."""
    clamped = max(0, min(latency_ms, max_latency_ms))
    if clamped > 0:
        await asyncio.sleep(clamped / 1000.0)
