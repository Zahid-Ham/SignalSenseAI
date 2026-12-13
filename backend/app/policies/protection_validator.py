"""Diagnostic protection and semantic safety validator for generated Collector configs."""

from __future__ import annotations

from typing import Any

from app.policies.models import PolicyConfigParams, ValidationCheckItem

REQUIRED_OPERATIONAL_EXPORTERS = {"prometheus", "otlphttp/loki", "otlp/tempo"}


def validate_diagnostic_protections(
    *,
    parsed_config: dict[str, Any],
    params: PolicyConfigParams,
) -> list[ValidationCheckItem]:
    """Verify semantic safety and mandatory diagnostic protections on a Collector YAML dict."""
    checks: list[ValidationCheckItem] = []

    service = parsed_config.get("service") or {}
    pipelines = service.get("pipelines") or {}
    processors = parsed_config.get("processors") or {}
    exporters = parsed_config.get("exporters") or {}

    # 1. Preserve core exporters and receivers
    missing_exporters = sorted(REQUIRED_OPERATIONAL_EXPORTERS - set(exporters.keys()))
    checks.append(
        ValidationCheckItem(
            name="core_exporters_preserved",
            passed=len(missing_exporters) == 0,
            severity="error" if missing_exporters else "info",
            message=(
                "All required telemetry exporters preserved."
                if not missing_exporters
                else f"Missing required exporters: {missing_exporters}"
            ),
        )
    )

    # 2. Metrics pipeline must NEVER filter or sample operational metrics
    metrics_pipe = pipelines.get("metrics") or {}
    metrics_procs = metrics_pipe.get("processors") or []
    forbidden_metrics_procs = [
        p
        for p in metrics_procs
        if p.startswith(("filter", "tail_sampling", "probabilistic_sampler"))
    ]
    checks.append(
        ValidationCheckItem(
            name="operational_metrics_protected",
            passed=len(forbidden_metrics_procs) == 0
            and "memory_limiter" in metrics_procs
            and "batch" in metrics_procs,
            severity="error" if forbidden_metrics_procs else "info",
            message=(
                "Operational metrics pipeline (demo_http_requests_total, "
                "demo_http_technical_errors_total, histograms) preserved intact."
                if not forbidden_metrics_procs
                else f"Forbidden filtering/sampling on metrics pipeline: {forbidden_metrics_procs}"
            ),
        )
    )

    # 3. Validate log filter safety if present
    logs_pipe = pipelines.get("logs") or {}
    logs_procs = logs_pipe.get("processors") or []
    if params.category in {"repetitive_log_filter", "combined_log_and_trace"}:
        filter_cfg = processors.get("filter/signalsense_noise_logs") or {}
        records = ((filter_cfg.get("logs") or {}).get("log_record")) or []
        safe_log = (
            "filter/signalsense_noise_logs" in logs_procs
            and filter_cfg.get("error_mode") == "ignore"
            and len(records) == 1
            and ("severity_number <= 9" in records[0] or "severity_number == 9" in records[0])
            and 'attributes["noise_type"] == "repetitive_log"' in records[0]
            and 'attributes["outcome"] == "routine_ok"' in records[0]
            and 'IsMatch(body, "^demo_noise_repetitive_log' in records[0]
        )
        checks.append(
            ValidationCheckItem(
                name="log_filter_diagnostic_protection",
                passed=safe_log,
                severity="error" if not safe_log else "info",
                message=(
                    "Log filter positively scopes only synthetic repetitive INFO noise "
                    "and protects WARN/ERROR/audit/unclassified logs."
                    if safe_log
                    else "Log filter failed strict synthetic-noise protection checks."
                ),
            )
        )

    # 4. Validate trace tail_sampling safety if present
    traces_pipe = pipelines.get("traces") or {}
    traces_procs = traces_pipe.get("processors") or []
    if params.category in {
        "healthy_trace_tail_sampling",
        "error_trace_preservation",
        "slow_trace_preservation",
        "combined_log_and_trace",
    }:
        ts_cfg = processors.get("tail_sampling") or {}
        ts_policies = ts_cfg.get("policies") or []
        policy_names = {p.get("name") for p in ts_policies if isinstance(p, dict)}
        required_names = {
            "preserve_error_status",
            "preserve_fault_attributes",
            "preserve_critical_outcomes",
            "preserve_slow_traces",
            "preserve_unknown_classifications",
        }
        has_required = required_names.issubset(policy_names)
        # Ensure batch comes AFTER tail_sampling
        batch_after = (
            "tail_sampling" in traces_procs
            and "batch" in traces_procs
            and traces_procs.index("tail_sampling") < traces_procs.index("batch")
        )
        # Ensure unknown/other services are not silently dropped by global probabilistic
        has_scoped_healthy = any(
            isinstance(p, dict)
            and p.get("name") == "sample_target_healthy_traces"
            and p.get("type") == "and"
            for p in ts_policies
        )
        has_other_services = any(
            isinstance(p, dict) and p.get("name") == "preserve_other_services" for p in ts_policies
        )
        passed_ts = has_required and batch_after and has_scoped_healthy and has_other_services
        checks.append(
            ValidationCheckItem(
                name="trace_tail_sampling_protection",
                passed=passed_ts,
                severity="error" if not passed_ts else "info",
                message=(
                    "Tail sampling preserves ERROR, fault, business-decline, slow traces, "
                    "and non-target services with batch placed after tail_sampling."
                    if passed_ts
                    else "Tail sampling configuration missing mandatory diagnostic "
                    "protections or processor order."
                ),
            )
        )

    return checks
