"""Declarative, allowlisted proposed-action builder for future policy management."""

from __future__ import annotations

from typing import Any

from app.intelligence.recommendations.models import ProposedActionSpec


def build_proposed_action(
    *,
    finding: dict[str, Any],
    projected_quantities: dict[str, Any],
) -> ProposedActionSpec:
    """Construct a typed, non-executable ProposedActionSpec from a waste finding."""
    sig = str(finding.get("signal_type") or "")
    cat = str(finding.get("finding_category") or "")
    svc = str(finding.get("service_id") or "")
    target = str(finding.get("target_identifier") or "")
    evid = finding.get("supporting_evidence") or {}

    if sig == "metrics":
        lbl = str(evid.get("candidate_label") or "")
        mname = str(evid.get("metric_name") or target)
        return ProposedActionSpec(
            action_type="drop_metric_label_at_source" if lbl else "aggregate_metric_series",
            target_signal="metrics",
            target_service=svc,
            target_identifier=target,
            proposed_parameter={"metric_name": mname, "candidate_label": lbl or None},
            required_protections=[
                "Preserve service_name, service_namespace, method, route, status_code, and le.",
                "Preserve unsampled operational counters required for incident detection.",
            ],
            validation_checks=[
                "Verify no Grafana dashboard or alert rule depends on the candidate label.",
                "Verify counter aggregation does not introduce series collisions.",
            ],
            expected_impact=projected_quantities,
            execution_prerequisites=[
                "Service health must be healthy and not in active incident or recovery.",
            ],
            rollback_requirements=[
                "Revert instrumentation or Collector attribute processor and reload pipeline.",
            ],
            requires_source_code_change=bool(lbl),
            supports_collector_policy=False,
        )

    if sig == "logs":
        tid = str(evid.get("template_id") or target)
        is_noise = cat == "explicit_demo_noise_log"
        return ProposedActionSpec(
            action_type="apply_collector_log_filter"
            if is_noise
            else "reduce_repetitive_logs_at_source",
            target_signal="logs",
            target_service=svc,
            target_identifier=target,
            proposed_parameter={
                "template_id": tid,
                "reduction_fraction": projected_quantities.get(
                    "hypothetical_reduction_fraction", 0.7
                ),
            },
            required_protections=[
                "Never drop WARN, ERROR, FATAL, CRITICAL, UNKNOWN, audit, or security logs.",
            ],
            validation_checks=[
                "Confirm template is routine heartbeat/informational and not needed for audit.",
            ],
            expected_impact=projected_quantities,
            execution_prerequisites=[
                "Service health must be healthy; automatic rollback on incident detection.",
            ],
            rollback_requirements=[
                "Remove Collector filter processor rule or restore source log level.",
            ],
            requires_source_code_change=not is_noise,
            supports_collector_policy=is_noise,
        )

    # Traces
    fp = str(evid.get("fingerprint") or target)
    return ProposedActionSpec(
        action_type="apply_tail_sampling_healthy_traces",
        target_signal="traces",
        target_service=svc,
        target_identifier=target,
        proposed_parameter={
            "fingerprint": fp,
            "healthy_trace_retention_fraction": projected_quantities.get(
                "hypothetical_retention_fraction", 0.25
            ),
        },
        required_protections=[
            "Retain 100% of error traces, slow traces, business declines, and incomplete traces.",
            "Apply whole-trace tail sampling; never drop random individual spans.",
        ],
        validation_checks=[
            "Verify Collector tail_sampling processor memory limits and decision_wait buffer.",
        ],
        expected_impact=projected_quantities,
        execution_prerequisites=[
            "Service health must be healthy across affected services.",
        ],
        rollback_requirements=[
            "Restore baseline always-on Collector configuration.",
        ],
        requires_source_code_change=False,
        supports_collector_policy=True,
    )
