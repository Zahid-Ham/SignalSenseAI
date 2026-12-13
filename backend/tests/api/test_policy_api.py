"""API & integration tests for Policy Management, Dry-Run, Approval, Rollback, and Audit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.analysis import AnalysisRunRecord
from app.models.incident import DetectionEvaluationRecord, ServiceHealthSnapshotRecord
from app.models.recommendation import RecommendationRecord, RecommendationRunRecord
from app.policies.config_registry import ConfigRegistry
from app.policies.policy_validator import StructuralOnlyCollectorValidator
from app.services.policy_service import PolicyService
from fastapi.testclient import TestClient

BASELINE_YAML = (
    Path(__file__).resolve().parents[3] / "infrastructure/otel-collector/profiles/baseline.yaml"
)


class _SuccessExecutor:
    def activate_and_verify(self, *, candidate_yaml_path: str, expected_hash: str):
        return True, {"activated_hash": expected_hash}


class _FailApplyExecutor:
    def activate_and_verify(self, *, candidate_yaml_path: str, expected_hash: str):
        return False, {"error": "Simulated Collector health failure"}


class _OkRollbackExecutor:
    def activate_and_verify_restored(self, *, restored_hash: str):
        return True, {"restored_hash": restored_hash}


def _seed_recommendation_and_health(app) -> str:
    now = datetime.now(UTC)
    with app.state.session_factory() as session:
        session.add(
            DetectionEvaluationRecord(
                id="eval-1",
                started_at=now - timedelta(minutes=1),
                completed_at=now - timedelta(minutes=1),
                window_start=now - timedelta(minutes=3),
                window_end=now - timedelta(minutes=1),
                services_evaluated=1,
                successful_observations=1,
                config_fingerprint="test-fp",
                status="completed",
            )
        )
        session.add(
            ServiceHealthSnapshotRecord(
                id="shs-1",
                evaluation_id="eval-1",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                health_state="healthy",
                request_rate=2.0,
                technical_error_rate=0.0,
                p95_latency_ms=45.0,
                completeness="complete",
                confidence="high",
                observed_at=now - timedelta(minutes=1),
            )
        )
        session.add(
            AnalysisRunRecord(
                id="arun-1",
                window_start=now - timedelta(minutes=16),
                window_end=now - timedelta(minutes=1),
                algorithm_version="1.0.0",
                config_fingerprint="arun-fp",
                status="completed",
                started_at=now - timedelta(minutes=2),
                completed_at=now - timedelta(minutes=1),
            )
        )
        session.add(
            RecommendationRunRecord(
                id="rrun-1",
                analysis_run_id="arun-1",
                health_evaluation_id="eval-1",
                status="completed",
                total_generated=1,
                eligible_count=1,
                deferred_count=0,
                blocked_count=0,
                manual_review_count=0,
                algorithm_version="1.0.0",
                config_fingerprint="rrun-fp",
                created_at=now - timedelta(minutes=1),
            )
        )
        session.flush()
        rec_id = "rec-log-1"
        session.add(
            RecommendationRecord(
                id=rec_id,
                generation_run_id="rrun-1",
                fingerprint="fp-log-1",
                version=1,
                category="repetitive_noise_log_reduction",
                signal_type="logs",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                target_identifier="demo_noise_repetitive_log",
                title="Filter synthetic repetitive log noise",
                problem_description="Repetitive synthetic logs",
                proposed_optimisation="Drop synthetic repetitive heartbeat logs",
                analysis_run_id="arun-1",
                health_evaluation_id="eval-1",
                diagnostic_risk="low",
                evidence_confidence="high",
                eligibility_status="eligible_for_review",
                review_status="open",
                priority_tier="high",
                priority_score=85.0,
                protection_constraints_json=["Preserve WARN/ERROR/audit logs"],
                proposed_action_json={
                    "action_type": "apply_collector_log_filter",
                    "target_signal": "logs",
                    "target_service": "signalsense-demo/payment-service",
                    "target_identifier": "demo_noise_repetitive_log",
                    "requires_source_code_change": False,
                    "supports_collector_policy": True,
                    "parameters": {},
                },
                estimated_financial_impact_json={"available": True},
                supporting_evidence_json={"analysis_run_id": "arun-1"},
                freshness_json={"analysis_stale": False},
                algorithm_version="1.0.0",
                config_fingerprint="rec-fp-1",
                created_at=now - timedelta(minutes=1),
                updated_at=now - timedelta(minutes=1),
            )
        )
        session.commit()
        return rec_id


def test_policy_api_lifecycle_dry_run_apply_rollback_and_audit(tmp_path: Path) -> None:
    col_dir = tmp_path / "otel-collector"
    (col_dir / "profiles").mkdir(parents=True)
    raw = BASELINE_YAML.read_bytes()
    (col_dir / "profiles" / "baseline.yaml").write_bytes(raw)
    (col_dir / "config.yaml").write_bytes(raw)

    db_path = tmp_path / "test_policy.db"
    settings = Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    app = create_app(settings=settings)

    with TestClient(app) as client:
        Base.metadata.create_all(bind=app.state.db_engine)
        rec_id = _seed_recommendation_and_health(app)
        reg = ConfigRegistry(collector_dir=col_dir)
        app.state.policy_service = PolicyService(
            settings=settings,
            session_factory=app.state.session_factory,
            audit_service=app.state.audit_service,
            recommendation_service=app.state.recommendation_service,
            incident_service=app.state.incident_service,
            registry=reg,
            collector_validator=StructuralOnlyCollectorValidator(),
            deployment_executor=_SuccessExecutor(),
            rollback_executor=_OkRollbackExecutor(),
        )

        # 1. Create draft from recommendation
        c_resp = client.post("/api/v1/policies", json={"recommendation_id": rec_id})
        assert c_resp.status_code == 201
        pol = c_resp.json()
        pid = pol["id"]
        assert pol["latest_status"] == "draft"

        # 2. Dry-run does not mutate active config.yaml
        dr_resp = client.post(
            f"/api/v1/policies/{pid}/dry-run", json={"run_official_collector": True}
        )
        assert dr_resp.status_code == 200
        dr = dr_resp.json()
        assert dr["dry_run_non_mutating_verified"] is True
        assert dr["active_config_hash_before"] == dr["active_config_hash_after"]

        # 3. Validate & Diff
        v_resp = client.post(
            f"/api/v1/policies/{pid}/validate", json={"run_official_collector": True}
        )
        assert v_resp.status_code == 200
        assert v_resp.json()["status"] == "passed"
        diff_resp = client.get(f"/api/v1/policies/{pid}/diff")
        assert diff_resp.status_code == 200
        assert "filter/signalsense_noise_logs" in diff_resp.json()["added_processors"]

        # 4. Approve bound to candidate hash
        a_resp = client.post(
            f"/api/v1/policies/{pid}/approve",
            json={"approved_by": "qa-operator", "approval_reason": "Dry-run and diff verified"},
        )
        assert a_resp.status_code == 200

        # 5. Apply via controlled executor
        ap_resp = client.post(f"/api/v1/policies/{pid}/apply", json={"requested_by": "qa-operator"})
        assert ap_resp.status_code == 200
        assert ap_resp.json()["status"] == "applied"

        # 6. Configuration status & overview integration
        cfg_resp = client.get("/api/v1/policies/configuration/status")
        assert cfg_resp.status_code == 200
        assert cfg_resp.json()["verified_active_policy_id"] == pid

        # 7. Manual rollback works
        rb_resp = client.post(
            f"/api/v1/policies/{pid}/rollback",
            json={"reason": "Test manual rollback", "actor": "qa-operator"},
        )
        assert rb_resp.status_code == 200
        assert rb_resp.json()["status"] == "rolled_back"

        # 8. Failure-triggered automatic rollback
        v2_resp = client.post(
            f"/api/v1/policies/{pid}/versions",
            json={
                "parameters": {
                    "category": "repetitive_log_filter",
                    "log_filter": {"target_service_name": "payment-service"},
                },
                "reason": "Test auto-rollback on failure",
            },
        )
        assert v2_resp.status_code == 201
        assert (
            client.post(
                f"/api/v1/policies/{pid}/validate", json={"run_official_collector": True}
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/policies/{pid}/approve",
                json={"approved_by": "qa-operator", "approval_reason": "Approve v2"},
            ).status_code
            == 200
        )
        app.state.policy_service._deployment_executor = _FailApplyExecutor()
        fail_ap = client.post(f"/api/v1/policies/{pid}/apply", json={"requested_by": "qa-operator"})
        assert fail_ap.status_code == 200
        assert fail_ap.json()["status"] == "rolled_back"

        # 9. Audit trail persisted
        aud_resp = client.get(f"/api/v1/audit?policy_id={pid}")
        assert aud_resp.status_code == 200
        assert aud_resp.json()["total"] >= 5
