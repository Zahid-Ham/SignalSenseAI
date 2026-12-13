"""Service orchestrating the Incident-Aware Telemetry Budget Governor (Command 14)."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.intelligence.adaptive_sampling.sampling_engine import AdaptiveSamplingEngine
from app.intelligence.adaptive_sampling.sampling_profiles import (
    GovernorMode,
    ProfileKind,
    SamplingProfileSpec,
    build_default_profile_registry,
)
from app.intelligence.anomaly_detection.models import GovernorHealthContract
from app.intelligence.budget_governor.budget_manager import evaluate_budget
from app.intelligence.budget_governor.config import (
    BudgetConfig,
    ControlMode,
    DisableBehavior,
    GovernorConfig,
)
from app.intelligence.budget_governor.governor import (
    BudgetGovernorEngine,
    GovernorDecision,
    StandingAuthorisationSpec,
)
from app.intelligence.budget_governor.health_state_manager import assess_governor_health
from app.intelligence.budget_governor.incident_mode_controller import (
    HysteresisState,
    update_hysteresis_state,
)
from app.intelligence.budget_governor.metrics import GovernorMetricsCollector
from app.models.cost import CostSnapshotRecord, SavingsEstimateRecord
from app.policies.config_registry import ConfigRegistry, detect_configuration_drift
from app.repositories.governor_repository import GovernorRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.policy_repository import PolicyRepository
from app.services.audit_service import AuditService
from app.services.policy_service import PolicyService


class GovernorTransitionExecutorProtocol(Protocol):
    """Protocol for executing preapproved Collector profile transitions."""

    def execute_apply(self, *, deployment_id: str, actor: str) -> tuple[bool, str]: ...

    def execute_rollback(
        self, *, deployment_id: str | None, reason: str, actor: str
    ) -> tuple[bool, str]: ...


class RestrictedScriptTransitionExecutor:
    """Host-side local executor invoking fixed allowlisted scripts without shell=True."""

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._py_exe = str(repo_root / "backend" / ".venv" / "Scripts" / "python.exe")
        if not Path(self._py_exe).exists():
            self._py_exe = sys.executable

    def execute_apply(self, *, deployment_id: str, actor: str) -> tuple[bool, str]:
        proc = subprocess.run(
            [
                self._py_exe,
                "scripts/apply_policy.py",
                "--deployment-id",
                deployment_id,
                "--actor",
                actor,
            ],
            cwd=str(self._repo_root),
            capture_output=True,
            text=True,
            timeout=90,
            shell=False,
            check=False,
        )
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        return proc.returncode == 0, out[-500:]

    def execute_rollback(
        self, *, deployment_id: str | None, reason: str, actor: str
    ) -> tuple[bool, str]:
        args = [self._py_exe, "scripts/rollback_policy.py"]
        if deployment_id:
            args.extend(["--deployment-id", deployment_id])
        else:
            args.append("--to-baseline")
        args.extend(["--reason", reason, "--actor", actor])
        proc = subprocess.run(
            args,
            cwd=str(self._repo_root),
            capture_output=True,
            text=True,
            timeout=90,
            shell=False,
            check=False,
        )
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        return proc.returncode == 0, out[-500:]


class GovernorService:
    """Coordinates Budget Governor evaluation, standing authorisations, and safe execution."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        policy_service: PolicyService,
        audit_service: AuditService,
        registry: ConfigRegistry | None = None,
        transition_executor: GovernorTransitionExecutorProtocol | None = None,
        clock: Any | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._policies = policy_service
        self._audit = audit_service
        self._registry = registry or ConfigRegistry(
            collector_dir=settings.resolved_otel_collector_generated_dir.parent
        )
        self._transition_executor = transition_executor
        self._clock = clock or (lambda: datetime.now(UTC))
        self._engine = BudgetGovernorEngine()
        self._sampling_engine = AdaptiveSamplingEngine()
        self._metrics = GovernorMetricsCollector()
        self._eval_lock = threading.Lock()

    def _now(self) -> datetime:
        return self._clock()

    def _load_profiles(self, session: Session) -> dict[ProfileKind, SamplingProfileSpec]:
        baseline_hash = self._registry.get_baseline_hash()
        pol_repo = PolicyRepository(session)
        # Find latest approved/applied repetitive_log_filter policy
        approved, _ = pol_repo.list_policies(category="repetitive_log_filter", limit=20)
        healthy_pid = None
        healthy_ver = None
        healthy_hash = None
        for p in approved:
            if p.latest_status in {"approved", "applied"}:
                ver = pol_repo.get_version(p.id, p.current_version)
                if ver and ver.config_hash:
                    healthy_pid = p.id
                    healthy_ver = ver.version
                    healthy_hash = ver.config_hash
                    break
        return build_default_profile_registry(
            baseline_hash=baseline_hash,
            healthy_policy_id=healthy_pid,
            healthy_policy_version=healthy_ver,
            healthy_config_hash=healthy_hash,
        )

    def _read_health_contract(
        self, session: Session
    ) -> tuple[GovernorHealthContract | None, str | None, datetime | None]:
        inc_repo = IncidentRepository(session)
        latest_eval = inc_repo.get_latest_evaluation()
        snaps = inc_repo.get_latest_health_per_service()
        open_incs = inc_repo.list_open_incidents()
        if not snaps and latest_eval is None:
            return None, None, None
        states: dict[str, Any] = {s.service_id: s.health_state for s in snaps}
        affected = [s.service_id for s in snaps if s.health_state in {"incident", "degraded"}]
        if any(v == "incident" for v in states.values()) or open_incs:
            g_state = "incident"
        elif any(v == "degraded" for v in states.values()):
            g_state = "degraded"
        elif any(v == "recovering" for v in states.values()):
            g_state = "recovering"
        elif not states or any(v in {"unknown", "initialising"} for v in states.values()):
            g_state = "unknown"
        else:
            g_state = "healthy"
        eval_at = (
            (latest_eval.completed_at or latest_eval.started_at)
            if latest_eval
            else (snaps[0].observed_at if snaps else None)
        )
        contract = GovernorHealthContract(
            global_health_state=g_state,  # type: ignore[arg-type]
            service_health_states=states,
            active_incident_count=len(open_incs),
            critical_incident_count=sum(1 for i in open_incs if i.severity == "critical"),
            affected_services=affected,
            recovery_in_progress=(g_state == "recovering"),
            last_state_transition=eval_at,
        )
        return contract, latest_eval.id if latest_eval else None, eval_at

    def _read_latest_cost(
        self, session: Session
    ) -> tuple[Decimal | None, Decimal | None, datetime | None]:
        snap = session.execute(
            select(CostSnapshotRecord).order_by(desc(CostSnapshotRecord.created_at)).limit(1)
        ).scalar_one_or_none()
        if snap is None:
            return None, None, None
        sav = session.execute(
            select(SavingsEstimateRecord)
            .where(SavingsEstimateRecord.cost_snapshot_id == snap.id)
            .order_by(desc(SavingsEstimateRecord.created_at))
            .limit(1)
        ).scalar_one_or_none()
        proj_cost = Decimal(str(snap.monthly_total_cost)) if snap.monthly_total_cost else None
        est_sav = Decimal(str(sav.base_monthly_savings)) if sav is not None else None
        return proj_cost, est_sav, snap.created_at

    def get_settings(self) -> dict[str, Any]:
        with self._session_factory() as session:
            state = GovernorRepository(session).get_or_create_state()
            session.commit()
            return GovernorConfig.model_validate(state.settings_json).model_dump(mode="json")

    def update_settings(
        self, updates: dict[str, Any], actor: str = "local-operator"
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            state = repo.get_or_create_state()
            cfg = GovernorConfig.model_validate(state.settings_json)
            clean = {k: v for k, v in updates.items() if v is not None}
            new_cfg = cfg.model_copy(update=clean)
            state.settings_json = new_cfg.model_dump(mode="json")
            state.updated_at = self._now()
            self._audit.record(
                session,
                event_type="governor_settings_updated",
                actor=actor,
                entity_type="governor",
                entity_id="singleton",
                outcome="success",
                summary=f"Updated governor settings (control_mode={new_cfg.control_mode}).",
                details=clean,
            )
            session.commit()
            return new_cfg.model_dump(mode="json")

    def get_budget(self) -> dict[str, Any]:
        with self._session_factory() as session:
            rec = GovernorRepository(session).get_or_create_budget()
            session.commit()
            return BudgetConfig.model_validate(rec.budget_json).model_dump(mode="json")

    def update_budget(self, payload: BudgetConfig, actor: str = "local-operator") -> dict[str, Any]:
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            rec = repo.get_or_create_budget()
            rec.budget_json = payload.model_dump(mode="json")
            rec.updated_at = self._now()
            self._audit.record(
                session,
                event_type="governor_budget_updated",
                actor=actor,
                entity_type="governor_budget",
                entity_id="default",
                outcome="success",
                summary=(
                    f"Updated monthly telemetry budget to "
                    f"{payload.monthly_budget_usd} {payload.currency}."
                ),
                details=rec.budget_json,
            )
            session.commit()
            return rec.budget_json

    def list_profiles(self) -> dict[str, Any]:
        with self._session_factory() as session:
            profiles = self._load_profiles(session)
            auths = {
                a.profile_id: {
                    "authorisation_id": a.id,
                    "config_hash": a.config_hash,
                    "authorised_by": a.authorised_by,
                    "expires_at": a.expires_at,
                }
                for a in GovernorRepository(session).list_active_authorisations()
            }
            return {
                "profiles": [
                    {**p.model_dump(mode="json"), "standing_authorisation": auths.get(p.profile_id)}
                    for p in profiles.values()
                ]
            }

    def authorise_profile(
        self,
        *,
        profile_id: ProfileKind,
        policy_id: str | None = None,
        policy_version: int | None = None,
        authorised_by: str,
        reason: str,
        ttl_hours: int = 24,
    ) -> dict[str, Any]:
        now = self._now()
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            profiles = self._load_profiles(session)
            prof = profiles[profile_id]
            target_hash = prof.config_hash
            target_pid = prof.policy_id
            target_pver = prof.policy_version

            if profile_id == "healthy":
                pol_repo = PolicyRepository(session)
                if policy_id:
                    pol = pol_repo.get_policy(policy_id)
                    ver = pol_repo.get_version(policy_id, policy_version)
                    if pol is None or ver is None:
                        raise KeyError(f"Policy {policy_id!r} not found.")
                    if ver.status not in {"approved", "applied"} or not ver.config_hash:
                        raise ValueError("Healthy profile policy must be approved with valid hash.")
                    if pol.category != "repetitive_log_filter":
                        raise ValueError(
                            f"Policy category {pol.category!r} is not supported for "
                            "automatic governor optimisation."
                        )
                    target_pid = pol.id
                    target_pver = ver.version
                    target_hash = ver.config_hash
                if not target_hash:
                    raise ValueError("No approved healthy policy configuration hash available.")

            assert target_hash is not None
            rec = repo.save_authorisation(
                profile_id=profile_id,
                policy_id=target_pid,
                policy_version=target_pver,
                config_hash=target_hash,
                allowed_directions=(
                    ["baseline->healthy", "recovery->healthy"]
                    if profile_id == "healthy"
                    else ["healthy->incident", "healthy->baseline", "unknown->baseline"]
                ),
                authorised_by=authorised_by,
                reason=reason,
                expires_at=now + timedelta(hours=ttl_hours),
            )
            self._audit.record(
                session,
                event_type="governor_profile_authorised",
                actor=authorised_by,
                entity_type="governor_authorisation",
                entity_id=rec.id,
                policy_id=target_pid,
                policy_version=target_pver,
                outcome="success",
                summary=(
                    f"Standing authorisation bound for profile {profile_id!r} ({target_hash[:12]})."
                ),
                details={"reason": reason, "expires_at": rec.expires_at.isoformat()},
            )
            session.commit()
            return {
                "authorisation_id": rec.id,
                "profile_id": rec.profile_id,
                "policy_id": rec.policy_id,
                "policy_version": rec.policy_version,
                "config_hash": rec.config_hash,
                "authorised_by": rec.authorised_by,
                "expires_at": rec.expires_at,
            }

    def enable(self, *, mode: ControlMode, actor: str, reason: str) -> dict[str, Any]:
        if mode == "disabled":
            raise ValueError("Use /disable to disable the Budget Governor.")
        return self.update_settings({"control_mode": mode}, actor=actor)

    def disable(
        self,
        *,
        disable_behavior: DisableBehavior | None = None,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {"control_mode": "disabled"}
        if disable_behavior:
            updates["disable_behavior"] = disable_behavior
        res = self.update_settings(updates, actor=actor)
        return res

    def set_override(
        self,
        *,
        target_profile: ProfileKind,
        actor: str,
        reason: str,
        duration_minutes: int = 30,
    ) -> dict[str, Any]:
        now = self._now()
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            ov = repo.set_override(
                target_profile=target_profile,
                actor=actor,
                reason=reason,
                expires_at=now + timedelta(minutes=duration_minutes),
            )
            state = repo.get_or_create_state()
            cfg = GovernorConfig.model_validate(state.settings_json).model_copy(
                update={"control_mode": "manual_override"}
            )
            state.settings_json = cfg.model_dump(mode="json")
            self._audit.record(
                session,
                event_type="governor_manual_override_set",
                actor=actor,
                entity_type="governor_override",
                entity_id=ov.id,
                outcome="success",
                summary=f"Manual override set to {target_profile!r} for {duration_minutes}m.",
                details={"reason": reason},
            )
            session.commit()
            return {
                "override_id": ov.id,
                "target_profile": ov.target_profile,
                "expires_at": ov.expires_at,
            }

    def release_override(self, *, actor: str = "local-operator") -> dict[str, Any]:
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            released = repo.release_override()
            state = repo.get_or_create_state()
            cfg = GovernorConfig.model_validate(state.settings_json)
            if cfg.control_mode == "manual_override":
                cfg = cfg.model_copy(update={"control_mode": "advisory"})
                state.settings_json = cfg.model_dump(mode="json")
            self._audit.record(
                session,
                event_type="governor_manual_override_released",
                actor=actor,
                entity_type="governor",
                entity_id="singleton",
                outcome="success",
                summary=f"Released {released} active manual override(s).",
            )
            session.commit()
            return {"released_count": released, "control_mode": cfg.control_mode}

    def evaluate(self, *, execute_if_authorised: bool = True) -> dict[str, Any]:
        if not self._eval_lock.acquire(blocking=False):
            raise RuntimeError("Governor evaluation is already in progress.")
        try:
            t0 = time.monotonic()
            now = self._now()
            pending_dep_id: str | None = None
            pending_trans_id: str | None = None
            target_profile: ProfileKind = "baseline"
            from_profile: ProfileKind = "baseline"
            healthy_pid: str | None = None
            healthy_pver: int | None = None

            with self._session_factory() as session:
                repo = GovernorRepository(session)
                pol_repo = PolicyRepository(session)
                state = repo.get_or_create_state()
                cfg = GovernorConfig.model_validate(state.settings_json)
                budget_cfg = BudgetConfig.model_validate(repo.get_or_create_budget().budget_json)
                hysteresis = HysteresisState.model_validate(state.hysteresis_json or {})
                profiles = self._load_profiles(session)

                contract, eval_id, eval_at = self._read_health_contract(session)
                health = assess_governor_health(
                    contract=contract,
                    health_evaluation_id=eval_id,
                    evaluated_at=eval_at,
                    now=now,
                    max_health_age_seconds=cfg.max_health_age_seconds,
                )
                if (
                    health.aggregated_state == "incident"
                    and state.last_incident_detected_at is None
                ):
                    state.last_incident_detected_at = now
                elif health.aggregated_state == "healthy":
                    state.last_incident_detected_at = None

                hysteresis = update_hysteresis_state(
                    state=hysteresis,
                    health_state=health.aggregated_state,
                    health_evaluation_id=health.health_evaluation_id,
                    now=now,
                )
                proj_cost, est_sav, cost_at = self._read_latest_cost(session)
                budget_eval = evaluate_budget(
                    budget=budget_cfg,
                    projected_monthly_cost=proj_cost,
                    estimated_monthly_savings=est_sav,
                    cost_created_at=cost_at,
                    health_state=health.aggregated_state,
                    now=now,
                    max_cost_age_seconds=cfg.max_cost_age_seconds,
                )

                latest_applied = pol_repo.get_latest_applied_deployment()
                expected_hash = (
                    latest_applied.candidate_config_hash
                    if latest_applied
                    else profiles["baseline"].config_hash
                )
                runtime_verified = bool(latest_applied.runtime_verified) if latest_applied else True
                drift_status, active_hash, _ = detect_configuration_drift(
                    registry=self._registry,
                    expected_active_hash=expected_hash,
                    runtime_verified=runtime_verified,
                )
                verified_active: ProfileKind = (
                    "healthy"
                    if latest_applied
                    and drift_status == "in_sync"
                    and latest_applied.candidate_config_hash == profiles["healthy"].config_hash
                    else "baseline"
                )
                from_profile = verified_active
                state.verified_active_profile = verified_active

                auths: dict[ProfileKind, StandingAuthorisationSpec] = {}
                for row in repo.list_active_authorisations():
                    auths[row.profile_id] = StandingAuthorisationSpec(  # type: ignore[index]
                        authorisation_id=row.id,
                        profile_id=row.profile_id,  # type: ignore[arg-type]
                        policy_id=row.policy_id,
                        policy_version=row.policy_version,
                        config_hash=row.config_hash,
                        allowed_directions=row.allowed_directions_json,
                        authorised_by=row.authorised_by,
                        expires_at=row.expires_at,
                    )

                ov = repo.get_active_override(now)
                decision: GovernorDecision = self._engine.evaluate(
                    now=now,
                    config=cfg,
                    previous_mode=state.operating_mode,  # type: ignore[arg-type]
                    verified_active_profile=verified_active,
                    active_config_hash=active_hash,
                    drift_status=drift_status,
                    deployment_lock_active=self._registry.is_locked(),
                    health=health,
                    budget=budget_eval,
                    hysteresis=hysteresis,
                    profiles=profiles,
                    authorisations=auths,
                    manual_override_profile=ov.target_profile if ov else None,  # type: ignore[arg-type]
                    manual_override_reason=ov.reason if ov else None,
                )

                # Record budget exception if incident overrun occurred
                if budget_eval.budget_exception_active:
                    repo.record_budget_exception(
                        decision_id=decision.decision_id,
                        health_state=health.aggregated_state,
                        monthly_budget_usd=budget_eval.monthly_budget_usd,
                        projected_monthly_cost_usd=budget_eval.projected_monthly_cost_usd or "0",
                        overrun_usd=budget_eval.projected_overrun_usd or "0",
                        reason="Diagnostic visibility preserved despite monthly budget overrun.",
                    )

                repo.save_decision(decision)
                state.hysteresis_json = hysteresis.model_dump(mode="json")
                state.desired_profile = decision.requested_profile
                state.last_evaluated_at = now
                if not decision.deployment_required:
                    state.operating_mode = decision.desired_mode

                # Prevent duplicate pending transitions
                existing_pending = repo.get_pending_transition()
                should_stage = (
                    decision.deployment_authorised
                    and execute_if_authorised
                    and existing_pending is None
                )
                target_profile = decision.requested_profile
                prof = profiles[target_profile]
                healthy_pid = prof.policy_id
                healthy_pver = prof.policy_version
                latest_applied_id = latest_applied.id if latest_applied else None
                latest_applied_pid = latest_applied.policy_id if latest_applied else None
                latest_applied_pver = latest_applied.policy_version if latest_applied else None
                target_hash = prof.config_hash
                session.commit()

            if should_stage:
                if target_profile == "healthy" and healthy_pid:
                    dep = self._policies.apply_policy(
                        policy_id=healthy_pid,
                        version=healthy_pver,
                        requested_by="budget-governor",
                    )
                    pending_dep_id = dep["id"]
                elif latest_applied_id is not None and latest_applied_pid is not None:
                    rb = self._policies.rollback_policy(
                        policy_id=latest_applied_pid,
                        deployment_id=latest_applied_id,
                        reason=decision.decision_reason,
                        actor="budget-governor",
                    )
                    pending_dep_id = rb["deployment_id"]

                with self._session_factory() as session2:
                    repo2 = GovernorRepository(session2)
                    tr = repo2.create_transition(
                        decision_id=decision.decision_id,
                        from_profile=from_profile,
                        to_profile=target_profile,
                        from_mode=decision.previous_mode,
                        to_mode=decision.desired_mode,
                        policy_id=healthy_pid or latest_applied_pid,
                        policy_version=healthy_pver or latest_applied_pver,
                        deployment_id=pending_dep_id,
                        target_config_hash=target_hash,
                        status="pending_execution",
                        trigger_reason=decision.decision_reason,
                    )
                    pending_trans_id = tr.id
                    self._metrics.transition_requests_total += 1
                    self._audit.record(
                        session2,
                        event_type="governor_transition_requested",
                        actor="budget-governor",
                        entity_type="governor_transition",
                        entity_id=tr.id,
                        policy_id=tr.policy_id,
                        policy_version=tr.policy_version,
                        deployment_id=pending_dep_id,
                        outcome="pending_execution",
                        summary=f"Transition requested: {from_profile} -> {target_profile}.",
                        details={"decision_id": decision.decision_id},
                    )
                    session2.commit()

            # Execute outside DB session if an explicit execution adapter is present
            if pending_trans_id and self._transition_executor is not None:
                self._execute_transition(
                    transition_id=pending_trans_id,
                    target_profile=target_profile,
                    deployment_id=pending_dep_id,
                    desired_mode=decision.desired_mode,
                    reason=decision.decision_reason,
                )

            dur_ms = (time.monotonic() - t0) * 1000.0
            self._metrics.record_evaluation(
                mode=decision.desired_mode,
                duration_ms=dur_ms,
                blocked_count=len(decision.blocking_conditions),
                budget_exception=budget_eval.budget_exception_active,
            )
            return {
                "decision": decision.model_dump(mode="json"),
                "transition_id": pending_trans_id,
                "deployment_id": pending_dep_id,
                "evaluation_duration_ms": round(dur_ms, 2),
            }
        finally:
            self._eval_lock.release()

    def _execute_transition(
        self,
        *,
        transition_id: str,
        target_profile: ProfileKind,
        deployment_id: str | None,
        desired_mode: GovernorMode,
        reason: str,
    ) -> None:
        assert self._transition_executor is not None
        t0 = time.monotonic()
        if target_profile == "healthy" and deployment_id:
            ok, msg = self._transition_executor.execute_apply(
                deployment_id=deployment_id, actor="budget-governor"
            )
        else:
            ok, msg = self._transition_executor.execute_rollback(
                deployment_id=deployment_id, reason=reason, actor="budget-governor"
            )
        dur_s = round(time.monotonic() - t0, 3)
        now = self._now()
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            tr = repo.get_transition(transition_id)
            state = repo.get_or_create_state()
            hysteresis = HysteresisState.model_validate(state.hysteresis_json or {})
            if tr is not None:
                tr.status = "completed" if ok else "failed"
                tr.duration_seconds = dur_s
                tr.completed_at = now
                if not ok:
                    tr.error_message = msg
            if ok:
                state.verified_active_profile = target_profile
                state.operating_mode = desired_mode
                state.last_transition_at = now
                self._metrics.transitions_succeeded_total += 1
                self._metrics.last_deployment_duration_seconds = dur_s
                if target_profile == "healthy":
                    hysteresis.last_optimisation_transition_at = now
                else:
                    hysteresis.last_restoration_transition_at = now
                    if state.last_incident_detected_at:
                        inc_dt = state.last_incident_detected_at
                        inc_utc = inc_dt.replace(tzinfo=UTC) if inc_dt.tzinfo is None else inc_dt
                        self._metrics.last_incident_to_restoration_seconds = round(
                            (now - inc_utc).total_seconds(), 3
                        )
                hysteresis.recent_auto_transition_timestamps.append(now)
            else:
                state.operating_mode = "faulted"
                hysteresis.last_failure_at = now
                self._metrics.transitions_failed_total += 1
            state.hysteresis_json = hysteresis.model_dump(mode="json")
            self._audit.record(
                session,
                event_type="governor_transition_completed" if ok else "governor_transition_failed",
                actor="budget-governor",
                entity_type="governor_transition",
                entity_id=transition_id,
                deployment_id=deployment_id,
                outcome="success" if ok else "failed",
                summary=(
                    f"Governor transition to {target_profile} "
                    f"{'succeeded' if ok else 'failed'} in {dur_s}s."
                ),
                details={"output": msg},
            )
            session.commit()

    def get_status(self) -> dict[str, Any]:
        with self._session_factory() as session:
            repo = GovernorRepository(session)
            state = repo.get_or_create_state()
            cfg = GovernorConfig.model_validate(state.settings_json)
            budget_cfg = BudgetConfig.model_validate(repo.get_or_create_budget().budget_json)
            hysteresis = HysteresisState.model_validate(state.hysteresis_json or {})
            profiles = self._load_profiles(session)
            latest_dec = repo.list_decisions(limit=1)
            pending_tr = repo.get_pending_transition()
            latest_tr = repo.list_transitions(limit=1)
            ov = repo.get_active_override(self._now())
            session.commit()
            return {
                "enabled": cfg.control_mode != "disabled",
                "control_mode": cfg.control_mode,
                "operating_mode": state.operating_mode,
                "verified_active_profile": state.verified_active_profile,
                "desired_profile": state.desired_profile,
                "last_evaluated_at": state.last_evaluated_at,
                "last_transition_at": state.last_transition_at,
                "pending_transition": (
                    {
                        "id": pending_tr.id,
                        "to_profile": pending_tr.to_profile,
                        "status": pending_tr.status,
                        "deployment_id": pending_tr.deployment_id,
                    }
                    if pending_tr
                    else None
                ),
                "last_transition": (
                    {
                        "id": latest_tr[0].id,
                        "to_profile": latest_tr[0].to_profile,
                        "status": latest_tr[0].status,
                        "duration_seconds": latest_tr[0].duration_seconds,
                        "completed_at": latest_tr[0].completed_at,
                    }
                    if latest_tr
                    else None
                ),
                "latest_decision": latest_dec[0].decision_json if latest_dec else None,
                "hysteresis": hysteresis.model_dump(mode="json"),
                "manual_override_active": ov is not None,
                "budget_currency": budget_cfg.currency,
                "monthly_budget_usd": str(budget_cfg.monthly_budget_usd),
                "trace_sampling_status": self._sampling_engine.assess(
                    health_state="healthy", profile=profiles["healthy"]
                ).model_dump(mode="json"),
                "metrics": self._metrics.snapshot(),
            }

    def list_decisions(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = GovernorRepository(session).list_decisions(limit=limit, offset=offset)
            return {"items": [r.decision_json for r in rows], "limit": limit, "offset": offset}

    def list_transitions(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = GovernorRepository(session).list_transitions(limit=limit, offset=offset)
            return {
                "items": [self._tr_dict(r) for r in rows],
                "limit": limit,
                "offset": offset,
            }

    def get_transition(self, transition_id: str) -> dict[str, Any]:
        with self._session_factory() as session:
            row = GovernorRepository(session).get_transition(transition_id)
            if row is None:
                raise KeyError(f"Transition {transition_id!r} not found.")
            return self._tr_dict(row)

    def _tr_dict(self, r: Any) -> dict[str, Any]:
        return {
            "id": r.id,
            "decision_id": r.decision_id,
            "from_profile": r.from_profile,
            "to_profile": r.to_profile,
            "from_mode": r.from_mode,
            "to_mode": r.to_mode,
            "policy_id": r.policy_id,
            "policy_version": r.policy_version,
            "deployment_id": r.deployment_id,
            "target_config_hash": r.target_config_hash,
            "status": r.status,
            "trigger_reason": r.trigger_reason,
            "duration_seconds": r.duration_seconds,
            "error_message": r.error_message,
            "requested_at": r.requested_at,
            "completed_at": r.completed_at,
        }

    def get_overview_summary(self) -> dict[str, Any]:
        st = self.get_status()
        dec = st.get("latest_decision") or {}
        fin = dec.get("financial_context") or {}
        hlth = (dec.get("supporting_evidence") or {}).get("health") or {}
        return {
            "enabled": st["enabled"],
            "control_mode": st["control_mode"],
            "operating_mode": st["operating_mode"],
            "observed_health": hlth.get("aggregated_state", "unknown"),
            "desired_profile": st["desired_profile"],
            "verified_active_profile": st["verified_active_profile"],
            "budget_utilisation_pct": fin.get("budget_utilisation_pct"),
            "projected_monthly_cost_usd": fin.get("projected_monthly_cost_usd"),
            "estimated_monthly_savings_usd": fin.get("estimated_monthly_savings_usd"),
            "active_incidents": hlth.get("active_incident_count", 0),
            "last_evaluation_at": st["last_evaluated_at"],
            "last_successful_transition": st["last_transition"],
            "pending_deployment": st["pending_transition"] is not None,
            "warnings": fin.get("warnings", []),
        }
