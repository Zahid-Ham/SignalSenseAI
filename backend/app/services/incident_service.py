"""Application service coordinating health collection, baselines, incidents, and recovery."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.integrations.loki_client import LokiClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.anomaly_detection.anomaly_detector import AnomalyDetector
from app.intelligence.anomaly_detection.baseline_detector import BaselineDetector
from app.intelligence.anomaly_detection.health_metrics import HealthMetricsCollector
from app.intelligence.anomaly_detection.incident_classifier import classify_service_anomalies
from app.intelligence.anomaly_detection.incident_correlator import correlate_active_incidents
from app.intelligence.anomaly_detection.incident_state_machine import IncidentStateMachine
from app.intelligence.anomaly_detection.models import (
    GovernorHealthContract,
    IncidentLifecycleState,
    IncidentSeverity,
    ServiceHealthState,
)
from app.intelligence.anomaly_detection.recovery_detector import RecoveryDetector
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds
from app.models.incident import (
    DetectionEvaluationRecord,
    IncidentRecord,
    IncidentTimelineEventRecord,
    ServiceHealthSnapshotRecord,
)
from app.repositories.incident_repository import IncidentRepository
from app.schemas.incident import (
    DetectionEvaluationListResponse,
    DetectionEvaluationResponse,
    IncidentEvaluateRequest,
    IncidentListResponse,
    IncidentResponse,
    IncidentSummaryResponse,
    IncidentTimelineEventResponse,
    ServiceHealthListResponse,
    ServiceHealthResponse,
)

_SEV_RANK = {"informational": 0, "warning": 1, "critical": 2}


def _to_incident_response(rec: IncidentRecord) -> IncidentResponse:
    return IncidentResponse(
        id=rec.id,
        fingerprint=rec.fingerprint,
        service_id=rec.service_id,
        service_name=rec.service_name,
        service_namespace=rec.service_namespace,
        category=rec.category,
        severity=rec.severity,
        lifecycle_state=rec.lifecycle_state,
        title=rec.title,
        summary=rec.summary,
        first_observed_at=rec.first_observed_at,
        confirmed_at=rec.confirmed_at,
        latest_observed_at=rec.latest_observed_at,
        recovery_started_at=rec.recovery_started_at,
        resolved_at=rec.resolved_at,
        consecutive_abnormal=rec.consecutive_abnormal,
        consecutive_healthy=rec.consecutive_healthy,
        affected_services=rec.affected_services,
        correlation_group_id=rec.correlation_group_id,
        suspected_originating_service=rec.suspected_originating_service,
        evidence_summary=rec.evidence_summary,
        config_fingerprint=rec.config_fingerprint,
        algorithm_version=rec.algorithm_version,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _to_eval_response(rec: DetectionEvaluationRecord) -> DetectionEvaluationResponse:
    return DetectionEvaluationResponse(
        id=rec.id,
        started_at=rec.started_at,
        completed_at=rec.completed_at,
        window_start=rec.window_start,
        window_end=rec.window_end,
        services_evaluated=rec.services_evaluated,
        successful_observations=rec.successful_observations,
        missing_observations=rec.missing_observations,
        baseline_ready_count=rec.baseline_ready_count,
        anomalies_detected=rec.anomalies_detected,
        incidents_created=rec.incidents_created,
        incidents_updated=rec.incidents_updated,
        incidents_resolved=rec.incidents_resolved,
        duration_ms=rec.duration_ms,
        config_fingerprint=rec.config_fingerprint,
        status=rec.status,
        warnings=rec.warnings,
        error_message=rec.error_message,
        created_at=rec.created_at,
    )


def _to_health_response(rec: ServiceHealthSnapshotRecord) -> ServiceHealthResponse:
    return ServiceHealthResponse(
        service_id=rec.service_id,
        service_name=rec.service_name,
        service_namespace=rec.service_namespace,
        health_state=rec.health_state,
        previous_state=rec.previous_state,
        state_reason=rec.state_reason,
        request_count=rec.request_count,
        request_rate=rec.request_rate,
        technical_failure_count=rec.technical_failure_count,
        technical_error_rate=rec.technical_error_rate,
        business_decline_count=rec.business_decline_count,
        business_decline_rate=rec.business_decline_rate,
        p50_latency_ms=rec.p50_latency_ms,
        p95_latency_ms=rec.p95_latency_ms,
        p99_latency_ms=rec.p99_latency_ms,
        histogram_observations=rec.histogram_observations,
        data_freshness_seconds=rec.data_freshness_seconds,
        completeness=rec.completeness,
        confidence=rec.confidence,
        active_anomaly_count=rec.active_anomaly_count,
        active_incident_ids=rec.active_incident_ids,
        warnings=rec.warnings,
        observed_at=rec.observed_at,
    )


class IncidentService:
    """Coordinates service-health evaluation, anomaly detection, and incident lifecycle."""

    def __init__(
        self,
        *,
        settings: Settings,
        thresholds: IncidentDetectionThresholds,
        health_collector: HealthMetricsCollector,
        loki: LokiClient | None = None,
        tempo: TempoClient | None = None,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._t = thresholds
        self._collector = health_collector
        self._loki = loki
        self._tempo = tempo
        self._session_factory = session_factory
        self._baseline = BaselineDetector(thresholds)
        self._anomaly = AnomalyDetector(thresholds)
        self._recovery = RecoveryDetector(thresholds)
        self._sm = IncidentStateMachine(thresholds)
        self._eval_lock = asyncio.Semaphore(thresholds.max_concurrent_evaluations)

    async def _fetch_supplementary_evidence(
        self, *, service_name: str, service_namespace: str, start: datetime, end: datetime
    ) -> dict[str, Any]:
        """Retrieve bounded error log & trace references without failing metric detection."""
        evidence: dict[str, Any] = {"error_log_samples": [], "representative_traces": []}
        if self._loki is not None:
            try:
                res = await self._loki.query_logs(
                    start=start,
                    end=end,
                    service_namespace=service_namespace,
                    service_name=service_name,
                    severity="ERROR",
                    limit=5,
                )
                evidence["error_log_samples"] = [
                    {
                        "timestamp": str(r.get("timestamp")),
                        "message": str(r.get("message", ""))[:180],
                        "trace_id": r.get("trace_id"),
                    }
                    for r in res.get("records", [])[:5]
                ]
            except Exception:
                evidence["loki_warning"] = "Supplementary error logs unavailable."

        if self._tempo is not None:
            try:
                tr_res = await self._tempo.search_traces(
                    start=start,
                    end=end,
                    service_namespace=service_namespace,
                    service_name=service_name,
                    error_only=True,
                    limit=5,
                )
                evidence["representative_traces"] = [
                    {
                        "trace_id": t.get("trace_id"),
                        "root_operation": t.get("root_operation"),
                        "duration_ms": t.get("duration_ms"),
                    }
                    for t in tr_res.get("traces", [])[:5]
                ]
            except Exception:
                evidence["tempo_warning"] = "Supplementary error traces unavailable."
        return evidence

    async def evaluate_once(
        self, req: IncidentEvaluateRequest | None = None
    ) -> DetectionEvaluationResponse:
        """Execute one bounded, single-flight incident evaluation and persist results."""
        if self._eval_lock.locked():
            raise ConflictError("An incident evaluation is already in progress.")

        req = req or IncidentEvaluateRequest()
        end_utc = (req.end or datetime.now(UTC)).astimezone(UTC)
        win_secs = req.window_seconds or self._t.observation_window_seconds
        start_utc = end_utc - timedelta(seconds=win_secs)
        ns = req.service_namespace or self._settings.default_service_namespace

        async with self._eval_lock:
            started_at = datetime.now(UTC)
            t0 = time.perf_counter()
            eval_id = str(uuid.uuid4())
            cfg_fp = self._t.config_fingerprint()

            observations, prom_ok, warnings = await asyncio.wait_for(
                self._collector.collect(
                    start=start_utc,
                    end=end_utc,
                    service_namespace=ns,
                    service_names=req.service_names,
                ),
                timeout=self._settings.incident_evaluation_timeout_seconds,
            )

            if not prom_ok:
                # Failed evaluation must NOT reset existing incidents to healthy!
                def _persist_failed() -> DetectionEvaluationResponse:
                    with self._session_factory() as session:
                        rec = DetectionEvaluationRecord(
                            id=eval_id,
                            started_at=started_at,
                            completed_at=datetime.now(UTC),
                            window_start=start_utc,
                            window_end=end_utc,
                            services_evaluated=0,
                            successful_observations=0,
                            missing_observations=0,
                            baseline_ready_count=0,
                            anomalies_detected=0,
                            incidents_created=0,
                            incidents_updated=0,
                            incidents_resolved=0,
                            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                            config_fingerprint=cfg_fp,
                            status="failed",
                            warnings=warnings,
                            error_message="Primary Prometheus health telemetry unavailable.",
                        )
                        IncidentRepository(session).create_evaluation(rec)
                        session.commit()
                        session.refresh(rec)
                        return _to_eval_response(rec)

                return await anyio.to_thread.run_sync(_persist_failed)

            # Evaluate baselines, anomalies, and state machine inside DB transaction
            def _process_and_persist() -> tuple[
                DetectionEvaluationResponse, list[tuple[str, str, str]]
            ]:
                with self._session_factory() as session:
                    try:
                        repo = IncidentRepository(session)
                        lookback_since = end_utc - timedelta(
                            minutes=self._t.baseline_lookback_minutes
                        )

                        eval_rec = DetectionEvaluationRecord(
                            id=eval_id,
                            started_at=started_at,
                            window_start=start_utc,
                            window_end=end_utc,
                            services_evaluated=len(observations),
                            config_fingerprint=cfg_fp,
                            status="completed",
                            warnings=warnings,
                        )
                        repo.create_evaluation(eval_rec)

                        open_incidents = repo.list_open_incidents()
                        open_by_svc: dict[str, list[IncidentRecord]] = {}
                        for inc in open_incidents:
                            open_by_svc.setdefault(inc.service_id, []).append(inc)

                        succ_obs = 0
                        miss_obs = 0
                        base_ready = 0
                        anomalies_cnt = 0
                        inc_created = 0
                        inc_updated = 0
                        inc_resolved = 0
                        health_snaps: list[ServiceHealthSnapshotRecord] = []
                        active_for_corr: list[dict[str, Any]] = []
                        need_evidence: list[tuple[str, str, str]] = []

                        for obs in observations:
                            if obs.completeness in {"complete", "partial"}:
                                succ_obs += 1
                            else:
                                miss_obs += 1

                            prev_snap = repo.get_latest_service_health(obs.service_id)
                            prev_state = prev_snap.health_state if prev_snap else None

                            svc_open = open_by_svc.get(obs.service_id, [])
                            has_active_inc = any(
                                i.lifecycle_state in {"active", "recovering"} for i in svc_open
                            )

                            hist = repo.get_historical_health_for_baseline(
                                service_id=obs.service_id, since=lookback_since
                            )
                            b_rps = self._baseline.compute_baseline(
                                service_id=obs.service_id,
                                metric_name="request_rate",
                                historical_values=[
                                    h.request_rate for h in hist if h.request_rate is not None
                                ],
                                mad_floor=self._t.mad_floor_rps,
                                frozen_during_incident=has_active_inc,
                            )
                            b_lat = self._baseline.compute_baseline(
                                service_id=obs.service_id,
                                metric_name="p95_latency_ms",
                                historical_values=[
                                    h.p95_latency_ms for h in hist if h.p95_latency_ms is not None
                                ],
                                mad_floor=self._t.mad_floor_latency_ms,
                                frozen_during_incident=has_active_inc,
                            )
                            if b_rps.state == "ready" or b_lat.state == "ready":
                                base_ready += 1

                            anomalies = self._anomaly.evaluate(
                                obs=obs, baselines={"request_rate": b_rps, "p95_latency_ms": b_lat}
                            )
                            anomalies_cnt += len(anomalies)
                            candidate = classify_service_anomalies(obs=obs, anomalies=anomalies)

                            active_ids: list[str] = []
                            if candidate is not None:
                                fp = candidate["fingerprint"]
                                existing = repo.get_open_incident_by_fingerprint(fp)
                                if existing is None:
                                    init_state, reason = self._sm.evaluate_abnormal_observation(
                                        current_state="pending",
                                        consecutive_abnormal=0,
                                        incoming_severity=candidate["severity"],
                                        sample_count=obs.request_count or 0.0,
                                    )
                                    inc_id = str(uuid.uuid4())
                                    new_inc = IncidentRecord(
                                        id=inc_id,
                                        fingerprint=fp,
                                        service_id=obs.service_id,
                                        service_name=obs.service_name,
                                        service_namespace=obs.service_namespace,
                                        category=candidate["category"],
                                        severity=candidate["severity"],
                                        lifecycle_state=init_state,
                                        title=candidate["title"],
                                        summary=candidate["summary"],
                                        first_observed_at=end_utc,
                                        confirmed_at=end_utc if init_state == "active" else None,
                                        latest_observed_at=end_utc,
                                        consecutive_abnormal=1,
                                        consecutive_healthy=0,
                                        affected_services=[obs.service_id],
                                        evidence_summary={
                                            "anomalies": [
                                                a.model_dump(mode="json")
                                                for a in candidate["anomalies"]
                                            ],
                                        },
                                        config_fingerprint=cfg_fp,
                                        algorithm_version=self._t.algorithm_version,
                                    )
                                    repo.create_incident(new_inc)
                                    repo.add_timeline_event(
                                        IncidentTimelineEventRecord(
                                            id=str(uuid.uuid4()),
                                            incident_id=inc_id,
                                            from_state=None,
                                            to_state=init_state,
                                            severity=candidate["severity"],
                                            reason=reason,
                                            metrics_snapshot={
                                                "request_rate": obs.request_rate,
                                                "technical_error_rate": obs.technical_error_rate,
                                                "p95_latency_ms": obs.p95_latency_ms,
                                            },
                                            occurred_at=end_utc,
                                        )
                                    )
                                    inc_created += 1
                                    active_ids.append(inc_id)
                                    if init_state == "active":
                                        active_for_corr.append(
                                            {
                                                "id": inc_id,
                                                "service_id": obs.service_id,
                                                "service_name": obs.service_name,
                                            }
                                        )
                                        need_evidence.append(
                                            (inc_id, obs.service_name, obs.service_namespace)
                                        )
                                else:
                                    cur_state: IncidentLifecycleState = existing.lifecycle_state  # type: ignore[assignment]
                                    nxt_state, reason = self._sm.evaluate_abnormal_observation(
                                        current_state=cur_state,
                                        consecutive_abnormal=existing.consecutive_abnormal,
                                        incoming_severity=candidate["severity"],
                                        sample_count=obs.request_count or 0.0,
                                    )
                                    sev_changed = _SEV_RANK[candidate["severity"]] != _SEV_RANK.get(
                                        existing.severity, 1
                                    )
                                    state_changed = nxt_state != cur_state
                                    existing.lifecycle_state = nxt_state
                                    existing.severity = candidate["severity"]
                                    existing.summary = candidate["summary"]
                                    existing.latest_observed_at = end_utc
                                    existing.consecutive_abnormal += 1
                                    existing.consecutive_healthy = 0
                                    if nxt_state == "active" and existing.confirmed_at is None:
                                        existing.confirmed_at = end_utc
                                    existing.evidence_summary = {
                                        **existing.evidence_summary,
                                        "anomalies": [
                                            a.model_dump(mode="json")
                                            for a in candidate["anomalies"]
                                        ],
                                    }
                                    if state_changed or sev_changed:
                                        repo.add_timeline_event(
                                            IncidentTimelineEventRecord(
                                                id=str(uuid.uuid4()),
                                                incident_id=existing.id,
                                                from_state=cur_state,
                                                to_state=nxt_state,
                                                severity=candidate["severity"],
                                                reason=reason,
                                                metrics_snapshot={
                                                    "request_rate": obs.request_rate,
                                                    "technical_error_rate": (
                                                        obs.technical_error_rate
                                                    ),
                                                    "p95_latency_ms": obs.p95_latency_ms,
                                                },
                                                occurred_at=end_utc,
                                            )
                                        )
                                    inc_updated += 1
                                    active_ids.append(existing.id)
                                    if nxt_state == "active":
                                        active_for_corr.append(
                                            {
                                                "id": existing.id,
                                                "service_id": obs.service_id,
                                                "service_name": obs.service_name,
                                            }
                                        )
                            else:
                                # Evaluate recovery for open incidents on this service
                                is_healthy_sample, h_reason = (
                                    self._recovery.is_healthy_recovery_sample(obs)
                                )
                                for existing in svc_open:
                                    cur_state = existing.lifecycle_state  # type: ignore[assignment]
                                    if is_healthy_sample:
                                        nxt_state, r_reason = self._sm.evaluate_healthy_observation(
                                            current_state=cur_state,
                                            consecutive_healthy=existing.consecutive_healthy,
                                            recovery_started_at=existing.recovery_started_at,
                                            now=end_utc,
                                        )
                                        existing.consecutive_healthy += 1
                                        existing.consecutive_abnormal = 0
                                        existing.latest_observed_at = end_utc
                                        if (
                                            nxt_state == "recovering"
                                            and existing.recovery_started_at is None
                                        ):
                                            existing.recovery_started_at = end_utc
                                        if nxt_state == "resolved":
                                            existing.resolved_at = end_utc
                                            inc_resolved += 1
                                        else:
                                            inc_updated += 1
                                            active_ids.append(existing.id)
                                        if nxt_state != cur_state:
                                            existing.lifecycle_state = nxt_state
                                            repo.add_timeline_event(
                                                IncidentTimelineEventRecord(
                                                    id=str(uuid.uuid4()),
                                                    incident_id=existing.id,
                                                    from_state=cur_state,
                                                    to_state=nxt_state,
                                                    severity=existing.severity,
                                                    reason=r_reason,
                                                    metrics_snapshot={
                                                        "request_rate": obs.request_rate,
                                                        "technical_error_rate": (
                                                            obs.technical_error_rate
                                                        ),
                                                        "p95_latency_ms": obs.p95_latency_ms,
                                                    },
                                                    occurred_at=end_utc,
                                                )
                                            )
                                    else:
                                        # Missing/insufficient telemetry must not advance recovery
                                        active_ids.append(existing.id)

                            # Determine service health state
                            if obs.completeness in {"unavailable", "insufficient"}:
                                health_state: ServiceHealthState = "unknown"
                                state_reason = "; ".join(obs.warnings) or "Insufficient telemetry."
                            elif active_ids:
                                open_recs = [
                                    r for r in repo.list_open_incidents() if r.id in active_ids
                                ]
                                if any(r.lifecycle_state == "active" for r in open_recs):
                                    health_state = "incident"
                                    state_reason = "Active incident detected."
                                elif any(r.lifecycle_state == "recovering" for r in open_recs):
                                    health_state = "recovering"
                                    state_reason = (
                                        "Incident recovering; holding for healthy samples."
                                    )
                                else:
                                    health_state = "degraded"
                                    state_reason = (
                                        "Pending abnormal observation under confirmation."
                                    )
                            elif b_lat.state == "initialising" and b_rps.state == "initialising":
                                health_state = "initialising"
                                state_reason = (
                                    "Collecting initial baseline observations; "
                                    "absolute checks active."
                                )
                            else:
                                health_state = "healthy"
                                state_reason = (
                                    "Request error rate and latency within healthy thresholds."
                                )

                            health_snaps.append(
                                ServiceHealthSnapshotRecord(
                                    id=str(uuid.uuid4()),
                                    evaluation_id=eval_id,
                                    service_id=obs.service_id,
                                    service_name=obs.service_name,
                                    service_namespace=obs.service_namespace,
                                    health_state=health_state,
                                    previous_state=prev_state,
                                    state_reason=state_reason,
                                    request_count=obs.request_count,
                                    request_rate=obs.request_rate,
                                    technical_failure_count=obs.technical_failure_count,
                                    technical_error_rate=obs.technical_error_rate,
                                    business_decline_count=obs.business_decline_count,
                                    business_decline_rate=obs.business_decline_rate,
                                    p50_latency_ms=obs.p50_latency_ms,
                                    p95_latency_ms=obs.p95_latency_ms,
                                    p99_latency_ms=obs.p99_latency_ms,
                                    histogram_observations=obs.histogram_observations,
                                    data_freshness_seconds=obs.data_freshness_seconds,
                                    completeness=obs.completeness,
                                    confidence=obs.confidence,
                                    active_anomaly_count=len(anomalies),
                                    active_incident_ids=active_ids,
                                    warnings=obs.warnings,
                                    observed_at=obs.observed_at,
                                )
                            )

                        # Multi-service correlation
                        corr_groups = correlate_active_incidents(active_for_corr)
                        for cg in corr_groups:
                            for inc_id in cg["incident_ids"]:
                                inc_rec = repo.get_incident(inc_id)
                                if inc_rec is not None:
                                    inc_rec.correlation_group_id = cg["correlation_group_id"]
                                    inc_rec.suspected_originating_service = cg[
                                        "suspected_originating_service"
                                    ]
                                    inc_rec.affected_services = cg["confirmed_affected_services"]

                        repo.add_health_snapshots(health_snaps)
                        eval_rec.successful_observations = succ_obs
                        eval_rec.missing_observations = miss_obs
                        eval_rec.baseline_ready_count = base_ready
                        eval_rec.anomalies_detected = anomalies_cnt
                        eval_rec.incidents_created = inc_created
                        eval_rec.incidents_updated = inc_updated
                        eval_rec.incidents_resolved = inc_resolved
                        eval_rec.completed_at = datetime.now(UTC)
                        eval_rec.duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                        eval_rec.status = (
                            "partial"
                            if miss_obs > 0 and succ_obs > 0
                            else ("completed" if succ_obs > 0 else "partial")
                        )
                        session.commit()
                        session.refresh(eval_rec)
                        return _to_eval_response(eval_rec), need_evidence
                    except Exception:
                        session.rollback()
                        raise

            eval_resp, need_evidence = await anyio.to_thread.run_sync(_process_and_persist)

            # Attach bounded supplementary Loki/Tempo evidence for newly confirmed active incidents
            if req.include_supplementary_evidence and need_evidence:
                for inc_id, sname, sns in need_evidence[:3]:
                    supp = await self._fetch_supplementary_evidence(
                        service_name=sname, service_namespace=sns, start=start_utc, end=end_utc
                    )

                    def _attach(iid: str = inc_id, ev: dict[str, Any] = supp) -> None:
                        with self._session_factory() as session:
                            rec = IncidentRepository(session).get_incident(iid)
                            if rec is not None:
                                rec.evidence_summary = {**rec.evidence_summary, **ev}
                                session.commit()

                    await anyio.to_thread.run_sync(_attach)

            return eval_resp

    async def list_incidents(
        self,
        *,
        service_id: str | None = None,
        severity: str | None = None,
        lifecycle_state: str | None = None,
        category: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> IncidentListResponse:
        def _q() -> IncidentListResponse:
            with self._session_factory() as session:
                rows, total = IncidentRepository(session).list_incidents(
                    service_id=service_id,
                    severity=severity,
                    lifecycle_state=lifecycle_state,
                    category=category,
                    start=start,
                    end=end,
                    limit=limit,
                    offset=offset,
                )
                return IncidentListResponse(
                    total=total,
                    limit=limit,
                    offset=offset,
                    incidents=[_to_incident_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def list_active_incidents(self) -> IncidentListResponse:
        def _q() -> IncidentListResponse:
            with self._session_factory() as session:
                rows = IncidentRepository(session).list_open_incidents()
                return IncidentListResponse(
                    total=len(rows),
                    limit=len(rows) or 50,
                    offset=0,
                    incidents=[_to_incident_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def get_incident(self, incident_id: str) -> IncidentResponse:
        def _q() -> IncidentResponse:
            with self._session_factory() as session:
                rec = IncidentRepository(session).get_incident(incident_id)
                if rec is None:
                    raise NotFoundError(f"Incident '{incident_id}' not found.")
                return _to_incident_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def get_timeline(self, incident_id: str) -> list[IncidentTimelineEventResponse]:
        def _q() -> list[IncidentTimelineEventResponse]:
            with self._session_factory() as session:
                repo = IncidentRepository(session)
                if repo.get_incident(incident_id) is None:
                    raise NotFoundError(f"Incident '{incident_id}' not found.")
                return [
                    IncidentTimelineEventResponse(
                        id=e.id,
                        incident_id=e.incident_id,
                        from_state=e.from_state,
                        to_state=e.to_state,
                        severity=e.severity,
                        reason=e.reason,
                        metrics_snapshot=e.metrics_snapshot,
                        occurred_at=e.occurred_at,
                    )
                    for e in repo.get_timeline(incident_id)
                ]

        return await anyio.to_thread.run_sync(_q)

    async def get_evidence(self, incident_id: str) -> dict[str, Any]:
        def _q() -> dict[str, Any]:
            with self._session_factory() as session:
                rec = IncidentRepository(session).get_incident(incident_id)
                if rec is None:
                    raise NotFoundError(f"Incident '{incident_id}' not found.")
                return {
                    "incident_id": rec.id,
                    "service_id": rec.service_id,
                    "category": rec.category,
                    "severity": rec.severity,
                    "lifecycle_state": rec.lifecycle_state,
                    "affected_services": rec.affected_services,
                    "correlation_group_id": rec.correlation_group_id,
                    "suspected_originating_service": rec.suspected_originating_service,
                    "evidence_summary": rec.evidence_summary,
                }

        return await anyio.to_thread.run_sync(_q)

    async def list_evaluations(
        self, *, limit: int = 20, offset: int = 0
    ) -> DetectionEvaluationListResponse:
        def _q() -> DetectionEvaluationListResponse:
            with self._session_factory() as session:
                rows, total = IncidentRepository(session).list_evaluations(
                    limit=limit, offset=offset
                )
                return DetectionEvaluationListResponse(
                    total=total,
                    limit=limit,
                    offset=offset,
                    evaluations=[_to_eval_response(r) for r in rows],
                )

        return await anyio.to_thread.run_sync(_q)

    async def list_service_health(self) -> ServiceHealthListResponse:
        def _q() -> ServiceHealthListResponse:
            with self._session_factory() as session:
                rows = IncidentRepository(session).get_latest_health_per_service()
                return ServiceHealthListResponse(
                    total=len(rows), services=[_to_health_response(r) for r in rows]
                )

        return await anyio.to_thread.run_sync(_q)

    async def get_service_health(self, service_id: str) -> ServiceHealthResponse:
        def _q() -> ServiceHealthResponse:
            with self._session_factory() as session:
                repo = IncidentRepository(session)
                rec = repo.get_latest_service_health(service_id)
                if rec is None and "/" not in service_id:
                    rec = repo.get_latest_service_health(
                        f"{self._settings.default_service_namespace}/{service_id}"
                    )
                if rec is None:
                    raise NotFoundError(f"Health snapshot for service '{service_id}' not found.")
                return _to_health_response(rec)

        return await anyio.to_thread.run_sync(_q)

    async def get_summary_and_governor_contract(
        self,
    ) -> tuple[IncidentSummaryResponse, GovernorHealthContract]:
        def _q() -> tuple[IncidentSummaryResponse, GovernorHealthContract]:
            with self._session_factory() as session:
                repo = IncidentRepository(session)
                open_incs = repo.list_open_incidents()
                snaps = repo.get_latest_health_per_service()
                latest_eval = repo.get_latest_evaluation()

                active_cnt = sum(1 for i in open_incs if i.lifecycle_state == "active")
                pending_cnt = sum(1 for i in open_incs if i.lifecycle_state == "pending")
                recov_cnt = sum(1 for i in open_incs if i.lifecycle_state == "recovering")
                crit_cnt = sum(1 for i in open_incs if i.severity == "critical")
                warn_cnt = sum(1 for i in open_incs if i.severity == "warning")

                svc_states: dict[str, ServiceHealthState] = {
                    s.service_id: s.health_state  # type: ignore[misc]
                    for s in snaps
                }
                if active_cnt > 0:
                    global_state: ServiceHealthState = "incident"
                elif recov_cnt > 0:
                    global_state = "recovering"
                elif pending_cnt > 0 or any(v == "degraded" for v in svc_states.values()):
                    global_state = "degraded"
                elif not snaps or all(v == "unknown" for v in svc_states.values()):
                    global_state = "unknown"
                elif any(v == "initialising" for v in svc_states.values()):
                    global_state = "initialising"
                else:
                    global_state = "healthy"

                highest_sev: IncidentSeverity | None = None
                if open_incs:
                    highest_sev = max(
                        (i.severity for i in open_incs),  # type: ignore[misc]
                        key=lambda s: _SEV_RANK.get(s, 0),
                    )

                latest_inc_at = max((i.latest_observed_at for i in open_incs), default=None)
                freshness_vals = [
                    s.data_freshness_seconds for s in snaps if s.data_freshness_seconds is not None
                ]
                max_freshness = max(freshness_vals) if freshness_vals else None

                summary = IncidentSummaryResponse(
                    active_count=active_cnt,
                    pending_count=pending_cnt,
                    recovering_count=recov_cnt,
                    critical_count=crit_cnt,
                    warning_count=warn_cnt,
                    latest_incident_at=latest_inc_at,
                    latest_evaluation_at=latest_eval.completed_at if latest_eval else None,
                    global_health_state=global_state,
                )
                contract = GovernorHealthContract(
                    global_health_state=global_state,
                    service_health_states=svc_states,
                    active_incident_count=active_cnt,
                    critical_incident_count=crit_cnt,
                    affected_services=sorted({i.service_id for i in open_incs}),
                    highest_severity=highest_sev,
                    confidence="high"
                    if snaps and latest_eval and latest_eval.status == "completed"
                    else "low",
                    telemetry_freshness_seconds=max_freshness,
                    recovery_in_progress=recov_cnt > 0,
                    last_state_transition=latest_inc_at,
                    warnings=latest_eval.warnings if latest_eval else ["No evaluation run yet."],
                )
                return summary, contract

        return await anyio.to_thread.run_sync(_q)
