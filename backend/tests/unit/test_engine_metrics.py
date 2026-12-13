"""Unit tests for bounded-cardinality Prometheus intelligence metrics & Grafana dashboards."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime

from app.core.config import REPO_ROOT, Settings
from app.db.base import Base
from app.db.session import create_db_engine, create_session_factory
from app.models.analysis import AnalysisRunRecord, WasteFindingRecord
from app.models.cost import CostSnapshotRecord, SavingsEstimateRecord
from app.models.evaluation import EvaluationRecord
from app.models.governor import (
    GovernorBudgetRecord,
    GovernorStateRecord,
    GovernorTransitionRecord,
)
from app.models.incident import (
    DetectionEvaluationRecord,
    IncidentRecord,
    ServiceHealthSnapshotRecord,
)
from app.models.pricing import PricingProfileRecord, PricingSnapshotRecord
from app.models.recommendation import RecommendationRecord, RecommendationRunRecord
from app.observability.engine_metrics import BackendMetricsExporter
from prometheus_client.parser import text_string_to_metric_families

_FORBIDDEN_HIGH_CARDINALITY_LABELS = {
    "policy_id",
    "trace_id",
    "span_id",
    "request_id",
    "evaluation_id",
    "recommendation_id",
    "incident_id",
    "user_id",
    "session_id",
    "order_id",
}


def _parse_families(payload: bytes) -> dict[str, list[tuple[dict[str, str], float]]]:
    text = payload.decode("utf-8")
    parsed: dict[str, list[tuple[dict[str, str], float]]] = {}
    for fam in text_string_to_metric_families(text):
        samples = [(dict(s.labels), float(s.value)) for s in fam.samples]
        parsed[fam.name] = samples
    return parsed


def test_metrics_exporter_empty_db_distinguishes_unavailable_from_zero(
    make_settings: Callable[..., Settings],
) -> None:
    engine = create_db_engine(make_settings())
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    exporter = BackendMetricsExporter(session_factory=session_factory)

    payload1, content_type = exporter.render()
    assert "text/plain" in content_type
    families1 = _parse_families(payload1)

    assert families1["signalsense_backend_up"] == [({}, 1.0)]
    assert families1["signalsense_evaluation_trace_sampling_supported"] == [({}, 0.0)]
    assert families1["signalsense_analysis_runs_count"] == [({}, 0.0)]

    # Unavailable persisted snapshots must NOT be fabricated as 0
    assert "signalsense_cost_total_monthly_usd" not in families1
    assert "signalsense_budget_monthly_usd" not in families1
    assert "signalsense_budget_utilisation_pct" not in families1
    assert "signalsense_governor_control_mode" not in families1
    assert "signalsense_governor_operating_mode" not in families1
    assert "signalsense_evaluation_noise_log_reduction_pct" not in families1

    # Repeated scrapes do not mutate counters or insert governor/budget rows
    exporter.record_http_request(method="GET", status_code=200, duration_seconds=0.015)
    payload2, _ = exporter.render()
    payload3, _ = exporter.render()
    f2 = _parse_families(payload2)
    f3 = _parse_families(payload3)
    assert f2["signalsense_api_requests"] == f3["signalsense_api_requests"]

    with session_factory() as session:
        assert session.query(GovernorStateRecord).count() == 0
        assert session.query(GovernorBudgetRecord).count() == 0
    engine.dispose()


def test_metrics_exporter_populated_db_and_bounded_labels(
    make_settings: Callable[..., Settings],
) -> None:
    engine = create_db_engine(make_settings())
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)
    now = datetime.now(UTC)

    with session_factory() as session:
        session.add(
            AnalysisRunRecord(
                id="run-1",
                status="completed",
                window_start=now,
                window_end=now,
                window_preset="15m",
                algorithm_version="1.0.0",
                config_fingerprint="cfg-1",
                started_at=now,
                completed_at=now,
                duration_ms=250.0,
            )
        )
        session.add(
            WasteFindingRecord(
                id="f-1",
                analysis_run_id="run-1",
                finding_key="fk-1",
                signal_type="logs",
                finding_category="repetitive_log",
                service_id="signalsense-demo/api-gateway",
                service_name="api-gateway",
                service_namespace="signalsense-demo",
                target_identifier="noise_marker",
                title="Noise logs",
                explanation="Synthetic noise",
                measurement_units="records",
                measurement_completeness="complete",
                waste_severity="medium",
                confidence="high",
                diagnostic_risk="low",
                protection_status="optimisation_candidate",
            )
        )
        session.add(
            WasteFindingRecord(
                id="f-2",
                analysis_run_id="run-1",
                finding_key="fk-2",
                signal_type="traces",
                finding_category="error_trace",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                target_identifier="payment_error",
                title="Protected error trace",
                explanation="Must remain protected",
                measurement_units="traces",
                measurement_completeness="complete",
                waste_severity="low",
                confidence="high",
                diagnostic_risk="high",
                protection_status="protected",
                protection_reasons=["technical_error"],
            )
        )
        session.add(
            PricingProfileRecord(
                id="pp-1",
                profile_name="default",
                pricing_model_type="generic_observability",
                pricing_version="1.0.0",
                snapshot_hash="pp-hash",
            )
        )
        session.add(
            PricingSnapshotRecord(
                id="ps-1",
                profile_id="pp-1",
                profile_name="default",
                pricing_version="1.0.0",
                currency="USD",
                snapshot_hash="ps-hash",
            )
        )
        session.flush()
        session.add(
            CostSnapshotRecord(
                id="cost-1",
                pricing_profile_id="pp-1",
                pricing_snapshot_id="ps-1",
                analysis_run_id="run-1",
                window_start=now,
                window_end=now,
                window_preset="15m",
                observation_seconds="900",
                currency="USD",
                completeness="complete",
                monthly_total_cost="12.50",
                daily_total_cost="0.41",
                signal_breakdown_json={
                    "logs": {"monthly_cost": "8.00"},
                    "metrics": {"monthly_cost": "4.50"},
                },
                created_at=now,
            )
        )
        session.add(
            SavingsEstimateRecord(
                id="sav-1",
                cost_snapshot_id="cost-1",
                analysis_run_id="run-1",
                pricing_snapshot_id="ps-1",
                currency="USD",
                baseline_monthly_cost="12.50",
                conservative_monthly_savings="3.00",
                base_monthly_savings="4.50",
                optimistic_monthly_savings="6.00",
                created_at=now,
            )
        )
        session.add(
            DetectionEvaluationRecord(
                id="det-1",
                started_at=now,
                completed_at=now,
                window_start=now,
                window_end=now,
                config_fingerprint="det-cfg",
                status="completed",
            )
        )
        session.add(
            RecommendationRunRecord(
                id="rec-run-1",
                analysis_run_id="run-1",
                cost_snapshot_id="cost-1",
                health_evaluation_id="det-1",
                status="completed",
                algorithm_version="1.0.0",
                config_fingerprint="rec-cfg",
                created_at=now,
            )
        )
        session.flush()
        session.add(
            RecommendationRecord(
                id="rec-1",
                generation_run_id="rec-run-1",
                fingerprint="rec-fp-1",
                category="log_filtering",
                signal_type="logs",
                service_id="signalsense-demo/api-gateway",
                service_name="api-gateway",
                service_namespace="signalsense-demo",
                target_identifier="noise_marker",
                title="Filter noise logs",
                problem_description="Synthetic noise",
                proposed_optimisation="Drop synthetic noise",
                analysis_run_id="run-1",
                diagnostic_risk="low",
                evidence_confidence="high",
                eligibility_status="eligible",
                priority_tier="medium",
                priority_score=75.0,
                algorithm_version="1.0.0",
                config_fingerprint="rec-cfg",
                created_at=now,
            )
        )
        session.add(
            IncidentRecord(
                id="inc-1",
                fingerprint="inc-fp-1",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                category="technical_error",
                severity="critical",
                lifecycle_state="active",
                title="Payment failure spike",
                summary="High error rate",
                first_observed_at=now,
                latest_observed_at=now,
                config_fingerprint="inc-cfg",
            )
        )
        session.add(
            ServiceHealthSnapshotRecord(
                id="hlth-1",
                evaluation_id="det-1",
                service_id="signalsense-demo/payment-service",
                service_name="payment-service",
                service_namespace="signalsense-demo",
                health_state="incident",
                completeness="complete",
                confidence="high",
                observed_at=now,
            )
        )
        session.add(
            GovernorTransitionRecord(
                id="tr-1",
                decision_id="dec-1",
                from_profile="healthy",
                to_profile="incident",
                from_mode="healthy_optimised",
                to_mode="incident",
                status="completed",
                trigger_reason="Incident restoration",
                duration_seconds=1.42,
            )
        )
        session.add(
            EvaluationRecord(
                id="eval-1",
                name="Log Filter Evaluation",
                description="Log overload before vs after",
                experiment_type="baseline_vs_optimised",
                scenario_name="log_overload",
                status="completed_with_limitations",
                seed=42,
                comparison_json={
                    "signal_comparisons": [
                        {
                            "name": "eligible_synthetic_noise_logs",
                            "baseline_value": 100.0,
                            "optimised_value": 0.0,
                            "reduction_pct": 100.0,
                        },
                        {
                            "name": "protected_logs",
                            "baseline_value": 120.0,
                            "optimised_value": 120.0,
                        },
                    ]
                },
                financial_json={"achieved_log_monthly_savings_usd": 4.25},
                created_at=now,
                completed_at=now,
            )
        )
        session.commit()

    exporter = BackendMetricsExporter(session_factory=session_factory)
    payload, _ = exporter.render()
    families = _parse_families(payload)

    assert ({"signal": "logs", "classification": "optimisation_candidate"}, 1.0) in families[
        "signalsense_analysis_findings_count"
    ]
    assert ({"signal": "traces", "classification": "protected"}, 1.0) in families[
        "signalsense_analysis_findings_count"
    ]
    assert families["signalsense_cost_total_monthly_usd"] == [({}, 12.5)]
    assert ({"tier": "conservative"}, 3.0) in families["signalsense_cost_savings_monthly_usd"]
    assert ({"severity": "critical"}, 1.0) in families["signalsense_incidents_active"]
    assert ({"service": "payment-service"}, 4.0) in families["signalsense_service_health_state"]
    assert ({"status": "completed"}, 1.0) in families["signalsense_governor_transitions_count"]
    assert families["signalsense_evaluation_noise_log_reduction_pct"] == [({}, 100.0)]
    assert families["signalsense_evaluation_protected_log_retention_pct"] == [({}, 100.0)]
    assert families["signalsense_evaluation_achieved_log_savings_usd"] == [({}, 4.25)]

    # Verify bounded labels across every exported sample
    for fam_name, samples in families.items():
        for lbls, _val in samples:
            overlap = set(lbls.keys()) & _FORBIDDEN_HIGH_CARDINALITY_LABELS
            assert not overlap, f"{fam_name} exposed forbidden label(s): {overlap}"

    engine.dispose()


def test_provisioned_grafana_dashboards_structure_and_queries() -> None:
    dashboards_dir = REPO_ROOT / "infrastructure" / "grafana" / "dashboards"
    expected_files = {
        "system-overview.json": "signalsense-infra-overview",
        "telemetry-overview.json": "signalsense-telemetry-overview",
        "cost-intelligence.json": "signalsense-cost-intelligence",
        "cardinality-analysis.json": "signalsense-cardinality-analysis",
        "incident-monitoring.json": "signalsense-incident-monitoring",
        "optimisation-results.json": "signalsense-optimisation-results",
    }
    valid_ds_uids = {
        "signalsense-prometheus",
        "signalsense-loki",
        "signalsense-tempo",
        "-- Grafana --",
    }

    seen_uids: set[str] = set()
    for fname, expected_uid in expected_files.items():
        path = dashboards_dir / fname
        assert path.is_file(), f"Missing dashboard JSON: {path}"
        raw = path.read_text(encoding="utf-8")
        # Ensure no nonexistent _total suffix on Collector 0.159.0 counters
        assert not re.search(r"otelcol_(?:receiver|exporter)_[a-z_]+_total", raw), (
            f"{fname} uses invalid _total suffix on Collector counter"
        )
        data = json.loads(raw)
        assert data["uid"] == expected_uid
        assert data["uid"] not in seen_uids
        seen_uids.add(data["uid"])
        assert data["schemaVersion"] == 39
        assert data["title"]
        assert data["description"]
        panels = data.get("panels") or []
        assert len(panels) >= 4, f"{fname} should have meaningful panels"

        def _check_panels(panel_list: list[dict], name: str = fname) -> None:
            for p in panel_list:
                if p.get("type") == "row":
                    if p.get("panels"):
                        _check_panels(p["panels"], name)
                    continue
                ds = p.get("datasource")
                if isinstance(ds, dict) and ds.get("uid"):
                    assert ds["uid"] in valid_ds_uids, (
                        f"{name} panel {p.get('title')} invalid ds {ds}"
                    )
                for t in p.get("targets") or []:
                    tds = t.get("datasource")
                    if isinstance(tds, dict) and tds.get("uid"):
                        assert tds["uid"] in valid_ds_uids

        _check_panels(panels)
