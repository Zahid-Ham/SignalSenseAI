"""Decimal-safe telemetry budget manager consuming Command 10 cost intelligence."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

from app.intelligence.budget_governor.config import BudgetConfig


class BudgetEvaluation(BaseModel):
    """Transparent financial & budget-pressure assessment (never overrides diagnostics)."""

    available: bool
    currency: str = "USD"
    monthly_budget_usd: str
    projected_monthly_cost_usd: str | None = None
    estimated_monthly_savings_usd: str | None = None
    budget_utilisation_pct: float | None = None
    projected_overrun_usd: str | None = None
    warning_triggered: bool = False
    overrun_detected: bool = False
    budget_exception_active: bool = False
    cost_freshness_seconds: float | None = None
    cost_stale: bool = False
    provenance_note: str = (
        "Projected costs use illustrative pricing assumptions, not provider invoices."
    )
    warnings: list[str] = Field(default_factory=list)


def evaluate_budget(
    *,
    budget: BudgetConfig,
    projected_monthly_cost: Decimal | None,
    estimated_monthly_savings: Decimal | None,
    cost_created_at: datetime | None,
    health_state: str,
    now: datetime,
    max_cost_age_seconds: int = 3600,
) -> BudgetEvaluation:
    """Evaluate budget utilisation and record budget exceptions during incidents."""
    warnings: list[str] = []
    if projected_monthly_cost is None:
        return BudgetEvaluation(
            available=False,
            currency=budget.currency,
            monthly_budget_usd=str(budget.monthly_budget_usd.quantize(Decimal("0.01"))),
            warnings=["Cost snapshot unavailable; budget pressure unknown."],
        )

    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    age_sec: float | None = None
    cost_stale = False
    if cost_created_at is not None:
        c_utc = (
            cost_created_at.replace(tzinfo=UTC)
            if cost_created_at.tzinfo is None
            else cost_created_at.astimezone(UTC)
        )
        age_sec = round(max(0.0, (now_utc - c_utc).total_seconds()), 2)
        cost_stale = age_sec > max_cost_age_seconds
        if cost_stale:
            warnings.append(f"Cost estimate is stale ({age_sec:.0f}s > {max_cost_age_seconds}s).")

    util_pct = float(
        (projected_monthly_cost / budget.monthly_budget_usd * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    )
    overrun = max(Decimal("0.00"), projected_monthly_cost - budget.monthly_budget_usd)
    overrun_detected = overrun > Decimal("0.00")
    warning_triggered = util_pct >= budget.warning_threshold_pct
    # During incident/degraded/recovering/unknown, budget overrun is a temporary exception
    budget_exception = overrun_detected and health_state in {
        "incident",
        "degraded",
        "recovering",
        "unknown",
    }
    if budget_exception:
        warnings.append(
            f"Temporary budget exception active: projected cost {projected_monthly_cost} "
            f"exceeds budget {budget.monthly_budget_usd} during {health_state} state; "
            "diagnostic visibility is prioritised."
        )

    return BudgetEvaluation(
        available=True,
        currency=budget.currency,
        monthly_budget_usd=str(budget.monthly_budget_usd.quantize(Decimal("0.01"))),
        projected_monthly_cost_usd=str(projected_monthly_cost.quantize(Decimal("0.0001"))),
        estimated_monthly_savings_usd=(
            str(estimated_monthly_savings.quantize(Decimal("0.0001")))
            if estimated_monthly_savings is not None
            else None
        ),
        budget_utilisation_pct=util_pct,
        projected_overrun_usd=str(overrun.quantize(Decimal("0.0001"))),
        warning_triggered=warning_triggered,
        overrun_detected=overrun_detected,
        budget_exception_active=budget_exception,
        cost_freshness_seconds=age_sec,
        cost_stale=cost_stale,
        warnings=warnings,
    )
