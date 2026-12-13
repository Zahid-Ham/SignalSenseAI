"""Deterministic OpenTelemetry Collector configuration generator (Command 13)."""

from __future__ import annotations

import copy
from typing import Any

import yaml

from app.policies.config_registry import sha256_text
from app.policies.models import PolicyConfigParams


class CollectorConfigGenerator:
    """Generates complete, deterministic Collector YAML from trusted baseline + typed params."""

    def generate(
        self,
        *,
        baseline_yaml_text: str,
        params: PolicyConfigParams,
    ) -> tuple[str, str, dict[str, Any]]:
        """Return (yaml_text, sha256_hash, parsed_dict)."""
        base = yaml.safe_load(baseline_yaml_text)
        if not isinstance(base, dict):
            raise ValueError("Trusted baseline Collector configuration is invalid YAML.")
        cfg: dict[str, Any] = copy.deepcopy(base)

        processors = cfg.setdefault("processors", {})
        pipelines = cfg.setdefault("service", {}).setdefault("pipelines", {})

        # Always preserve baseline metrics pipeline untouched
        if params.category == "baseline_preservation":
            rendered = yaml.safe_dump(cfg, sort_keys=True, default_flow_style=False)
            return rendered, sha256_text(rendered), cfg

        # Apply narrowly scoped synthetic repetitive-noise log filter
        if params.category in {"repetitive_log_filter", "combined_log_and_trace"}:
            if params.log_filter is None:
                raise ValueError(f"log_filter parameters required for category {params.category}")
            lf = params.log_filter
            # Positive identification only: missing attributes evaluate to false (fail-safe)
            ottl_expr = (
                f'resource.attributes["service.name"] == "{lf.target_service_name}" '
                f"and severity_number <= {lf.max_severity_number} "
                f'and attributes["noise_type"] == "{lf.noise_type}" '
                f'and attributes["outcome"] == "{lf.outcome}" '
                f'and IsMatch(body, "^{lf.body_prefix}\\\\b")'
            )
            processors["filter/signalsense_noise_logs"] = {
                "error_mode": "ignore",
                "logs": {
                    "log_record": [ottl_expr],
                },
            }
            logs_pipe = pipelines.setdefault("logs", {})
            logs_pipe["processors"] = [
                "memory_limiter",
                "filter/signalsense_noise_logs",
                "batch",
            ]

        # Apply whole-trace tail_sampling with mandatory diagnostic protections
        if params.category in {
            "healthy_trace_tail_sampling",
            "error_trace_preservation",
            "slow_trace_preservation",
            "combined_log_and_trace",
        }:
            if params.trace_sampling is None:
                raise ValueError(
                    f"trace_sampling parameters required for category {params.category}"
                )
            ts = params.trace_sampling
            healthy_pct = (
                100.0
                if params.category in {"error_trace_preservation", "slow_trace_preservation"}
                else ts.healthy_sampling_percentage
            )
            policies_list: list[dict[str, Any]] = [
                {
                    "name": "preserve_error_status",
                    "type": "status_code",
                    "status_code": {"status_codes": ["ERROR"]},
                },
                {
                    "name": "preserve_fault_attributes",
                    "type": "string_attribute",
                    "string_attribute": {
                        "key": "fault.mode",
                        "values": list(ts.preserve_fault_modes),
                    },
                },
                {
                    "name": "preserve_critical_outcomes",
                    "type": "string_attribute",
                    "string_attribute": {
                        "key": "outcome",
                        "values": list(ts.preserve_outcomes),
                    },
                },
                {
                    "name": "preserve_slow_traces",
                    "type": "latency",
                    "latency": {"threshold_ms": ts.slow_trace_threshold_ms},
                },
                {
                    "name": "preserve_other_services",
                    "type": "string_attribute",
                    "string_attribute": {
                        "key": "service.name",
                        "values": [ts.target_service_name],
                        "invert_match": True,
                    },
                },
                {
                    "name": "preserve_unknown_classifications",
                    "type": "ottl_condition",
                    "ottl_condition": {
                        "error_mode": "ignore",
                        "span": ['attributes["fault.mode"] == nil'],
                    },
                },
                {
                    "name": "sample_target_healthy_traces",
                    "type": "and",
                    "and": {
                        "and_sub_policy": [
                            {
                                "name": "match_target_service",
                                "type": "string_attribute",
                                "string_attribute": {
                                    "key": "service.name",
                                    "values": [ts.target_service_name],
                                },
                            },
                            {
                                "name": "match_routine_outcome",
                                "type": "string_attribute",
                                "string_attribute": {
                                    "key": "fault.mode",
                                    "values": ["none"],
                                },
                            },
                            {
                                "name": "probabilistic_healthy_subset",
                                "type": "probabilistic",
                                "probabilistic": {
                                    "sampling_percentage": healthy_pct,
                                },
                            },
                        ]
                    },
                },
            ]
            processors["tail_sampling"] = {
                "decision_wait": f"{ts.decision_wait_seconds}s",
                "num_traces": ts.num_traces,
                "expected_new_traces_per_sec": ts.expected_new_traces_per_sec,
                "policies": policies_list,
            }
            traces_pipe = pipelines.setdefault("traces", {})
            traces_pipe["processors"] = [
                "memory_limiter",
                "tail_sampling",
                "batch",
            ]

        rendered = yaml.safe_dump(cfg, sort_keys=True, default_flow_style=False)
        return rendered, sha256_text(rendered), cfg
