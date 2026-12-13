"""Per-service financial attribution avoiding distributed-trace double counting."""

from __future__ import annotations

from decimal import Decimal

from app.intelligence.cost_estimation.models import (
    CostComponentEstimate,
    ServiceCostAttribution,
    VolumeEstimateBundle,
)
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.units import round_money


def attribute_costs_by_service(
    *,
    volumes: VolumeEstimateBundle,
    components: list[CostComponentEstimate],
    pricing: PricingProfileSpec,
) -> tuple[list[ServiceCostAttribution], Decimal]:
    """Attribute monthly signal costs to canonical services without double-counting."""
    signal_monthly_totals: dict[str, Decimal] = {
        "metrics": Decimal("0"),
        "logs": Decimal("0"),
        "traces": Decimal("0"),
    }
    for c in components:
        if c.available and c.monthly_cost is not None:
            signal_monthly_totals[c.signal] += c.monthly_cost

    all_services = sorted(
        set(volumes.active_series_by_service)
        | set(volumes.log_records_by_service)
        | set(volumes.spans_by_service)
    )

    # Compute allocation weights per signal
    m_weights = {k: Decimal(v) for k, v in volumes.active_series_by_service.items() if v > 0}
    l_weights = {k: v for k, v in volumes.log_records_by_service.items() if v > Decimal("0")}
    t_weights = {k: v for k, v in volumes.spans_by_service.items() if v > Decimal("0")}

    m_sum = sum(m_weights.values(), Decimal("0"))
    l_sum = sum(l_weights.values(), Decimal("0"))
    t_sum = sum(t_weights.values(), Decimal("0"))

    attributions: list[ServiceCostAttribution] = []
    attributed_metrics = Decimal("0")
    attributed_logs = Decimal("0")
    attributed_traces = Decimal("0")

    for sid in all_services:
        ns, name = sid.split("/", 1) if "/" in sid else ("default", sid)
        m_cost: Decimal | None = None
        l_cost: Decimal | None = None
        t_cost: Decimal | None = None
        basis: dict[str, str] = {}
        limitations: list[str] = []

        if volumes.metrics_available and m_sum > Decimal("0") and sid in m_weights:
            m_cost = round_money((signal_monthly_totals["metrics"] * m_weights[sid]) / m_sum, 4)
            attributed_metrics += m_cost
            basis["metrics"] = "Proportional to observed active metric series count."

        if volumes.logs_available and l_sum > Decimal("0") and sid in l_weights:
            l_cost = round_money((signal_monthly_totals["logs"] * l_weights[sid]) / l_sum, 4)
            attributed_logs += l_cost
            basis["logs"] = "Proportional to Loki log-record count."

        if volumes.traces_available and t_sum > Decimal("0") and sid in t_weights:
            t_cost = round_money((signal_monthly_totals["traces"] * t_weights[sid]) / t_sum, 4)
            attributed_traces += t_cost
            basis["traces"] = (
                "Proportional to span share (avoids distributed trace double-counting)."
            )
            limitations.append(
                "Trace attribution uses bounded search span weights as a proxy for global spans."
            )

        svc_total = round_money(
            (m_cost or Decimal("0")) + (l_cost or Decimal("0")) + (t_cost or Decimal("0")), 4
        )
        attributions.append(
            ServiceCostAttribution(
                service_id=sid,
                service_name=name,
                service_namespace=ns,
                metrics_monthly_cost=m_cost,
                logs_monthly_cost=l_cost,
                traces_monthly_cost=t_cost,
                total_attributable_monthly_cost=svc_total,
                currency=pricing.currency,
                allocation_basis=basis,
                is_estimated=True,
                limitations=limitations,
            )
        )

    total_monthly = sum(signal_monthly_totals.values(), Decimal("0"))
    total_attributed = attributed_metrics + attributed_logs + attributed_traces
    unattributed = round_money(max(Decimal("0"), total_monthly - total_attributed), 4)
    return attributions, unattributed
