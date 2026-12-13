"""Comprehensive unit tests for Command 13 Policy Management & Safe Configuration Control."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from app.intelligence.recommendations.models import PolicyHandoffContract, ProposedActionSpec
from app.policies.approval_manager import create_approval_binding, verify_approval_binding
from app.policies.config_diff import build_config_diff
from app.policies.config_generator import CollectorConfigGenerator
from app.policies.config_registry import (
    ConfigRegistry,
    detect_configuration_drift,
    safe_resolve_within,
)
from app.policies.deployment_manager import evaluate_deployment_preflight
from app.policies.models import (
    LogFilterParams,
    PolicyConfigParams,
    TraceSamplingParams,
)
from app.policies.policy_manager import convert_handoff_to_policy_draft, create_custom_policy_draft
from app.policies.policy_state_machine import is_immutable_status, validate_policy_transition
from app.policies.policy_validator import PolicyValidator, StructuralOnlyCollectorValidator
from app.policies.protection_validator import validate_diagnostic_protections
from app.policies.rollback_manager import RollbackManager
from pydantic import ValidationError

BASELINE_YAML = (
    Path(__file__).resolve().parents[3] / "infrastructure/otel-collector/profiles/baseline.yaml"
)


def _setup_registry(tmp_path: Path) -> ConfigRegistry:
    col_dir = tmp_path / "otel-collector"
    (col_dir / "profiles").mkdir(parents=True)
    raw = BASELINE_YAML.read_bytes()
    (col_dir / "profiles" / "baseline.yaml").write_bytes(raw)
    (col_dir / "config.yaml").write_bytes(raw)
    reg = ConfigRegistry(collector_dir=col_dir)
    reg.ensure_directories()
    return reg


def _sample_handoff(
    action_type: str = "apply_collector_log_filter", **overrides
) -> PolicyHandoffContract:
    is_source = action_type in {
        "remove_or_bound_high_cardinality_label",
        "manual_instrumentation_review",
    }
    action = ProposedActionSpec(
        action_type=action_type,  # type: ignore[arg-type]
        target_signal="metrics" if is_source else ("logs" if "log" in action_type else "traces"),
        target_service="signalsense-demo/payment-service",
        target_identifier="demo_noise_repetitive_log",
        requires_source_code_change=is_source,
        supports_collector_policy=not is_source and action_type != "no_action_protected",
        parameters={"healthy_retention_fraction": 0.25},
    )
    defaults = dict(
        recommendation_id="rec-1",
        recommendation_version=1,
        proposed_action=action,
        target_scope={
            "service_id": "signalsense-demo/payment-service",
            "target_identifier": "demo_noise_repetitive_log",
        },
        eligibility_status="eligible_for_review",
        review_status="open",
        required_protections=["Preserve errors"],
        diagnostic_risk="low",
        validation_checks=["collector_validate"],
        expected_impact={"available": True},
        evidence_references={"analysis_run_id": "arun-1"},
        freshness={"analysis_stale": False},
        generated_at=datetime.now(UTC),
    )
    defaults.update(overrides)
    return PolicyHandoffContract(**defaults)  # type: ignore[arg-type]


def test_schema_rejects_command_injection_and_path_traversal(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        LogFilterParams(target_service_name="payment-service; rm -rf /")
    with pytest.raises(ValidationError):
        TraceSamplingParams(target_service_name="../etc/passwd")
    with pytest.raises(ValueError):
        safe_resolve_within(tmp_path, Path("../outside.yaml"))


def test_handoff_conversion_accepts_supported_and_rejects_unsafe() -> None:
    draft = convert_handoff_to_policy_draft(
        handoff=_sample_handoff("apply_collector_log_filter"),
        baseline_config_hash="abc123",
    )
    assert draft.status == "draft"
    assert draft.category == "repetitive_log_filter"

    for bad_kwargs in [
        {"action_type": "remove_or_bound_high_cardinality_label"},
        {
            "action_type": "no_action_protected",
            "eligibility_status": "blocked_diagnostic_protection",
            "diagnostic_risk": "unacceptable",
        },
        {"action_type": "apply_collector_log_filter", "eligibility_status": "stale"},
        {"action_type": "apply_collector_log_filter", "diagnostic_risk": "unknown"},
    ]:
        with pytest.raises(ValueError):
            convert_handoff_to_policy_draft(
                handoff=_sample_handoff(**bad_kwargs),
                baseline_config_hash="abc123",
            )


def test_state_machine_and_immutability() -> None:
    validate_policy_transition("draft", "validated")
    validate_policy_transition("validated", "approved")
    validate_policy_transition("approved", "applying")
    validate_policy_transition("applying", "applied")
    assert is_immutable_status("approved") is True
    assert is_immutable_status("draft") is False
    with pytest.raises(ValueError):
        validate_policy_transition("draft", "applied")
    with pytest.raises(ValueError):
        validate_policy_transition("archived", "draft")


def test_deterministic_generation_protections_and_diff(tmp_path: Path) -> None:
    reg = _setup_registry(tmp_path)
    base_text = reg.read_baseline_text()
    gen = CollectorConfigGenerator()

    params = PolicyConfigParams(
        category="combined_log_and_trace",
        log_filter=LogFilterParams(target_service_name="payment-service"),
        trace_sampling=TraceSamplingParams(
            target_service_name="api-gateway", healthy_sampling_percentage=25.0
        ),
    )
    yml1, h1, parsed1 = gen.generate(baseline_yaml_text=base_text, params=params)
    yml2, h2, _ = gen.generate(baseline_yaml_text=base_text, params=params)
    assert h1 == h2

    checks = validate_diagnostic_protections(parsed_config=parsed1, params=params)
    assert all(c.passed for c in checks)

    # Corrupt metrics pipeline -> protection validator must fail
    bad_parsed = yaml.safe_load(yml1)
    bad_parsed["service"]["pipelines"]["metrics"]["processors"] = ["filter/signalsense_noise_logs"]
    bad_checks = validate_diagnostic_protections(parsed_config=bad_parsed, params=params)
    assert any(c.name == "operational_metrics_protected" and not c.passed for c in bad_checks)

    pol = create_custom_policy_draft(
        name="Test Policy",
        description="Test combined policy",
        target_service="signalsense-demo/payment-service",
        params=params,
        baseline_config_hash=reg.get_baseline_hash(),
    )
    diff = build_config_diff(policy=pol, baseline_yaml_text=base_text, candidate_yaml_text=yml1)
    assert "filter/signalsense_noise_logs" in diff.added_processors
    assert "tail_sampling" in diff.added_processors


def test_approval_binding_expiration_and_preflight_health_gates(tmp_path: Path) -> None:
    reg = _setup_registry(tmp_path)
    pol = convert_handoff_to_policy_draft(
        handoff=_sample_handoff("apply_collector_log_filter"),
        baseline_config_hash=reg.get_baseline_hash(),
    )
    validator = PolicyValidator(collector_validator=StructuralOnlyCollectorValidator())
    val_res, _, _ = validator.validate(
        policy=pol,
        baseline_yaml_text=reg.read_baseline_text(),
        health_state="healthy",
        run_official_collector=True,
    )
    assert val_res.status == "passed"
    pol_val = pol.model_copy(
        update={
            "status": "validated",
            "config_hash": val_res.candidate_config_hash,
            "baseline_config_hash": val_res.baseline_config_hash,
        }
    )
    binding = create_approval_binding(
        policy=pol_val,
        validation=val_res,
        validation_id="val-1",
        approved_by="operator-1",
        approval_reason="Verified dry-run and diff",
    )
    ok, _ = verify_approval_binding(
        policy=pol_val.model_copy(update={"status": "approved"}), approval=binding
    )
    assert ok is True

    # Hash tamper invalidates approval
    ok_tamper, _ = verify_approval_binding(
        policy=pol_val.model_copy(update={"status": "approved", "config_hash": "tampered"}),
        approval=binding,
    )
    assert ok_tamper is False

    # Expired approval fails
    ok_exp, _ = verify_approval_binding(
        policy=pol_val.model_copy(update={"status": "approved"}),
        approval=binding,
        now=datetime.now(UTC) + timedelta(hours=48),
    )
    assert ok_exp is False

    # Preflight blocks active incident, recovering, stale, and unknown health
    pol_app = pol_val.model_copy(update={"status": "approved"})
    now = datetime.now(UTC)
    for bad_state, inc_cnt, eval_at in [
        ("incident", 1, now),
        ("recovering", 0, now),
        ("unknown", 0, now),
        ("healthy", 0, now - timedelta(minutes=30)),
    ]:
        pre = evaluate_deployment_preflight(
            policy=pol_app,
            approval=binding,
            registry=reg,
            expected_active_hash=reg.get_baseline_hash(),
            runtime_verified=True,
            health_state=bad_state,
            global_health_state=bad_state,
            active_incident_count=inc_cnt,
            health_evaluated_at=eval_at,
        )
        assert pre.passed is False


def test_drift_detection_and_rollback_integrity(tmp_path: Path) -> None:
    reg = _setup_registry(tmp_path)
    base_hash = reg.get_baseline_hash()
    backup_path, backup_hash = reg.create_backup("test_rb")

    # External edit triggers drift
    reg.active_config_path.write_text("# drifted\n", encoding="utf-8")
    drift_status, _, _ = detect_configuration_drift(
        registry=reg, expected_active_hash=base_hash, runtime_verified=True
    )
    assert drift_status == "drift_detected"

    class _OkExecutor:
        def activate_and_verify_restored(self, *, restored_hash: str):
            return True, {"restored": restored_hash}

    class _FailExecutor:
        def activate_and_verify_restored(self, *, restored_hash: str):
            return False, {"error": "collector crashed"}

    rb = RollbackManager(reg)
    ok, restored_hash, _ = rb.execute_rollback(
        backup_path=backup_path, expected_backup_hash=backup_hash, executor=_OkExecutor()
    )
    assert ok is True
    assert restored_hash == backup_hash

    ok_fail, _, _ = rb.execute_rollback(
        backup_path=backup_path, expected_backup_hash=backup_hash, executor=_FailExecutor()
    )
    assert ok_fail is False
