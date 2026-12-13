"""Unit-safe before-and-after comparison engine (Command 15)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from app.intelligence.evaluation.models import (
    ComparabilityResult,
    EvaluationComparisonResult,
    FinancialComparisonResult,
    RetentionCategoryResult,
    SignalReductionMetric,
    TelemetryCaptureSnapshot,
)


def compute_signal_reduction(
    *,
    name: str,
    unit: str,
    baseline_value: float | None,
    optimised_value: float | None,
    baseline_requests: int,
    optimised_requests: int,
    note: str | None = None,
) -> SignalReductionMetric:
    """Compute raw and per-request normalised reductions safely without hiding missing data."""
    if baseline_value is None or optimised_value is None:
        return SignalReductionMetric(
            name=name,
            unit=unit,
            baseline_value=baseline_value,
            optimised_value=optimised_value,
            status="unavailable",
            note=note or "Missing baseline or optimised measurement; never treated as 0.",
        )
    if baseline_value <= 0:
        return SignalReductionMetric(
            name=name,
            unit=unit,
            baseline_value=baseline_value,
            optimised_value=optimised_value,
            status="inconclusive",
            note=note or "Baseline denominator is zero; percentage reduction undefined.",
        )

    abs_red = round(baseline_value - optimised_value, 4)
    red_pct = round((baseline_value - optimised_value) / baseline_value * 100.0, 2)

    norm_b = round(baseline_value / baseline_requests, 4) if baseline_requests > 0 else None
    norm_o = round(optimised_value / optimised_requests, 4) if optimised_requests > 0 else None
    norm_red_pct = (
        round((norm_b - norm_o) / norm_b * 100.0, 2)
        if (norm_b is not None and norm_o is not None and norm_b > 0)
        else None
    )
    return SignalReductionMetric(
        name=name,
        unit=unit,
        baseline_value=baseline_value,
        optimised_value=optimised_value,
        absolute_reduction=abs_red,
        reduction_pct=red_pct,
        normalised_baseline_per_req=norm_b,
        normalised_optimised_per_req=norm_o,
        normalised_reduction_pct=norm_red_pct,
        status="measured",
        note=note,
    )


def compare_snapshots(
    *,
    baseline: TelemetryCaptureSnapshot,
    optimised: TelemetryCaptureSnapshot,
    comparability: ComparabilityResult,
    retention_results: list[RetentionCategoryResult],
    pricing_snapshot_id: str | None = None,
    log_ingestion_per_gb_usd: Decimal = Decimal("0.50"),
) -> EvaluationComparisonResult:
    """Produce unit-separated signal comparisons, financial impact, and overhead summary."""
    b_req = baseline.workload.completed_request_count
    o_req = optimised.workload.completed_request_count

    signals = [
        compute_signal_reduction(
            name="eligible_synthetic_noise_logs",
            unit="log_records",
            baseline_value=(
                float(baseline.eligible_noise_logs)
                if baseline.eligible_noise_logs is not None
                else None
            ),
            optimised_value=(
                float(optimised.eligible_noise_logs)
                if optimised.eligible_noise_logs is not None
                else None
            ),
            baseline_requests=b_req,
            optimised_requests=o_req,
            note="Primary target of verified repetitive_log_filter policy.",
        ),
        compute_signal_reduction(
            name="protected_logs",
            unit="log_records",
            baseline_value=(
                float(baseline.protected_logs) if baseline.protected_logs is not None else None
            ),
            optimised_value=(
                float(optimised.protected_logs) if optimised.protected_logs is not None else None
            ),
            baseline_requests=b_req,
            optimised_requests=o_req,
            note="Non-noise application logs (must remain preserved).",
        ),
        compute_signal_reduction(
            name="estimated_log_payload_bytes",
            unit="bytes",
            baseline_value=(
                float(baseline.estimated_log_bytes)
                if baseline.estimated_log_bytes is not None
                else None
            ),
            optimised_value=(
                float(optimised.estimated_log_bytes)
                if optimised.estimated_log_bytes is not None
                else None
            ),
            baseline_requests=b_req,
            optimised_requests=o_req,
            note="Sampled UTF-8 payload bytes + 160B metadata overhead proxy.",
        ),
        compute_signal_reduction(
            name="operational_http_requests_metric",
            unit="samples",
            baseline_value=baseline.http_requests_increase,
            optimised_value=optimised.http_requests_increase,
            baseline_requests=b_req,
            optimised_requests=o_req,
            note="Unsampled operational request counter (must remain preserved).",
        ),
        SignalReductionMetric(
            name="healthy_trace_tail_sampling",
            unit="traces",
            baseline_value=float(baseline.observed_traces)
            if baseline.observed_traces is not None
            else None,
            optimised_value=float(optimised.observed_traces)
            if optimised.observed_traces is not None
            else None,
            status="not_supported",
            note=(
                "Healthy trace tail sampling is deferred in otelcol-contrib:0.159.0; "
                "no trace-volume reduction claimed."
            ),
        ),
    ]

    # Financial impact strictly for deployed log-filter policy (exclude undeployed savings)
    b_cost_str = o_cost_str = sav_str = None
    sav_pct = None
    if baseline.estimated_log_bytes is not None and optimised.estimated_log_bytes is not None:
        win_sec = max(
            Decimal("1"),
            Decimal(str((baseline.window_end - baseline.window_start).total_seconds())),
        )
        sec_per_month = Decimal("2592000")
        gb_div = Decimal("1000000000")
        b_gb_mo = (Decimal(baseline.estimated_log_bytes) / win_sec) * sec_per_month / gb_div
        o_gb_mo = (Decimal(optimised.estimated_log_bytes) / win_sec) * sec_per_month / gb_div
        b_usd = (b_gb_mo * log_ingestion_per_gb_usd).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        o_usd = (o_gb_mo * log_ingestion_per_gb_usd).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        diff_usd = max(Decimal("0.0000"), b_usd - o_usd)
        b_cost_str = str(b_usd)
        o_cost_str = str(o_usd)
        sav_str = str(diff_usd)
        if b_usd > Decimal("0"):
            sav_pct = float((diff_usd / b_usd * Decimal("100")).quantize(Decimal("0.01")))

    financial = FinancialComparisonResult(
        pricing_snapshot_id=pricing_snapshot_id,
        baseline_estimated_log_monthly_usd=b_cost_str,
        optimised_estimated_log_monthly_usd=o_cost_str,
        achieved_log_monthly_savings_usd=sav_str,
        achieved_log_savings_pct=sav_pct,
        limitations=[
            "Illustrative USD pricing assumptions only; not a cloud-provider invoice.",
            "Steady-state monthly extrapolation from bounded window amplifies short bursts.",
            "Undeployed metric cardinality & deferred trace-sampling savings are excluded.",
        ],
    )

    overhead = {
        "baseline_collector_mem_mib": baseline.collector_memory_mib,
        "optimised_collector_mem_mib": optimised.collector_memory_mib,
        "baseline_collector_cpu_pct": baseline.collector_cpu_pct,
        "optimised_collector_cpu_pct": optimised.collector_cpu_pct,
        "baseline_p95_latency_ms": baseline.workload.p95_duration_ms,
        "optimised_p95_latency_ms": optimised.workload.p95_duration_ms,
    }
    return EvaluationComparisonResult(
        comparability=comparability,
        signal_comparisons=signals,
        retention_results=retention_results,
        financial_comparison=financial,
        overhead=overhead,
        limitations=list(baseline.warnings) + list(optimised.warnings),
    )
