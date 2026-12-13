"""API & integration tests for the Budget Governor, Scheduler, and Overview (Command 14)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.incident import (
    DetectionEvaluationRecord,
    ServiceHealthSnapshotRecord,
)
from app.models.policy import PolicyRecord, PolicyVersionRecord
from app.policies.config_generator import CollectorConfigGenerator
from app.policies.config_registry import ConfigRegistry
from app.policies.models import LogFilterParams, PolicyConfigParams
from app.policies.policy_validator import StructuralOnlyCollectorValidator
from app.services.governor_service import GovernorService
from app.services.policy_service import PolicyService
from app.workers.governor_worker import GovernorScheduler, GovernorWorker
from fastapi.testclient import TestClient

BASELINE_YAML = (
    Path(__file__).resolve().parents[3] / "infrastructure/otel-collector/profiles/baseline.yaml"
)


class _MockGovernorExecutor:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.applied: list[str] = []
        self.rolled_back: list[str | None] = []

    def execute_apply(self, *, deployment_id: str, actor: str) -> tuple[bool, str]:
        if self.should_fail:
            return False, "simulated apply failure"
        self.applied.append(deployment_id)
        return True, "ok"

    def execute_rollback(
        self, *, deployment_id: str | None, reason: str, actor: str
    ) -> tuple[bool, str]:
        if self.should_fail:
            return False, "simulated rollback failure"
        self.rolled_back.append(deployment_id)
        return True, "ok"


def _seed_healthy_policy_and_health(app, baseline_text: str) -> tuple[str, str]:
    now = datetime.now(UTC)
    gen = CollectorConfigGenerator()
    cand_yaml, cand_hash, _ = gen.generate(
        baseline_yaml_text=baseline_text,
        params=PolicyConfigParams(
            category="repetitive_log_filter",
            log_filter=LogFilterParams(target_service_name="payment-service"),
        ),
    )
    with app.state.session_factory() as session:
        session.add(
            PolicyRecord(
                id="pol-log-1",
                name="Healthy Log Filter",
                description="Filter repetitive synthetic logs",
                category="repetitive_log_filter",
                signal="logs",
                target_service="signalsense-demo/payment-service",
                current_version=1,
                latest_status="approved",
            )
        )
        session.flush()
        session.add(
            PolicyVersionRecord(
                id="pver-1",
                policy_id="pol-log-1",
                version=1,
                status="approved",
                parameters_json={
                    "category": "repetitive_log_filter",
                    "log_filter": {"target_service_name": "payment-service"},
                },
                risk_assessment="low",
                candidate_yaml=cand_yaml,
                config_hash=cand_hash,
                baseline_config_hash="base",
            )
        )
        session.add(
            DetectionEvaluationRecord(
                id="ev-1",
                started_at=now - timedelta(seconds=10),
                completed_at=now - timedelta(seconds=5),
                window_start=now - timedelta(minutes=2),
                window_end=now - timedelta(seconds=5),
                services_evaluated=1,
                successful_observations=1,
                config_fingerprint="fp",
                status="completed",
            )
        )
        session.flush()
        session.add(
            ServiceHealthSnapshotRecord(
                id="shs-1",
                evaluation_id="ev-1",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                health_state="healthy",
                request_rate=2.0,
                technical_error_rate=0.0,
                p95_latency_ms=40.0,
                completeness="complete",
                confidence="high",
                observed_at=now - timedelta(seconds=5),
            )
        )
        session.commit()
    return "pol-log-1", cand_hash


def test_governor_api_loop_pending_worker_and_scheduler(tmp_path: Path) -> None:
    col_dir = tmp_path / "otel-collector"
    (col_dir / "profiles").mkdir(parents=True)
    raw = BASELINE_YAML.read_bytes()
    (col_dir / "profiles" / "baseline.yaml").write_bytes(raw)
    (col_dir / "config.yaml").write_bytes(raw)

    db_path = tmp_path / "test_gov.db"
    settings = Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        Base.metadata.create_all(bind=app.state.db_engine)
        pid, _ = _seed_healthy_policy_and_health(app, BASELINE_YAML.read_text(encoding="utf-8"))
        reg = ConfigRegistry(collector_dir=col_dir)
        app.state.policy_service = PolicyService(
            settings=settings,
            session_factory=app.state.session_factory,
            audit_service=app.state.audit_service,
            recommendation_service=app.state.recommendation_service,
            incident_service=app.state.incident_service,
            registry=reg,
            collector_validator=StructuralOnlyCollectorValidator(),
        )
        mock_exec = _MockGovernorExecutor()
        gov_svc = GovernorService(
            settings=settings,
            session_factory=app.state.session_factory,
            policy_service=app.state.policy_service,
            audit_service=app.state.audit_service,
            registry=reg,
            transition_executor=mock_exec,
        )
        app.state.governor_service = gov_svc

        # 1. Default mode is disabled
        st0 = client.get("/api/v1/governor/status")
        assert st0.status_code == 200
        assert st0.json()["enabled"] is False
        assert st0.json()["control_mode"] == "disabled"

        # 2. Update budget & settings (0s hysteresis for unit API test)
        assert (
            client.put(
                "/api/v1/governor/budget",
                json={
                    "monthly_budget_usd": "150.00",
                    "currency": "USD",
                    "warning_threshold_pct": 80.0,
                },
            ).status_code
            == 200
        )
        assert (
            client.put(
                "/api/v1/governor/settings",
                json={
                    "min_healthy_observation_seconds": 0,
                    "min_consecutive_healthy_evaluations": 1,
                    "recovery_stabilisation_seconds": 0,
                    "optimisation_cooldown_seconds": 0,
                },
            ).status_code
            == 200
        )

        # 3. Authorise profiles
        assert (
            client.post(
                "/api/v1/governor/profiles/authorise",
                json={
                    "profile_id": "healthy",
                    "policy_id": pid,
                    "authorised_by": "qa-op",
                    "reason": "Authorise healthy log filter",
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/governor/profiles/authorise",
                json={
                    "profile_id": "incident",
                    "authorised_by": "qa-op",
                    "reason": "Authorise incident restoration",
                },
            ).status_code
            == 200
        )

        # 4. Advisory mode evaluates without mutating
        assert client.post("/api/v1/governor/enable", json={"mode": "advisory"}).status_code == 200
        adv_ev = client.post("/api/v1/governor/evaluate").json()
        assert adv_ev["decision"]["desired_mode"] == "healthy_optimised"
        assert adv_ev["decision"]["deployment_authorised"] is False
        assert adv_ev["transition_id"] is None

        # 5. Missing execution worker leaves transition pending_execution
        # Validate & approve pol-log-1 via PolicyService so apply_policy preflight passes
        with app.state.session_factory() as s:
            from app.repositories.policy_repository import PolicyRepository

            PolicyRepository(s).update_version_state(policy_id=pid, version=1, new_status="draft")
            s.commit()
        assert (
            client.post(
                f"/api/v1/policies/{pid}/validate", json={"run_official_collector": True}
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/policies/{pid}/approve",
                json={"approved_by": "qa-op", "approval_reason": "Valid approval"},
            ).status_code
            == 200
        )

        gov_svc._transition_executor = None
        assert client.post("/api/v1/governor/enable", json={"mode": "automatic"}).status_code == 200
        pend_ev = client.post("/api/v1/governor/evaluate").json()
        assert pend_ev["transition_id"] is not None
        tr_detail = client.get(f"/api/v1/governor/transitions/{pend_ev['transition_id']}").json()
        assert tr_detail["status"] == "pending_execution"

        # 6. Manual override & release + disable
        assert (
            client.post(
                "/api/v1/governor/override",
                json={
                    "target_profile": "baseline",
                    "reason": "Operator check",
                    "duration_minutes": 10,
                },
            ).status_code
            == 200
        )
        assert client.post("/api/v1/governor/override/release").status_code == 200
        assert client.post("/api/v1/governor/disable").status_code == 200

        # 7. Decisions, overview summary helper & scheduler startup/shutdown
        assert len(client.get("/api/v1/governor/decisions").json()["items"]) >= 2
        gov_sum = app.state.dashboard_service._read_latest_governor_summary()
        assert gov_sum is not None
        assert "operating_mode" in gov_sum
        assert "verified_active_profile" in gov_sum

        sched = GovernorScheduler(GovernorWorker(gov_svc), interval_seconds=60)
        sched.start()
        sched.shutdown()
