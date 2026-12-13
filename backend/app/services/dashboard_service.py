"""Operational overview service aggregating multi-signal telemetry with partial-failure safety."""

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.cache import BoundedTTLCache
from app.core.config import Settings
from app.core.exceptions import BackendUnavailableError
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.repositories.cost_repository import CostRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.pricing_repository import PricingRepository
from app.repositories.recommendation_repository import RecommendationRepository
from app.schemas.telemetry import OverviewResponse, QueryWindowMetadata
from app.services.inventory_service import InventoryService
from app.services.telemetry_service import TelemetryService


class DashboardService:
    """Builds the operational overview from live Prometheus, Loki, Tempo, and Collector data."""

    def __init__(
        self,
        *,
        settings: Settings,
        prometheus: PrometheusClient,
        loki: LokiClient,
        telemetry_service: TelemetryService,
        inventory_service: InventoryService,
        cache: BoundedTTLCache[Any],
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        self._settings = settings
        self._prometheus = prometheus
        self._loki = loki
        self._telemetry = telemetry_service
        self._inventory = inventory_service
        self._cache = cache
        self._session_factory = session_factory

    def _read_latest_cost_summary(self) -> dict[str, Any]:
        if self._session_factory is None:
            return {"status": "unavailable"}
        try:
            with self._session_factory() as session:
                crepo = CostRepository(session)
                snap = crepo.get_latest_snapshot()
                if snap is None:
                    return {"status": "unavailable"}
                sav = crepo.get_latest_savings(snap.id)
                psnap = PricingRepository(session).get_snapshot(snap.pricing_snapshot_id)
                return {
                    "status": "available",
                    "cost_snapshot_id": snap.id,
                    "monthly_total_cost": snap.monthly_total_cost,
                    "currency": snap.currency,
                    "is_illustrative": snap.is_illustrative,
                    "completeness": snap.completeness,
                    "pricing_profile_name": psnap.profile_name if psnap else None,
                    "signal_breakdown": snap.signal_breakdown_json,
                    "base_monthly_savings": sav.base_monthly_savings if sav else None,
                    "estimate_timestamp": snap.created_at.isoformat(),
                }
        except Exception:
            return {"status": "unavailable"}

    def _read_latest_incident_summary(self) -> dict[str, Any]:
        if self._session_factory is None:
            return {"status": "unavailable"}
        try:
            with self._session_factory() as session:
                repo = IncidentRepository(session)
                latest_eval = repo.get_latest_evaluation()
                if latest_eval is None:
                    return {"status": "unavailable"}
                open_incs = repo.list_open_incidents()
                snaps = repo.get_latest_health_per_service()
                active_cnt = sum(1 for i in open_incs if i.lifecycle_state == "active")
                crit_cnt = sum(1 for i in open_incs if i.severity == "critical")
                healthy_cnt = sum(1 for s in snaps if s.health_state == "healthy")
                degraded_cnt = sum(
                    1 for s in snaps if s.health_state in {"degraded", "incident", "recovering"}
                )
                unknown_cnt = sum(1 for s in snaps if s.health_state in {"unknown", "initialising"})
                return {
                    "status": "available",
                    "active_incident_count": active_cnt,
                    "critical_incident_count": crit_cnt,
                    "healthy_service_count": healthy_cnt,
                    "degraded_service_count": degraded_cnt,
                    "unknown_service_count": unknown_cnt,
                    "latest_evaluation_at": (
                        latest_eval.completed_at.isoformat() if latest_eval.completed_at else None
                    ),
                    "latest_incident_at": (
                        max((i.latest_observed_at for i in open_incs), default=None).isoformat()
                        if open_incs
                        else None
                    ),
                }
        except Exception:
            return {"status": "unavailable"}

    def _read_latest_recommendation_summary(self) -> dict[str, Any]:
        if self._session_factory is None:
            return {"status": "unavailable"}
        try:
            with self._session_factory() as session:
                rrepo = RecommendationRepository(session)
                latest_run = rrepo.get_latest_run()
                if latest_run is None:
                    return {"status": "unavailable"}
                rows, total = rrepo.list_recommendations(review_status="open", limit=200, offset=0)
                by_sig: dict[str, int] = {}
                by_risk: dict[str, int] = {}
                elig = def_cnt = blk = man = 0
                top_elig = None
                for r in rows:
                    by_sig[r.signal_type] = by_sig.get(r.signal_type, 0) + 1
                    by_risk[r.diagnostic_risk] = by_risk.get(r.diagnostic_risk, 0) + 1
                    if r.eligibility_status == "eligible_for_review":
                        elig += 1
                        if top_elig is None:
                            top_elig = r.id
                    elif (
                        r.eligibility_status.startswith("deferred_")
                        or r.eligibility_status == "stale"
                    ):
                        def_cnt += 1
                    elif r.eligibility_status.startswith("blocked_"):
                        blk += 1
                    elif r.eligibility_status == "manual_review_required":
                        man += 1
                return {
                    "status": "available",
                    "total_current": total,
                    "eligible_count": elig,
                    "deferred_count": def_cnt,
                    "blocked_count": blk,
                    "manual_review_count": man,
                    "by_signal": by_sig,
                    "by_risk": by_risk,
                    "highest_priority_eligible_id": top_elig,
                    "latest_generation_at": latest_run.created_at.isoformat(),
                }
        except Exception:
            return {"status": "unavailable"}

    def _read_latest_policy_summary(self) -> dict[str, Any] | None:
        if self._session_factory is None:
            return None
        try:
            from app.policies.config_registry import ConfigRegistry, detect_configuration_drift
            from app.repositories.policy_repository import PolicyRepository

            registry = ConfigRegistry(
                collector_dir=self._settings.resolved_otel_collector_generated_dir.parent
            )
            with self._session_factory() as session:
                repo = PolicyRepository(session)
                counts = repo.get_summary_counts()
                latest_applied = repo.get_latest_applied_deployment()
                latest_any = repo.get_latest_deployment_any()
                expected_hash = (
                    latest_applied.candidate_config_hash
                    if latest_applied
                    else (
                        registry.get_baseline_hash()
                        if registry.baseline_config_path.exists()
                        else None
                    )
                )
                runtime_verified = bool(latest_applied.runtime_verified) if latest_applied else True
                if registry.baseline_config_path.exists():
                    drift_status, active_hash, drift_msg = detect_configuration_drift(
                        registry=registry,
                        expected_active_hash=expected_hash,
                        runtime_verified=runtime_verified,
                    )
                else:
                    drift_status, active_hash, drift_msg = (
                        "runtime_unknown",
                        None,
                        "Baseline missing",
                    )
                return {
                    **counts,
                    "active_config_hash": active_hash,
                    "configuration_verification_status": (
                        "verified" if drift_status == "in_sync" else drift_status
                    ),
                    "configuration_drift_status": drift_status,
                    "last_deployment_at": (
                        (latest_any.completed_at or latest_any.requested_at).isoformat()
                        if latest_any
                        else None
                    ),
                    "current_policy_mode": (
                        "healthy_optimised"
                        if latest_applied and drift_status == "in_sync"
                        else "baseline"
                    ),
                    "warnings": [drift_msg] if drift_status == "drift_detected" else [],
                }
        except Exception:
            return {"status": "unavailable"}

    def _read_latest_governor_summary(self) -> dict[str, Any] | None:
        if self._session_factory is None:
            return None
        try:
            from app.intelligence.budget_governor.config import GovernorConfig
            from app.repositories.governor_repository import GovernorRepository

            with self._session_factory() as session:
                repo = GovernorRepository(session)
                state = repo.get_or_create_state()
                cfg = GovernorConfig.model_validate(state.settings_json)
                latest_dec = repo.list_decisions(limit=1)
                pending = repo.get_pending_transition()
                latest_tr = repo.list_transitions(limit=1)
                dec = latest_dec[0].decision_json if latest_dec else {}
                fin = dec.get("financial_context") or {}
                hlth = (dec.get("supporting_evidence") or {}).get("health") or {}
                return {
                    "enabled": cfg.control_mode != "disabled",
                    "control_mode": cfg.control_mode,
                    "operating_mode": state.operating_mode,
                    "observed_health": hlth.get("aggregated_state", "unknown"),
                    "desired_profile": state.desired_profile,
                    "verified_active_profile": state.verified_active_profile,
                    "budget_utilisation_pct": fin.get("budget_utilisation_pct"),
                    "projected_monthly_cost_usd": fin.get("projected_monthly_cost_usd"),
                    "estimated_monthly_savings_usd": fin.get("estimated_monthly_savings_usd"),
                    "active_incidents": hlth.get("active_incident_count", 0),
                    "last_evaluation_at": (
                        state.last_evaluated_at.isoformat() if state.last_evaluated_at else None
                    ),
                    "last_successful_transition_at": (
                        latest_tr[0].completed_at.isoformat()
                        if latest_tr and latest_tr[0].completed_at
                        else None
                    ),
                    "pending_deployment": pending is not None,
                    "warnings": fin.get("warnings", []),
                }
        except Exception:
            return {"status": "unavailable"}

    def _read_latest_evaluation_summary(self) -> dict[str, Any] | None:
        if self._session_factory is None:
            return None
        try:
            from app.repositories.evaluation_repository import EvaluationRepository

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
                    rest_delay = (latest.governor_json or {}).get(
                        "detection_to_restoration_seconds"
                    )
                return {
                    **counts,
                    "latest_evaluation_id": latest.id if latest else None,
                    "latest_noise_log_reduction_pct": noise_red,
                    "latest_protected_trace_retention_pct": prot_ret,
                    "latest_achieved_log_monthly_savings_usd": est_sav,
                    "latest_incident_to_restoration_seconds": rest_delay,
                    "latest_evaluation_at": (
                        latest.completed_at.isoformat() if latest and latest.completed_at else None
                    ),
                    "trace_sampling_status": "deferred_unsupported",
                }
        except Exception:
            return {"status": "unavailable"}

    async def get_overview(
        self,
        *,
        start: datetime,
        end: datetime,
        namespace: str | None = None,
        use_cache: bool = True,
    ) -> OverviewResponse:
        target_ns = namespace or self._settings.default_service_namespace
        cache_key = f"overview:{target_ns}:{int(start.timestamp())}:{int(end.timestamp())}"
        if use_cache:
            cached, is_stale, _ = self._cache.get(cache_key)
            if cached is not None and not is_stale:
                resp = OverviewResponse.model_validate(cached)
                resp.metadata.cached = True
                return resp

        window_seconds = max(15, int((end - start).total_seconds()))
        warnings: list[str] = []

        inv_task = self._inventory.list_services(
            namespace=target_ns, start=start, end=end, use_cache=use_cache
        )
        gw_rate_task = self._prometheus.get_counter_rate(
            "demo_http_requests_total",
            labels={"service_namespace": target_ns, "service_name": "api-gateway"},
            window_seconds=window_seconds,
            eval_time=end,
        )
        gw_err_task = self._prometheus.get_counter_rate(
            "demo_http_technical_errors_total",
            labels={"service_namespace": target_ns, "service_name": "api-gateway"},
            window_seconds=window_seconds,
            eval_time=end,
        )
        gw_p95_task = self._prometheus.get_histogram_quantile_ms(
            "demo_http_request_duration_ms_milliseconds_bucket",
            0.95,
            labels={"service_namespace": target_ns, "service_name": "api-gateway"},
            window_seconds=window_seconds,
            eval_time=end,
        )
        agg_rate_task = self._prometheus.get_counter_rate(
            "demo_http_requests_total",
            labels={"service_namespace": target_ns},
            window_seconds=window_seconds,
            eval_time=end,
        )
        series_cnt_task = self._prometheus.count_series_for_metric(
            "demo_http_requests_total",
            labels={"service_namespace": target_ns},
            eval_time=end,
        )
        log_cnt_task = self._loki.count_logs(
            window_seconds=window_seconds,
            service_namespace=target_ns,
            eval_time=end,
        )
        collector_task = self._telemetry.get_collector_stats()
        sources_task = self._telemetry.get_sources_status()

        results = await asyncio.gather(
            inv_task,
            gw_rate_task,
            gw_err_task,
            gw_p95_task,
            agg_rate_task,
            series_cnt_task,
            log_cnt_task,
            collector_task,
            sources_task,
            return_exceptions=True,
        )
        (
            inv_res,
            gw_rate_res,
            gw_err_res,
            gw_p95_res,
            agg_rate_res,
            series_cnt_res,
            log_cnt_res,
            collector_res,
            sources_res,
        ) = results

        sources_list = [] if isinstance(sources_res, Exception) else sources_res.sources
        if not isinstance(sources_res, Exception) and sources_res.overall_status == "unavailable":
            raise BackendUnavailableError(
                "observability",
                "All core observability backends (Prometheus, Loki, Tempo) are unavailable.",
            )

        partial_data = False
        svc_count = svc_m = svc_l = svc_t = None
        if isinstance(inv_res, Exception):
            partial_data = True
            err_detail = getattr(inv_res, "message", type(inv_res).__name__)
            warnings.append(f"Service inventory unavailable: {err_detail}")
        else:
            partial_data = inv_res.partial_data
            warnings.extend(inv_res.metadata.warnings)
            svc_count = len(inv_res.services)
            svc_m = sum(1 for s in inv_res.services if s.metrics_available)
            svc_l = sum(1 for s in inv_res.services if s.logs_available)
            svc_t = sum(1 for s in inv_res.services if s.traces_available)

        def _first_val(res: Any) -> float | None:
            if isinstance(res, Exception):
                return None
            s = res.get("series", [])
            return s[0]["samples"][0]["value"] if s else None

        gw_rate = _first_val(gw_rate_res)
        gw_err = _first_val(gw_err_res)
        gw_p95 = _first_val(gw_p95_res)
        agg_rate = _first_val(agg_rate_res)
        active_series = None if isinstance(series_cnt_res, Exception) else series_cnt_res

        log_count: float | None = None
        if not isinstance(log_cnt_res, Exception) and log_cnt_res:
            log_count = log_cnt_res[0].get("value")

        collector_out = None if isinstance(collector_res, Exception) else collector_res
        if isinstance(collector_res, Exception):
            partial_data = True
            warnings.append("Collector operational statistics unavailable.")

        now_utc = datetime.now(UTC)
        response = OverviewResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=now_utc,
                source_backend="multi",
                result_count=svc_count or 0,
                warnings=warnings,
            ),
            partial_data=partial_data,
            service_count=svc_count,
            services_with_metrics=svc_m,
            services_with_logs=svc_l,
            services_with_traces=svc_t,
            gateway_request_rate=gw_rate,
            gateway_technical_error_rate=gw_err,
            gateway_p95_latency_ms=gw_p95,
            aggregate_service_request_rate=agg_rate,
            active_metric_series_count=active_series,
            log_count_window=log_count,
            collector=collector_out,
            sources=sources_list,
            cost_summary=self._read_latest_cost_summary(),
            incident_summary=self._read_latest_incident_summary(),
            recommendation_summary=self._read_latest_recommendation_summary(),
            policy_summary=self._read_latest_policy_summary(),
            governor_summary=self._read_latest_governor_summary(),
            evaluation_summary=self._read_latest_evaluation_summary(),
        )
        if not partial_data:
            self._cache.set(
                cache_key, response.model_dump(mode="json"), stored_at_utc=now_utc.isoformat()
            )
        return response
