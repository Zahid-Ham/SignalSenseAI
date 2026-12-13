"""Workload comparability validator for reproducible before/after runs (Command 15)."""

from __future__ import annotations

from app.intelligence.evaluation.models import ComparabilityResult, WorkloadCaptureMetadata


def validate_workload_comparability(
    baseline: WorkloadCaptureMetadata,
    optimised: WorkloadCaptureMetadata,
    *,
    max_delta_pct: float = 15.0,
) -> ComparabilityResult:
    """Verify baseline and optimised runs are comparable without fabricating equality."""
    reasons: list[str] = []
    scenario_match = baseline.scenario_name == optimised.scenario_name
    seed_match = baseline.seed == optimised.seed
    plan_match = baseline.workload_plan_fingerprint == optimised.workload_plan_fingerprint

    if not scenario_match:
        reasons.append(f"Scenario mismatch: {baseline.scenario_name} vs {optimised.scenario_name}.")
    if not seed_match:
        reasons.append(f"Seed mismatch: {baseline.seed} vs {optimised.seed}.")
    if not plan_match:
        reasons.append("Workload plan fingerprints do not match.")

    b_req = baseline.completed_request_count
    o_req = optimised.completed_request_count
    delta_pct: float | None = None
    if b_req <= 0 or o_req <= 0:
        reasons.append(f"Zero completed requests in run (baseline={b_req}, optimised={o_req}).")
        return ComparabilityResult(
            comparable=False,
            status="inconclusive",
            workload_plan_match=plan_match,
            seed_match=seed_match,
            scenario_match=scenario_match,
            baseline_requests=b_req,
            optimised_requests=o_req,
            request_delta_pct=None,
            reasons=reasons,
        )

    delta_pct = round(abs(o_req - b_req) / b_req * 100.0, 2)
    if not (scenario_match and seed_match and plan_match):
        return ComparabilityResult(
            comparable=False,
            status="inconclusive",
            workload_plan_match=plan_match,
            seed_match=seed_match,
            scenario_match=scenario_match,
            baseline_requests=b_req,
            optimised_requests=o_req,
            request_delta_pct=delta_pct,
            reasons=reasons,
        )

    if delta_pct > max_delta_pct:
        reasons.append(
            f"Completed request count differs by {delta_pct}% (> {max_delta_pct}%); "
            "per-request normalisation required."
        )
        return ComparabilityResult(
            comparable=True,
            status="comparable_with_normalisation",
            workload_plan_match=True,
            seed_match=True,
            scenario_match=True,
            baseline_requests=b_req,
            optimised_requests=o_req,
            request_delta_pct=delta_pct,
            reasons=reasons,
        )

    reasons.append("Scenario, seed, workload plan fingerprint, and request counts are comparable.")
    return ComparabilityResult(
        comparable=True,
        status="comparable",
        workload_plan_match=True,
        seed_match=True,
        scenario_match=True,
        baseline_requests=b_req,
        optimised_requests=o_req,
        request_delta_pct=delta_pct,
        reasons=reasons,
    )
