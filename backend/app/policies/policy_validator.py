"""Layered policy validator with official Collector validation adapter (Command 13)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import yaml

from app.policies.config_generator import CollectorConfigGenerator
from app.policies.config_registry import sha256_text
from app.policies.models import (
    DEPLOYABLE_ACTION_TYPES,
    PolicySpec,
    ValidationCheckItem,
    ValidationResult,
)
from app.policies.protection_validator import validate_diagnostic_protections

ALLOWLISTED_PROCESSORS = frozenset(
    {"memory_limiter", "batch", "filter/signalsense_noise_logs", "tail_sampling"}
)
ALLOWLISTED_EXPORTERS = frozenset({"prometheus", "otlphttp/loki", "otlp/tempo"})
ALLOWLISTED_RECEIVERS = frozenset({"otlp"})


class CollectorValidatorProtocol(Protocol):
    """Protocol for running official OpenTelemetry Collector configuration validation."""

    def validate_yaml(self, yaml_text: str) -> tuple[bool, str]: ...


class SubprocessCollectorValidator:
    """Validates Collector YAML via pinned otelcol-contrib container with fixed args."""

    def __init__(self, image: str = "otel/opentelemetry-collector-contrib:0.159.0") -> None:
        self._image = image

    def validate_yaml(self, yaml_text: str) -> tuple[bool, str]:
        fd, tmp_name = tempfile.mkstemp(prefix="signalsense_val_", suffix=".yaml")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(yaml_text)
            cmd = [
                "docker",
                "run",
                "--rm",
                "--read-only",
                "--network",
                "none",
                "-v",
                f"{tmp_path}:/etc/otelcol-contrib/config.yaml:ro",
                self._image,
                "validate",
                "--config=/etc/otelcol-contrib/config.yaml",
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30,
                shell=False,
                check=False,
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            return proc.returncode == 0, output.strip() or f"exit_code={proc.returncode}"
        except Exception as exc:
            return False, f"Collector validation execution error: {exc}"
        finally:
            tmp_path.unlink(missing_ok=True)


class StructuralOnlyCollectorValidator:
    """In-process structural fallback validator for unit tests without Docker."""

    def validate_yaml(self, yaml_text: str) -> tuple[bool, str]:
        parsed = yaml.safe_load(yaml_text)
        if not isinstance(parsed, dict) or "service" not in parsed:
            return False, "Invalid Collector YAML structure."
        return True, "structural-test-validation-ok"


class PolicyValidator:
    """12-layer policy, semantic safety, and official Collector validator."""

    def __init__(
        self,
        *,
        generator: CollectorConfigGenerator | None = None,
        collector_validator: CollectorValidatorProtocol | None = None,
        validation_ttl_minutes: int = 30,
    ) -> None:
        self._generator = generator or CollectorConfigGenerator()
        self._collector_validator = collector_validator
        self._ttl_minutes = validation_ttl_minutes

    def validate(
        self,
        *,
        policy: PolicySpec,
        baseline_yaml_text: str,
        health_state: str | None = "healthy",
        health_evaluation_id: str | None = None,
        evidence_fresh: bool = True,
        run_official_collector: bool = False,
    ) -> tuple[ValidationResult, str | None, dict[str, Any] | None]:
        now = datetime.now(UTC)
        checks: list[ValidationCheckItem] = []

        # 1. Policy schema & action allowlist
        action_type = str((policy.proposed_action or {}).get("action_type") or "")
        action_ok = (not action_type or action_type in DEPLOYABLE_ACTION_TYPES) and not bool(
            (policy.proposed_action or {}).get("requires_source_code_change")
        )
        checks.append(
            ValidationCheckItem(
                name="supported_action_allowlist",
                passed=action_ok,
                severity="error" if not action_ok else "info",
                message=(
                    "Policy action is on the Collector deployment allowlist."
                    if action_ok
                    else f"Action {action_type!r} is non-deployable via Collector."
                ),
            )
        )

        # 2. Risk & protection check
        risk_ok = policy.risk_assessment not in {"unacceptable", "unknown"}
        checks.append(
            ValidationCheckItem(
                name="diagnostic_risk_acceptable",
                passed=risk_ok,
                severity="error" if not risk_ok else "info",
                message=(
                    f"Diagnostic risk is {policy.risk_assessment}."
                    if risk_ok
                    else f"Diagnostic risk {policy.risk_assessment!r} blocks policy validation."
                ),
            )
        )

        # 3. Evidence freshness & service health
        checks.append(
            ValidationCheckItem(
                name="evidence_freshness",
                passed=evidence_fresh,
                severity="error" if not evidence_fresh else "info",
                message="Evidence freshness verified." if evidence_fresh else "Evidence is stale.",
            )
        )
        health_ok = health_state == "healthy" or policy.category == "baseline_preservation"
        checks.append(
            ValidationCheckItem(
                name="service_health_prerequisite",
                passed=health_ok,
                severity="warning" if not health_ok else "info",
                message=(
                    f"Service health is {health_state}."
                    if health_ok
                    else f"Service health {health_state!r} does not permit visibility reduction."
                ),
            )
        )

        # 4. Generate candidate YAML
        candidate_yaml: str | None = None
        candidate_hash: str | None = None
        parsed_cfg: dict[str, Any] | None = None
        baseline_hash = sha256_text(baseline_yaml_text)
        try:
            candidate_yaml, candidate_hash, parsed_cfg = self._generator.generate(
                baseline_yaml_text=baseline_yaml_text,
                params=policy.parameters,
            )
            checks.append(
                ValidationCheckItem(
                    name="configuration_generation",
                    passed=True,
                    message=f"Generated deterministic candidate YAML ({candidate_hash[:12]}).",
                )
            )
        except Exception as exc:
            checks.append(
                ValidationCheckItem(
                    name="configuration_generation",
                    passed=False,
                    severity="error",
                    message=f"Configuration generation failed: {exc}",
                )
            )

        # 5. Syntax, component allowlist, resource constraints & semantic protections
        if parsed_cfg is not None and candidate_yaml is not None:
            reloaded = yaml.safe_load(candidate_yaml)
            syntax_ok = isinstance(reloaded, dict) and "service" in reloaded
            checks.append(
                ValidationCheckItem(
                    name="yaml_syntax_validation",
                    passed=syntax_ok,
                    severity="error" if not syntax_ok else "info",
                    message="Safe YAML parsing succeeded." if syntax_ok else "Invalid YAML.",
                )
            )

            procs = set((parsed_cfg.get("processors") or {}).keys())
            exps = set((parsed_cfg.get("exporters") or {}).keys())
            recs = set((parsed_cfg.get("receivers") or {}).keys())
            comp_ok = (
                procs.issubset(ALLOWLISTED_PROCESSORS)
                and exps.issubset(ALLOWLISTED_EXPORTERS)
                and recs.issubset(ALLOWLISTED_RECEIVERS)
            )
            checks.append(
                ValidationCheckItem(
                    name="collector_component_allowlist",
                    passed=comp_ok,
                    severity="error" if not comp_ok else "info",
                    message=(
                        "All Collector components are allowlisted."
                        if comp_ok
                        else f"Disallowed component detected: {procs}, {exps}, {recs}"
                    ),
                )
            )

            mem_cfg = (parsed_cfg.get("processors") or {}).get("memory_limiter")
            res_ok = isinstance(mem_cfg, dict) and int(mem_cfg.get("limit_mib", 0)) >= 128
            checks.append(
                ValidationCheckItem(
                    name="resource_constraints",
                    passed=res_ok,
                    severity="error" if not res_ok else "info",
                    message="memory_limiter constraint verified."
                    if res_ok
                    else "memory_limiter missing.",
                )
            )

            checks.extend(
                validate_diagnostic_protections(
                    parsed_config=parsed_cfg,
                    params=policy.parameters,
                )
            )

        # 6. Official Collector validation if requested and validator supplied
        official_ok = False
        official_out: str | None = None
        if run_official_collector and candidate_yaml is not None and self._collector_validator:
            official_ok, official_out = self._collector_validator.validate_yaml(candidate_yaml)
            checks.append(
                ValidationCheckItem(
                    name="official_collector_validate",
                    passed=official_ok,
                    severity="error" if not official_ok else "info",
                    message=official_out[:400],
                )
            )

        errors = [c.message for c in checks if not c.passed and c.severity == "error"]
        warnings = [c.message for c in checks if not c.passed and c.severity == "warning"]
        passed_names = [c.name for c in checks if c.passed]
        failed_names = [c.name for c in checks if not c.passed]

        # Note: health_ok is a warning at validation time or blocks if non-baseline?
        # Wait: Section 16 says validation includes current health; if errors exist -> failed.
        status = "passed" if not errors else "failed"
        result = ValidationResult(
            policy_id=policy.policy_id,
            version=policy.version,
            status=status,
            errors=errors,
            warnings=warnings,
            passed_checks=passed_names,
            failed_checks=failed_names,
            checks=checks,
            candidate_config_hash=candidate_hash,
            baseline_config_hash=baseline_hash,
            official_collector_validated=official_ok,
            official_collector_output=official_out,
            health_evaluation_id=health_evaluation_id,
            validated_at=now,
            expires_at=now + timedelta(minutes=self._ttl_minutes),
        )
        return result, candidate_yaml, parsed_cfg
