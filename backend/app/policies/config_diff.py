"""Structured and unified configuration diff generator (Command 13)."""

from __future__ import annotations

import difflib
from typing import Any

import yaml

from app.policies.config_registry import sha256_text
from app.policies.models import ConfigDiffResult, PolicySpec

_SENSITIVE_KEYS = ("password", "secret", "token", "api_key", "authorization")


def _redact_sensitive(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: (
                "***REDACTED***"
                if any(s in str(k).lower() for s in _SENSITIVE_KEYS)
                else _redact_sensitive(v)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_sensitive(item) for item in obj]
    return obj


def build_config_diff(
    *,
    policy: PolicySpec,
    baseline_yaml_text: str,
    candidate_yaml_text: str,
) -> ConfigDiffResult:
    """Compute unified YAML diff and structured processor/pipeline summary."""
    base_parsed = _redact_sensitive(yaml.safe_load(baseline_yaml_text) or {})
    cand_parsed = _redact_sensitive(yaml.safe_load(candidate_yaml_text) or {})

    base_norm = yaml.safe_dump(base_parsed, sort_keys=True, default_flow_style=False)
    cand_norm = yaml.safe_dump(cand_parsed, sort_keys=True, default_flow_style=False)

    diff_lines = list(
        difflib.unified_diff(
            base_norm.splitlines(),
            cand_norm.splitlines(),
            fromfile="baseline/config.yaml",
            tofile=f"candidate/{policy.policy_id}_v{policy.version}.yaml",
            lineterm="",
        )
    )

    base_procs = set((base_parsed.get("processors") or {}).keys())
    cand_procs = set((cand_parsed.get("processors") or {}).keys())
    added_procs = sorted(cand_procs - base_procs)
    removed_procs = sorted(base_procs - cand_procs)

    base_pipes = (base_parsed.get("service") or {}).get("pipelines") or {}
    cand_pipes = (cand_parsed.get("service") or {}).get("pipelines") or {}
    modified_pipes = sorted(
        name
        for name in set(base_pipes.keys()) | set(cand_pipes.keys())
        if base_pipes.get(name) != cand_pipes.get(name)
    )

    consequences: list[str] = []
    safeguards: list[str] = [
        "All operational metrics (demo_http_requests_total, "
        "demo_http_technical_errors_total, histograms) remain unsampled.",
        "Activation requires Collector container restart; in-flight buffered "
        "spans/logs during restart may experience brief interruption.",
    ]
    if policy.parameters.log_filter is not None:
        consequences.append(
            "100% of synthetic INFO heartbeat logs matching 'demo_noise_repetitive_log' "
            f"for {policy.parameters.log_filter.target_service_name} will be dropped "
            "before Loki ingestion."
        )
        safeguards.append("WARN/ERROR/audit/unclassified logs are strictly preserved.")
    if policy.parameters.trace_sampling is not None:
        ts = policy.parameters.trace_sampling
        consequences.append(
            f"Healthy routine traces for {ts.target_service_name} will be tail-sampled at "
            f"{ts.healthy_sampling_percentage:.1f}% after {ts.decision_wait_seconds}s wait."
        )
        safeguards.append(
            "ERROR status, fault.mode, business-decline outcomes, and slow traces "
            f"(>={ts.slow_trace_threshold_ms}ms) are preserved."
        )
    if not consequences:
        consequences.append("Baseline telemetry preservation: zero filtering or sampling applied.")

    return ConfigDiffResult(
        policy_id=policy.policy_id,
        version=policy.version,
        baseline_config_hash=sha256_text(baseline_yaml_text),
        candidate_config_hash=sha256_text(candidate_yaml_text),
        unified_diff="\n".join(diff_lines),
        added_processors=added_procs,
        removed_processors=removed_procs,
        modified_pipelines=modified_pipes,
        changed_parameters=policy.parameters.model_dump(mode="json"),
        affected_signals=[policy.signal],
        affected_services=[policy.target_service],
        expected_consequences=consequences,
        diagnostic_safeguards=safeguards,
    )
