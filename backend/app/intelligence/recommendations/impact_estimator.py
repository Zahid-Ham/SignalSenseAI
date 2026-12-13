"""Financial and telemetry impact estimation reusing Command 10 savings logic."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.intelligence.cost_estimation.models import CostSnapshotDomain
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.savings_estimator import SavingsEstimator
from app.intelligence.recommendations.thresholds import RecommendationThresholds


class ImpactEstimator:
    """Computes projected telemetry and financial impact per finding using Command 10."""

    def __init__(self, thresholds: RecommendationThresholds) -> None:
        self._t = thresholds
        self._savings = SavingsEstimator()

    def estimate_for_finding(
        self,
        *,
        finding: dict[str, Any],
        cost_snapshot: CostSnapshotDomain | None,
        pricing: PricingProfileSpec | None,
        is_protected: bool,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Return (observed_quantities, projected_quantities, financial_impact)."""
        sig = str(finding.get("signal_type") or "")
        meas = finding.get("observed_measurements") or {}
        observed: dict[str, Any] = dict(meas)
        projected: dict[str, Any] = {}

        if sig == "metrics":
            proj_s = meas.get("projected_series_count_without_label")
            red = int(meas.get("potential_series_reduction") or 0)
            if proj_s is not None:
                projected = {
                    "projected_series_count": int(proj_s),
                    "potential_series_reduction": red,
                    "reduction_unit": "series",
                }
        elif sig == "logs":
            occ = int(meas.get("group_occurrences_in_sample") or 0)
            frac = Decimal(str(self._t.default_log_reduction_fraction))
            red_occ = int((Decimal(occ) * frac).to_integral_value())
            projected = {
                "hypothetical_reduction_fraction": float(frac),
                "projected_sample_records_reduced": red_occ,
                "projected_sample_records_retained": max(0, occ - red_occ),
                "reduction_unit": "log_records_in_sample",
            }
        elif sig == "traces":
            cnt = int(meas.get("group_trace_count") or 0)
            ret_frac = Decimal(str(self._t.default_healthy_trace_retention_fraction))
            ret_cnt = max(1, int((Decimal(cnt) * ret_frac).to_integral_value())) if cnt > 0 else 0
            projected = {
                "hypothetical_retention_fraction": float(ret_frac),
                "projected_sample_traces_retained": ret_cnt,
                "projected_sample_traces_reduced": max(0, cnt - ret_cnt),
                "reduction_unit": "traces_in_sample",
            }

        if is_protected:
            return (
                observed,
                projected,
                {
                    "available": False,
                    "reason": "Protected telemetry is excluded from actionable savings.",
                    "currency": cost_snapshot.currency if cost_snapshot else None,
                },
            )

        if cost_snapshot is None or pricing is None or cost_snapshot.monthly_total_cost is None:
            return (
                observed,
                projected,
                {
                    "available": False,
                    "reason": "Compatible persisted cost snapshot unavailable.",
                    "currency": None,
                },
            )

        sav = self._savings.estimate_savings(
            cost_snapshot=cost_snapshot, pricing=pricing, findings=[finding]
        )
        items = sav.get("items") or []
        if not items:
            return (
                observed,
                projected,
                {
                    "available": False,
                    "reason": "Signal baseline cost unavailable in cost snapshot.",
                    "currency": cost_snapshot.currency,
                },
            )

        item = items[0]
        sc = item.scenarios
        base_cost = item.baseline_monthly_cost
        base_sav = sc.base_monthly_savings
        pct = float((base_sav * Decimal("100")) / base_cost) if base_cost > Decimal("0") else None
        return (
            observed,
            projected,
            {
                "available": True,
                "currency": item.currency,
                "is_illustrative": cost_snapshot.is_illustrative,
                "pricing_profile_name": cost_snapshot.pricing_profile_name,
                "pricing_version": cost_snapshot.pricing_version,
                "baseline_monthly_cost": str(base_cost),
                "conservative_monthly_savings": str(sc.conservative_monthly_savings),
                "base_monthly_savings": str(base_sav),
                "optimistic_monthly_savings": str(sc.optimistic_monthly_savings),
                "base_projected_monthly_cost": str(sc.base_projected_cost),
                "base_savings_percentage": round(pct, 2) if pct is not None else None,
                "projection_duration_days": pricing.billing_month_days,
                "completeness": cost_snapshot.completeness,
                "assumptions": sc.assumptions,
            },
        )
