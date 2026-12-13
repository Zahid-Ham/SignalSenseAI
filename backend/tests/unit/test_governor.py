"""Unit tests for the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from app.intelligence.adaptive_sampling.sampling_engine import AdaptiveSamplingEngine
from app.intelligence.adaptive_sampling.sampling_profiles import build_default_profile_registry
from app.intelligence.anomaly_detection.models import GovernorHealthContract
from app.intelligence.budget_governor.budget_manager import evaluate_budget
from app.intelligence.budget_governor.config import BudgetConfig, GovernorConfig
from app.intelligence.budget_governor.governor import (
    BudgetGovernorEngine,
    StandingAuthorisationSpec,
)
from app.intelligence.budget_governor.health_state_manager import assess_governor_health
from app.intelligence.budget_governor.incident_mode_controller import (
    HysteresisState,
    update_hysteresis_state,
)
from app.policies.config_registry import ConfigRegistry, detect_configuration_drift

BASELINE_YAML = (
    Path(__file__).resolve().parents[3] / "infrastructure/otel-collector/profiles/baseline.yaml"
)


def test_governor_precedence_hysteresis_cooldown_and_budget_exception() -> None:
    now = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
    profiles = build_default_profile_registry(
        baseline_hash="base-hash",
        healthy_policy_id="pol-1",
        healthy_policy_version=1,
        healthy_config_hash="healthy-hash",
    )
    auths = {
        "healthy": StandingAuthorisationSpec(
            authorisation_id="auth-1",
            profile_id="healthy",
            policy_id="pol-1",
            policy_version=1,
            config_hash="healthy-hash",
            allowed_directions=["baseline->healthy"],
            authorised_by="op-1",
            expires_at=now + timedelta(hours=12),
        ),
        "incident": StandingAuthorisationSpec(
            authorisation_id="auth-2",
            profile_id="incident",
            config_hash="base-hash",
            allowed_directions=["healthy->incident"],
            authorised_by="op-1",
            expires_at=now + timedelta(hours=12),
        ),
    }
    engine = BudgetGovernorEngine()
    cfg = GovernorConfig(
        control_mode="automatic",
        min_healthy_observation_seconds=60,
        min_consecutive_healthy_evaluations=2,
        recovery_stabilisation_seconds=30,
        optimisation_cooldown_seconds=60,
    )

    # 1. Duplicate evaluation of the SAME observation does not advance healthy count twice
    hyst = HysteresisState()
    hyst = update_hysteresis_state(
        state=hyst, health_state="healthy", health_evaluation_id="ev-1", now=now
    )
    hyst = update_hysteresis_state(
        state=hyst,
        health_state="healthy",
        health_evaluation_id="ev-1",
        now=now + timedelta(seconds=10),
    )
    assert hyst.consecutive_healthy_count == 1

    # Second independent evaluation + sufficient duration unlocks healthy_optimised
    t_ready = now + timedelta(seconds=70)
    hyst = update_hysteresis_state(
        state=hyst, health_state="healthy", health_evaluation_id="ev-2", now=t_ready
    )
    assert hyst.consecutive_healthy_count == 2

    healthy_contract = GovernorHealthContract(
        global_health_state="healthy",
        service_health_states={"demo/gw": "healthy"},
        active_incident_count=0,
    )
    h_ok = assess_governor_health(
        contract=healthy_contract,
        health_evaluation_id="ev-2",
        evaluated_at=t_ready - timedelta(seconds=5),
        now=t_ready,
    )
    b_ok = evaluate_budget(
        budget=BudgetConfig(monthly_budget_usd=Decimal("100.00")),
        projected_monthly_cost=Decimal("50.00"),
        estimated_monthly_savings=Decimal("10.00"),
        cost_created_at=t_ready - timedelta(minutes=2),
        health_state="healthy",
        now=t_ready,
    )
    dec = engine.evaluate(
        now=t_ready,
        config=cfg,
        previous_mode="baseline",
        verified_active_profile="baseline",
        active_config_hash="base-hash",
        drift_status="in_sync",
        deployment_lock_active=False,
        health=h_ok,
        budget=b_ok,
        hysteresis=hyst,
        profiles=profiles,
        authorisations=auths,
    )
    assert dec.desired_mode == "healthy_optimised"
    assert dec.requested_profile == "healthy"
    assert dec.deployment_authorised is True

    # 2. Active incident immediately restores diagnostic profile even inside optimisation cooldown
    #    and even if budget is exceeded (records budget exception instead of sacrificing visibility)
    hyst.last_optimisation_transition_at = t_ready
    inc_contract = GovernorHealthContract(
        global_health_state="incident",
        service_health_states={"demo/gw": "incident"},
        active_incident_count=1,
        affected_services=["demo/gw"],
    )
    t_inc = t_ready + timedelta(seconds=15)
    h_inc = assess_governor_health(
        contract=inc_contract,
        health_evaluation_id="ev-3",
        evaluated_at=t_inc - timedelta(seconds=2),
        now=t_inc,
    )
    b_over = evaluate_budget(
        budget=BudgetConfig(monthly_budget_usd=Decimal("100.00")),
        projected_monthly_cost=Decimal("150.00"),
        estimated_monthly_savings=Decimal("10.00"),
        cost_created_at=t_inc - timedelta(minutes=2),
        health_state="incident",
        now=t_inc,
    )
    assert b_over.budget_exception_active is True
    dec_inc = engine.evaluate(
        now=t_inc,
        config=cfg,
        previous_mode="healthy_optimised",
        verified_active_profile="healthy",
        active_config_hash="healthy-hash",
        drift_status="in_sync",
        deployment_lock_active=False,
        health=h_inc,
        budget=b_over,
        hysteresis=hyst,
        profiles=profiles,
        authorisations=auths,
        manual_override_profile="healthy",  # Manual override cannot bypass active incident!
    )
    assert dec_inc.desired_mode == "incident"
    assert dec_inc.requested_profile == "incident"
    assert dec_inc.deployment_authorised is True

    # 3. Unknown / stale health blocks visibility-reducing optimisation
    h_stale = assess_governor_health(
        contract=healthy_contract,
        health_evaluation_id="ev-2",
        evaluated_at=t_inc - timedelta(minutes=30),
        now=t_inc,
        max_health_age_seconds=600,
    )
    assert h_stale.aggregated_state == "unknown"
    dec_stale = engine.evaluate(
        now=t_inc,
        config=cfg,
        previous_mode="baseline",
        verified_active_profile="baseline",
        active_config_hash="base-hash",
        drift_status="in_sync",
        deployment_lock_active=False,
        health=h_stale,
        budget=b_ok,
        hysteresis=hyst,
        profiles=profiles,
        authorisations=auths,
    )
    assert dec_stale.desired_mode == "unknown"
    assert dec_stale.deployment_authorised is False


def test_adaptive_sampling_deferred_and_semantic_drift_check(tmp_path: Path) -> None:
    profiles = build_default_profile_registry(baseline_hash="base-hash")
    assess = AdaptiveSamplingEngine().assess(health_state="healthy", profile=profiles["healthy"])
    assert assess.trace_sampling_supported is False
    assert assess.recommended_healthy_trace_pct == 100.0

    # Semantic baseline drift check: comment-only diff is in_sync; structural diff is drift_detected
    col_dir = tmp_path / "otel-collector"
    (col_dir / "profiles").mkdir(parents=True)
    raw = BASELINE_YAML.read_text(encoding="utf-8")
    (col_dir / "profiles" / "baseline.yaml").write_text(raw, encoding="utf-8")
    (col_dir / "config.yaml").write_text("# Extra comment\n" + raw, encoding="utf-8")
    reg = ConfigRegistry(collector_dir=col_dir)
    drift, _, _ = detect_configuration_drift(
        registry=reg, expected_active_hash=reg.get_baseline_hash(), runtime_verified=True
    )
    assert drift == "in_sync"

    (col_dir / "config.yaml").write_text("extensions: {}\n", encoding="utf-8")
    drift_real, _, _ = detect_configuration_drift(
        registry=reg, expected_active_hash=reg.get_baseline_hash(), runtime_verified=True
    )
    assert drift_real == "drift_detected"


def test_governor_expired_auth_cooldown_and_interrupted_recovery() -> None:
    now = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    profiles = build_default_profile_registry(
        baseline_hash="base-hash",
        healthy_policy_id="pol-1",
        healthy_policy_version=1,
        healthy_config_hash="healthy-hash",
    )
    expired_auths = {
        "healthy": StandingAuthorisationSpec(
            authorisation_id="auth-exp",
            profile_id="healthy",
            policy_id="pol-1",
            policy_version=1,
            config_hash="healthy-hash",
            allowed_directions=["baseline->healthy"],
            authorised_by="op-1",
            expires_at=now - timedelta(minutes=1),
        )
    }
    engine = BudgetGovernorEngine()
    cfg = GovernorConfig(
        control_mode="automatic",
        min_healthy_observation_seconds=0,
        min_consecutive_healthy_evaluations=1,
        recovery_stabilisation_seconds=0,
        optimisation_cooldown_seconds=120,
    )
    hyst = HysteresisState(
        consecutive_healthy_count=2,
        last_optimisation_transition_at=now - timedelta(seconds=30),
    )
    # Interrupted recovery resets consecutive_healthy_count
    hyst_interrupted = update_hysteresis_state(
        state=hyst, health_state="recovering", health_evaluation_id="ev-r1", now=now
    )
    assert hyst_interrupted.consecutive_healthy_count == 0
    hyst_interrupted = update_hysteresis_state(
        state=hyst_interrupted,
        health_state="incident",
        health_evaluation_id="ev-inc",
        now=now + timedelta(seconds=5),
    )
    assert hyst_interrupted.consecutive_healthy_count == 0
    assert hyst_interrupted.recovery_stabilisation_started_at is None

    # Expired standing authorisation & active cooldown both block healthy optimisation
    healthy_contract = GovernorHealthContract(
        global_health_state="healthy",
        service_health_states={"demo/gw": "healthy"},
        active_incident_count=0,
    )
    h_ok = assess_governor_health(
        contract=healthy_contract,
        health_evaluation_id="ev-ok",
        evaluated_at=now,
        now=now,
    )
    b_ok = evaluate_budget(
        budget=BudgetConfig(monthly_budget_usd=Decimal("100.00")),
        projected_monthly_cost=Decimal("20.00"),
        estimated_monthly_savings=Decimal("5.00"),
        cost_created_at=now,
        health_state="healthy",
        now=now,
    )
    dec = engine.evaluate(
        now=now,
        config=cfg,
        previous_mode="baseline",
        verified_active_profile="baseline",
        active_config_hash="base-hash",
        drift_status="in_sync",
        deployment_lock_active=False,
        health=h_ok,
        budget=b_ok,
        hysteresis=hyst,
        profiles=profiles,
        authorisations=expired_auths,
    )
    assert dec.deployment_authorised is False
    assert any("cooldown" in b.lower() for b in dec.blocking_conditions)

    # Without cooldown, expired standing authorisation blocks healthy optimisation
    hyst_no_cd = HysteresisState(consecutive_healthy_count=2)
    dec_exp = engine.evaluate(
        now=now,
        config=cfg,
        previous_mode="baseline",
        verified_active_profile="baseline",
        active_config_hash="base-hash",
        drift_status="in_sync",
        deployment_lock_active=False,
        health=h_ok,
        budget=b_ok,
        hysteresis=hyst_no_cd,
        profiles=profiles,
        authorisations=expired_auths,
    )
    assert dec_exp.deployment_authorised is False
    assert any("expired" in b.lower() for b in dec_exp.blocking_conditions)
