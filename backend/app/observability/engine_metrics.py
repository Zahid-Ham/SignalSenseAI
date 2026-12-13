"""Bounded-cardinality Prometheus metrics exporter for SignalSense AI intelligence (Command 16)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import desc, inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.intelligence.budget_governor.budget_manager import evaluate_budget
from app.intelligence.budget_governor.config import BudgetConfig, GovernorConfig
from app.models.analysis import AnalysisRunRecord, WasteFindingRecord
from app.models.cost import CostSnapshotRecord, SavingsEstimateRecord
from app.models.evaluation import EvaluationRecord
from app.models.governor import GovernorTransitionRecord
from app.models.recommendation import RecommendationRecord, RecommendationRunRecord
from app.repositories.governor_repository import GovernorRepository
from app.repositories.incident_repository import IncidentRepository

HEALTH_STATE_ENUM: dict[str, int] = {
    "unknown": 0,
    "initialising": 0,
    "healthy": 1,
    "recovering": 2,
    "degraded": 3,
    "incident": 4,
}

CONTROL_MODE_ENUM: dict[str, int] = {
    "disabled": 0,
    "advisory": 1,
    "automatic": 2,
    "manual_override": 3,
}

OPERATING_MODE_ENUM: dict[str, int] = {
    "baseline": 0,
    "healthy_optimised": 1,
    "degraded": 2,
    "incident": 3,
    "recovering": 4,
    "unknown": 5,
    "manual_override": 6,
    "faulted": 7,
}

PROFILE_ENUM: dict[str, int] = {
    "baseline": 0,
    "healthy": 1,
    "incident": 2,
    "recovery": 3,
    "unknown_health": 4,
}


def _age_seconds(dt: datetime | None, now: datetime) -> float | None:
    if dt is None:
        return None
    dt_utc = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return round(max(0.0, (now - dt_utc).total_seconds()), 2)


class SignalSenseIntelligenceCollector:
    """Custom read-only Collector reading persisted SQLite intelligence without side effects."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def collect(self):  # type: ignore[no-untyped-def]
        now = datetime.now(UTC)

        g_up = GaugeMetricFamily(
            "signalsense_backend_up",
            "1 when the SignalSense AI backend metrics collector is operational.",
        )
        g_up.add_metric([], 1.0)
        yield g_up

        g_ts_supported = GaugeMetricFamily(
            "signalsense_evaluation_trace_sampling_supported",
            "Whether healthy trace tail sampling is currently supported (0=deferred, 1=supported).",
        )
        g_ts_supported.add_metric([], 0.0)
        yield g_ts_supported

        with self._session_factory() as session:
            bind = session.get_bind()
            try:
                if not inspect(bind).has_table("analysis_runs"):
                    return
                yield from self._collect_from_session(session, now)
            except SQLAlchemyError:
                return

    def _collect_from_session(self, session: Session, now: datetime):  # type: ignore[no-untyped-def]
        # 1. Analysis runs & findings (bounded labels: signal, classification)
        latest_run = session.execute(
            select(AnalysisRunRecord)
            .where(AnalysisRunRecord.status.in_(["completed", "partial"]))
            .order_by(desc(AnalysisRunRecord.completed_at))
            .limit(1)
        ).scalar_one_or_none()
        all_runs_cnt = len(session.execute(select(AnalysisRunRecord.id)).all())

        g_an_runs = GaugeMetricFamily(
            "signalsense_analysis_runs_count",
            "Total persisted telemetry waste analysis runs.",
        )
        g_an_runs.add_metric([], float(all_runs_cnt))
        yield g_an_runs

        if latest_run is not None:
            if latest_run.duration_ms is not None:
                g_an_dur = GaugeMetricFamily(
                    "signalsense_analysis_duration_seconds",
                    "Execution duration of the latest completed waste analysis run.",
                )
                g_an_dur.add_metric([], round(latest_run.duration_ms / 1000.0, 4))
                yield g_an_dur
            an_age = _age_seconds(latest_run.completed_at or latest_run.started_at, now)
            if an_age is not None:
                g_an_fresh = GaugeMetricFamily(
                    "signalsense_analysis_freshness_seconds",
                    "Age in seconds of the latest waste analysis run.",
                )
                g_an_fresh.add_metric([], an_age)
                yield g_an_fresh

            findings = list(
                session.execute(
                    select(WasteFindingRecord).where(
                        WasteFindingRecord.analysis_run_id == latest_run.id
                    )
                )
                .scalars()
                .all()
            )
            counts: dict[tuple[str, str], int] = {}
            for f in findings:
                cls_key = (
                    "protected" if f.protection_status == "protected" else "optimisation_candidate"
                )
                key = (f.signal_type, cls_key)
                counts[key] = counts.get(key, 0) + 1
            g_findings = GaugeMetricFamily(
                "signalsense_analysis_findings_count",
                "Latest waste analysis finding counts by signal and classification.",
                labels=["signal", "classification"],
            )
            for (sig, cls_key), cnt in counts.items():
                g_findings.add_metric([sig, cls_key], float(cnt))
            yield g_findings

        # 2. Recommendations summary by category (bounded enum)
        latest_rec_run = session.execute(
            select(RecommendationRunRecord)
            .order_by(desc(RecommendationRunRecord.created_at))
            .limit(1)
        ).scalar_one_or_none()
        if latest_rec_run is not None:
            recs = list(
                session.execute(
                    select(RecommendationRecord).where(
                        RecommendationRecord.generation_run_id == latest_rec_run.id
                    )
                )
                .scalars()
                .all()
            )
            rec_counts: dict[str, int] = {}
            for r in recs:
                rec_counts[r.category] = rec_counts.get(r.category, 0) + 1
            g_recs = GaugeMetricFamily(
                "signalsense_recommendations_count",
                "Latest recommendation counts by category.",
                labels=["category"],
            )
            for cat, cnt in rec_counts.items():
                g_recs.add_metric([cat], float(cnt))
            yield g_recs

        # 3. Cost & Savings estimates (illustrative USD)
        latest_cost = session.execute(
            select(CostSnapshotRecord).order_by(desc(CostSnapshotRecord.created_at)).limit(1)
        ).scalar_one_or_none()
        proj_cost_dec: Decimal | None = None
        est_sav_dec: Decimal | None = None
        if latest_cost is not None:
            if latest_cost.monthly_total_cost is not None:
                proj_cost_dec = Decimal(str(latest_cost.monthly_total_cost))
                g_cost_tot = GaugeMetricFamily(
                    "signalsense_cost_total_monthly_usd",
                    "Latest illustrative estimated monthly telemetry cost in USD.",
                )
                g_cost_tot.add_metric([], float(proj_cost_dec))
                yield g_cost_tot

            g_cost_sig = GaugeMetricFamily(
                "signalsense_cost_estimated_monthly_usd",
                "Latest illustrative estimated monthly cost by telemetry signal.",
                labels=["signal"],
            )
            for sig_name, sig_obj in (latest_cost.signal_breakdown_json or {}).items():
                if isinstance(sig_obj, dict) and sig_obj.get("monthly_cost") is not None:
                    g_cost_sig.add_metric([str(sig_name)], float(sig_obj["monthly_cost"]))
            yield g_cost_sig

            c_age = _age_seconds(latest_cost.created_at, now)
            if c_age is not None:
                g_cost_fresh = GaugeMetricFamily(
                    "signalsense_cost_freshness_seconds",
                    "Age in seconds of the latest cost estimate snapshot.",
                )
                g_cost_fresh.add_metric([], c_age)
                yield g_cost_fresh

            latest_sav = session.execute(
                select(SavingsEstimateRecord)
                .where(SavingsEstimateRecord.cost_snapshot_id == latest_cost.id)
                .order_by(desc(SavingsEstimateRecord.created_at))
                .limit(1)
            ).scalar_one_or_none()
            if latest_sav is not None:
                est_sav_dec = Decimal(str(latest_sav.base_monthly_savings))
                g_sav = GaugeMetricFamily(
                    "signalsense_cost_savings_monthly_usd",
                    "Latest projected monthly savings opportunities (not achieved savings).",
                    labels=["tier"],
                )
                g_sav.add_metric(["conservative"], float(latest_sav.conservative_monthly_savings))
                g_sav.add_metric(["base"], float(latest_sav.base_monthly_savings))
                g_sav.add_metric(["optimistic"], float(latest_sav.optimistic_monthly_savings))
                yield g_sav

        # 4. Incidents & Service Health
        inc_repo = IncidentRepository(session)
        open_incs = inc_repo.list_open_incidents()
        sev_counts = {"info": 0, "warning": 0, "critical": 0}
        for inc in open_incs:
            sev_counts[inc.severity] = sev_counts.get(inc.severity, 0) + 1
        g_inc = GaugeMetricFamily(
            "signalsense_incidents_active",
            "Currently active incident count by severity.",
            labels=["severity"],
        )
        for sev, cnt in sev_counts.items():
            g_inc.add_metric([sev], float(cnt))
        yield g_inc

        snaps = inc_repo.get_latest_health_per_service()
        if snaps:
            g_hlth = GaugeMetricFamily(
                "signalsense_service_health_state",
                "Service health (0=unknown,1=healthy,2=recovering,3=degraded,4=incident).",
                labels=["service"],
            )
            for s in snaps:
                val = float(HEALTH_STATE_ENUM.get(s.health_state, 0))
                g_hlth.add_metric([s.service_name], val)
            yield g_hlth

        # 5. Budget & Governor State (strictly read-only; no get_or_create writes on scrape)
        gov_repo = GovernorRepository(session)
        gov_state = gov_repo.get_state()
        budget_rec = gov_repo.get_budget()
        if gov_state is not None:
            gov_cfg = GovernorConfig.model_validate(gov_state.settings_json or {})
            g_ctrl = GaugeMetricFamily(
                "signalsense_governor_control_mode",
                "Governor control mode enum (0=disabled,1=advisory,2=automatic,3=manual_override).",
            )
            g_ctrl.add_metric([], float(CONTROL_MODE_ENUM.get(gov_cfg.control_mode, 0)))
            yield g_ctrl

            g_op = GaugeMetricFamily(
                "signalsense_governor_operating_mode",
                "Governor operating mode (0=base,1=opt,2=deg,3=inc,4=rec,5=unk,6=ovr,7=flt).",
            )
            g_op.add_metric([], float(OPERATING_MODE_ENUM.get(gov_state.operating_mode, 0)))
            yield g_op

            g_prof = GaugeMetricFamily(
                "signalsense_governor_profile_state",
                "Desired vs active profile (0=base,1=healthy,2=inc,3=rec,4=unk_health).",
                labels=["role"],
            )
            g_prof.add_metric(["desired"], float(PROFILE_ENUM.get(gov_state.desired_profile, 0)))
            g_prof.add_metric(
                ["verified_active"],
                float(PROFILE_ENUM.get(gov_state.verified_active_profile, 0)),
            )
            yield g_prof

        # Budget evaluation (only when budget row is explicitly initialised)
        if budget_rec is not None:
            budget_cfg = BudgetConfig.model_validate(budget_rec.budget_json or {})
            global_hlth = "incident" if open_incs else ("healthy" if snaps else "unknown")
            b_eval = evaluate_budget(
                budget=budget_cfg,
                projected_monthly_cost=proj_cost_dec,
                estimated_monthly_savings=est_sav_dec,
                cost_created_at=latest_cost.created_at if latest_cost else None,
                health_state=global_hlth,
                now=now,
            )
            g_bud_lim = GaugeMetricFamily(
                "signalsense_budget_monthly_usd",
                "Configured monthly telemetry budget in USD.",
            )
            g_bud_lim.add_metric([], float(b_eval.monthly_budget_usd))
            yield g_bud_lim

            if b_eval.budget_utilisation_pct is not None:
                g_bud_util = GaugeMetricFamily(
                    "signalsense_budget_utilisation_pct",
                    "Projected monthly telemetry cost as percentage of monthly budget.",
                )
                g_bud_util.add_metric([], b_eval.budget_utilisation_pct)
                yield g_bud_util

            if b_eval.projected_overrun_usd is not None:
                g_bud_over = GaugeMetricFamily(
                    "signalsense_budget_overrun_usd",
                    "Projected monthly telemetry budget overrun in USD.",
                )
                g_bud_over.add_metric([], float(b_eval.projected_overrun_usd))
                yield g_bud_over

            g_bud_exc = GaugeMetricFamily(
                "signalsense_budget_exception_active",
                "1 if an incident/degraded budget exception is active.",
            )
            g_bud_exc.add_metric([], 1.0 if b_eval.budget_exception_active else 0.0)
            yield g_bud_exc

        # Governor transitions from persisted DB
        trs = list(session.execute(select(GovernorTransitionRecord)).scalars().all())
        tr_counts: dict[str, int] = {}
        last_dur: float | None = None
        for tr in trs:
            tr_counts[tr.status] = tr_counts.get(tr.status, 0) + 1
            if tr.duration_seconds is not None and tr.status == "completed":
                last_dur = tr.duration_seconds
        g_trs = GaugeMetricFamily(
            "signalsense_governor_transitions_count",
            "Persisted governor transition counts by status.",
            labels=["status"],
        )
        for st_name, cnt in tr_counts.items():
            g_trs.add_metric([st_name], float(cnt))
        yield g_trs

        if last_dur is not None:
            g_tr_dur = GaugeMetricFamily(
                "signalsense_governor_deployment_duration_seconds",
                "Duration in seconds of the latest completed governor profile transition.",
            )
            g_tr_dur.add_metric([], last_dur)
            yield g_tr_dur

        # 6. Latest Completed Evaluation Measurements
        all_evals = list(session.execute(select(EvaluationRecord)).scalars().all())
        ev_counts: dict[str, int] = {}
        for e in all_evals:
            ev_counts[e.status] = ev_counts.get(e.status, 0) + 1
        g_evs = GaugeMetricFamily(
            "signalsense_evaluations_count",
            "Persisted evaluation counts by lifecycle status.",
            labels=["status"],
        )
        for st_name, cnt in ev_counts.items():
            g_evs.add_metric([st_name], float(cnt))
        yield g_evs

        # Prefer latest completed baseline_vs_optimised evaluation with log reduction data
        latest_comp_eval = session.execute(
            select(EvaluationRecord)
            .where(
                EvaluationRecord.status.in_(["completed", "completed_with_limitations"]),
                EvaluationRecord.experiment_type == "baseline_vs_optimised",
            )
            .order_by(desc(EvaluationRecord.completed_at))
            .limit(1)
        ).scalar_one_or_none()
        if latest_comp_eval is not None:
            ev_age = _age_seconds(latest_comp_eval.completed_at, now)
            if ev_age is not None:
                g_ev_fresh = GaugeMetricFamily(
                    "signalsense_evaluation_freshness_seconds",
                    "Age in seconds of the latest completed before/after evaluation.",
                )
                g_ev_fresh.add_metric([], ev_age)
                yield g_ev_fresh

            sigs = {
                s.get("name"): s
                for s in (latest_comp_eval.comparison_json or {}).get("signal_comparisons") or []
            }
            noise_s = sigs.get("eligible_synthetic_noise_logs") or {}
            prot_s = sigs.get("protected_logs") or {}
            bytes_s = sigs.get("estimated_log_payload_bytes") or {}

            def _emit_opt(name: str, doc: str, val: Any) -> Any:
                if val is not None:
                    gm = GaugeMetricFamily(name, doc)
                    gm.add_metric([], float(val))
                    return gm
                return None

            for gm in [
                _emit_opt(
                    "signalsense_evaluation_noise_log_reduction_pct",
                    "Measured eligible synthetic noise-log reduction % in latest evaluation.",
                    noise_s.get("reduction_pct"),
                ),
                _emit_opt(
                    "signalsense_evaluation_baseline_noise_logs",
                    "Baseline eligible synthetic noise-log count in latest evaluation.",
                    noise_s.get("baseline_value"),
                ),
                _emit_opt(
                    "signalsense_evaluation_optimised_noise_logs",
                    "Optimised eligible synthetic noise-log count in latest evaluation.",
                    noise_s.get("optimised_value"),
                ),
                _emit_opt(
                    "signalsense_evaluation_baseline_protected_logs",
                    "Baseline protected log count in latest evaluation.",
                    prot_s.get("baseline_value"),
                ),
                _emit_opt(
                    "signalsense_evaluation_optimised_protected_logs",
                    "Optimised protected log count in latest evaluation.",
                    prot_s.get("optimised_value"),
                ),
                _emit_opt(
                    "signalsense_evaluation_log_bytes_reduction_pct",
                    "Derived log payload byte reduction % in latest evaluation.",
                    bytes_s.get("reduction_pct"),
                ),
                _emit_opt(
                    "signalsense_evaluation_achieved_log_savings_usd",
                    "Estimated achieved monthly log savings USD in latest evaluation.",
                    (latest_comp_eval.financial_json or {}).get("achieved_log_monthly_savings_usd"),
                ),
            ]:
                if gm is not None:
                    yield gm

            if (
                prot_s.get("baseline_value") is not None
                and float(prot_s["baseline_value"]) > 0
                and prot_s.get("optimised_value") is not None
            ):
                prot_ret = round(
                    float(prot_s["optimised_value"]) / float(prot_s["baseline_value"]) * 100.0,
                    2,
                )
                g_pr = GaugeMetricFamily(
                    "signalsense_evaluation_protected_log_retention_pct",
                    "Protected log retention % in latest evaluation.",
                )
                g_pr.add_metric([], prot_ret)
                yield g_pr


class BackendMetricsExporter:
    """Owns the isolated Prometheus registry and API request metrics."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.api_requests_total = Counter(
            "signalsense_api_requests_total",
            "Total HTTP requests handled by SignalSense AI backend.",
            labelnames=["method", "status_class"],
            registry=self.registry,
        )
        self.api_request_duration_seconds = Histogram(
            "signalsense_api_request_duration_seconds",
            "HTTP request latency in seconds for SignalSense AI backend.",
            labelnames=["method"],
            registry=self.registry,
        )
        self.registry.register(SignalSenseIntelligenceCollector(session_factory))

    def record_http_request(
        self, *, method: str, status_code: int, duration_seconds: float
    ) -> None:
        status_class = f"{status_code // 100}xx"
        self.api_requests_total.labels(method=method.upper(), status_class=status_class).inc()
        self.api_request_duration_seconds.labels(method=method.upper()).observe(duration_seconds)

    def render(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
