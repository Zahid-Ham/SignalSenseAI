"""Service layer for Before-and-After Evaluation experiments, exports, and overview (Command 15)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.intelligence.evaluation.comparison_engine import compare_snapshots
from app.intelligence.evaluation.models import (
    EvaluationComparisonResult,
    GovernorEffectivenessResult,
    RetentionCategoryResult,
    TelemetryCaptureSnapshot,
)
from app.intelligence.evaluation.report_generator import export_evaluation_artifacts
from app.intelligence.evaluation.workload_comparability import validate_workload_comparability
from app.models.evaluation import EvaluationRecord
from app.repositories.evaluation_repository import EvaluationRepository
from app.services.audit_service import AuditService


class EvaluationService:
    """Manages evaluation definitions, result computation, exports, and overview summaries."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        audit_service: AuditService,
        evaluations_dir: Path | None = None,
        exports_dir: Path | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._audit = audit_service
        repo_root = Path(__file__).resolve().parents[3]
        self._evaluations_dir = evaluations_dir or (repo_root / "data" / "evaluations")
        self._exports_dir = exports_dir or (repo_root / "data" / "exports")

    def create_evaluation(
        self,
        *,
        name: str,
        description: str,
        experiment_type: str,
        scenario_name: str,
        seed: int,
        policy_id: str | None = None,
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        eval_id = str(uuid.uuid4())
        rec = EvaluationRecord(
            id=eval_id,
            name=name.strip(),
            description=description.strip(),
            experiment_type=experiment_type,
            scenario_name=scenario_name,
            seed=seed,
            status="pending",
            policy_id=policy_id,
        )
        with self._session_factory() as session:
            EvaluationRepository(session).create(rec)
            self._audit.record(
                session,
                event_type="evaluation_created",
                actor=actor,
                entity_type="evaluation",
                entity_id=eval_id,
                policy_id=policy_id,
                outcome="pending",
                summary=(
                    f"Created evaluation '{name}' ({experiment_type}, "
                    f"scenario={scenario_name}, seed={seed})."
                ),
            )
            session.commit()
        return self.get_evaluation(eval_id)

    def record_experiment_result(
        self,
        *,
        evaluation_id: str | None = None,
        name: str,
        description: str,
        experiment_type: str,
        scenario_name: str,
        seed: int,
        baseline: TelemetryCaptureSnapshot,
        optimised: TelemetryCaptureSnapshot | None = None,
        retention_results: list[RetentionCategoryResult] | None = None,
        governor_result: GovernorEffectivenessResult | None = None,
        pricing_snapshot_id: str | None = None,
        log_ingestion_per_gb_usd: Decimal = Decimal("0.50"),
        actor: str = "local-operator",
    ) -> dict[str, Any]:
        """Compute comparability, comparisons, exports, and persist complete evaluation."""
        now = datetime.now(UTC)
        eval_id = evaluation_id or str(uuid.uuid4())
        ret_list = retention_results or []

        comp_res: EvaluationComparisonResult | None = None
        status = "completed_with_limitations"
        limitations: list[str] = [
            "Healthy trace tail sampling remains deferred in otelcol-contrib:0.159.0; "
            "no trace-volume reduction claimed."
        ]

        if optimised is not None:
            comparability = validate_workload_comparability(baseline.workload, optimised.workload)
            comp_res = compare_snapshots(
                baseline=baseline,
                optimised=optimised,
                comparability=comparability,
                retention_results=ret_list,
                pricing_snapshot_id=pricing_snapshot_id,
                log_ingestion_per_gb_usd=log_ingestion_per_gb_usd,
            )
            limitations.extend(comp_res.limitations)
            if not comparability.comparable:
                status = "inconclusive"
        elif ret_list:
            # Retention-only or baseline experiment
            status = "completed_with_limitations"
        else:
            status = "completed_with_limitations"

        eval_payload: dict[str, Any] = {
            "id": eval_id,
            "name": name,
            "description": description,
            "experiment_type": experiment_type,
            "scenario_name": scenario_name,
            "seed": seed,
            "status": status,
            "baseline_snapshot": baseline.model_dump(mode="json"),
            "optimised_snapshot": optimised.model_dump(mode="json") if optimised else {},
            "comparability": comp_res.comparability.model_dump(mode="json") if comp_res else {},
            "comparison": comp_res.model_dump(mode="json")
            if comp_res
            else {"retention_results": [r.model_dump(mode="json") for r in ret_list]},
            "retention": [r.model_dump(mode="json") for r in ret_list],
            "financial": comp_res.financial_comparison.model_dump(mode="json") if comp_res else {},
            "governor": governor_result.model_dump(mode="json") if governor_result else {},
            "overhead": comp_res.overhead if comp_res else {},
            "limitations": limitations,
        }
        paths = export_evaluation_artifacts(
            evaluation_id=eval_id,
            evaluation_data=eval_payload,
            evaluations_dir=self._evaluations_dir,
            exports_dir=self._exports_dir,
        )

        with self._session_factory() as session:
            repo = EvaluationRepository(session)
            rec = repo.get(eval_id)
            if rec is None:
                rec = EvaluationRecord(
                    id=eval_id,
                    name=name,
                    description=description,
                    experiment_type=experiment_type,
                    scenario_name=scenario_name,
                    seed=seed,
                )
                repo.create(rec)
            rec.workload_plan_hash = baseline.workload.workload_plan_fingerprint
            rec.status = status
            rec.baseline_config_hash = baseline.config_hash
            rec.optimised_config_hash = optimised.config_hash if optimised else None
            rec.policy_id = optimised.policy_id if optimised else None
            rec.deployment_id = optimised.deployment_id if optimised else None
            rec.pricing_snapshot_id = pricing_snapshot_id
            rec.baseline_snapshot_json = eval_payload["baseline_snapshot"]
            rec.optimised_snapshot_json = eval_payload["optimised_snapshot"]
            rec.comparability_json = eval_payload["comparability"]
            rec.comparison_json = eval_payload["comparison"]
            rec.retention_json = eval_payload["retention"]
            rec.financial_json = eval_payload["financial"]
            rec.governor_json = eval_payload["governor"]
            rec.overhead_json = eval_payload["overhead"]
            rec.report_paths_json = paths
            rec.limitations_json = limitations
            rec.started_at = baseline.window_start
            rec.completed_at = now

            self._audit.record(
                session,
                event_type="evaluation_completed",
                actor=actor,
                entity_type="evaluation",
                entity_id=eval_id,
                policy_id=rec.policy_id,
                deployment_id=rec.deployment_id,
                outcome=status,
                summary=f"Evaluation '{name}' finished with status={status}.",
                details={"report_paths": paths},
            )
            session.commit()
        return self.get_evaluation(eval_id)

    def cancel_evaluation(
        self, evaluation_id: str, actor: str = "local-operator"
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = EvaluationRepository(session)
            rec = repo.get(evaluation_id)
            if rec is None:
                raise KeyError(f"Evaluation {evaluation_id!r} not found.")
            if rec.status in {"completed", "completed_with_limitations", "failed", "cancelled"}:
                return self._to_detail(rec)
            rec.status = "cancelled"
            rec.completed_at = datetime.now(UTC)
            self._audit.record(
                session,
                event_type="evaluation_cancelled",
                actor=actor,
                entity_type="evaluation",
                entity_id=evaluation_id,
                outcome="cancelled",
                summary=f"Cancelled evaluation {evaluation_id}.",
            )
            session.commit()
        return self.get_evaluation(evaluation_id)

    def list_evaluations(
        self,
        *,
        experiment_type: str | None = None,
        status: str | None = None,
        scenario_name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            rows, total = EvaluationRepository(session).list_evaluations(
                experiment_type=experiment_type,
                status=status,
                scenario_name=scenario_name,
                limit=limit,
                offset=offset,
            )
            return {
                "items": [self._to_summary(r) for r in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    def get_evaluation(self, evaluation_id: str) -> dict[str, Any]:
        with self._session_factory() as session:
            rec = EvaluationRepository(session).get(evaluation_id)
            if rec is None:
                raise KeyError(f"Evaluation {evaluation_id!r} not found.")
            return self._to_detail(rec)

    def get_summary(self) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = EvaluationRepository(session)
            counts = repo.get_summary_counts()
            latest = repo.get_latest_completed()
            noise_red = None
            prot_ret = None
            est_sav = None
            rest_delay = None
            if latest is not None:
                for sig in (latest.comparison_json or {}).get("signal_comparisons") or []:
                    if sig.get("name") == "eligible_synthetic_noise_logs":
                        noise_red = sig.get("reduction_pct")
                rets = [
                    r.get("retention_pct")
                    for r in (latest.retention_json or [])
                    if r.get("category") in {"technical_error", "slow", "business_decline"}
                    and r.get("retention_pct") is not None
                ]
                if rets:
                    prot_ret = min(rets)
                est_sav = (latest.financial_json or {}).get("achieved_log_monthly_savings_usd")
                rest_delay = (latest.governor_json or {}).get("detection_to_restoration_seconds")
            return {
                **counts,
                "latest_evaluation_id": latest.id if latest else None,
                "latest_evaluation_name": latest.name if latest else None,
                "latest_evaluation_at": latest.completed_at if latest else None,
                "latest_noise_log_reduction_pct": noise_red,
                "latest_protected_trace_retention_pct": prot_ret,
                "latest_achieved_log_monthly_savings_usd": est_sav,
                "latest_incident_to_restoration_seconds": rest_delay,
                "trace_sampling_status": "deferred_unsupported",
            }

    def _to_summary(self, r: EvaluationRecord) -> dict[str, Any]:
        return {
            "id": r.id,
            "name": r.name,
            "description": r.description,
            "experiment_type": r.experiment_type,
            "scenario_name": r.scenario_name,
            "seed": r.seed,
            "status": r.status,
            "baseline_config_hash": r.baseline_config_hash,
            "optimised_config_hash": r.optimised_config_hash,
            "policy_id": r.policy_id,
            "deployment_id": r.deployment_id,
            "created_at": r.created_at,
            "completed_at": r.completed_at,
            "operator_command": (
                ".\\backend\\.venv\\Scripts\\python.exe scripts/run_evaluation.py "
                f"--evaluation-id {r.id}"
                if r.status == "pending"
                else None
            ),
        }

    def _to_detail(self, r: EvaluationRecord) -> dict[str, Any]:
        return {
            **self._to_summary(r),
            "scenario_version": r.scenario_version,
            "workload_plan_hash": r.workload_plan_hash,
            "pricing_snapshot_id": r.pricing_snapshot_id,
            "baseline_snapshot": r.baseline_snapshot_json,
            "optimised_snapshot": r.optimised_snapshot_json,
            "comparability": r.comparability_json,
            "comparison": r.comparison_json,
            "retention": r.retention_json,
            "financial": r.financial_json,
            "governor": r.governor_json,
            "overhead": r.overhead_json,
            "report_paths": r.report_paths_json,
            "errors": r.errors_json,
            "warnings": r.warnings_json,
            "limitations": r.limitations_json,
            "algorithm_version": r.algorithm_version,
            "started_at": r.started_at,
        }
