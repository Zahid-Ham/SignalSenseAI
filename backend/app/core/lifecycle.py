"""FastAPI application lifespan management."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from fastapi import FastAPI

from app.core.cache import BoundedTTLCache
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.db.session import (
    check_database_connectivity,
    create_db_engine,
    create_session_factory,
    dispose_db_engine,
)
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.anomaly_detection.health_metrics import HealthMetricsCollector
from app.intelligence.anomaly_detection.thresholds import load_incident_thresholds
from app.intelligence.cost_estimation.cost_estimator import CostEstimator
from app.intelligence.cost_estimation.savings_estimator import SavingsEstimator
from app.intelligence.cost_estimation.volume_estimator import VolumeEstimator
from app.intelligence.recommendations.recommendation_engine import RecommendationEngine
from app.intelligence.recommendations.thresholds import load_recommendation_thresholds
from app.intelligence.waste_detection.thresholds import load_waste_thresholds
from app.intelligence.waste_detection.waste_analyzer import WasteAnalyzer
from app.observability.engine_metrics import BackendMetricsExporter
from app.services.analysis_service import AnalysisService
from app.services.audit_service import AuditService
from app.services.cost_service import CostService
from app.services.dashboard_service import DashboardService
from app.services.evaluation_service import EvaluationService
from app.services.governor_service import GovernorService
from app.services.incident_service import IncidentService
from app.services.inventory_service import InventoryService
from app.services.policy_service import PolicyService
from app.services.recommendation_service import RecommendationService
from app.services.telemetry_service import TelemetryService
from app.workers.governor_worker import GovernorScheduler, GovernorWorker
from app.workers.incident_worker import IncidentWorker
from app.workers.scheduler import IncidentScheduler


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup and shutdown of foundational DB and observability integration resources."""
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    app.state.settings = settings

    configure_logging(log_level=settings.log_level, log_format=settings.log_format)
    logger = get_logger("lifecycle")

    db_engine = create_db_engine(settings)
    session_factory = create_session_factory(db_engine)
    app.state.db_engine = db_engine
    app.state.session_factory = session_factory

    client_opts = {
        "connect_timeout_seconds": settings.integration_connect_timeout_seconds,
        "read_timeout_seconds": settings.integration_read_timeout_seconds,
        "max_connections": settings.integration_max_connections,
        "max_keepalive_connections": settings.integration_max_keepalive_connections,
        "max_retries": settings.integration_max_retries,
        "retry_backoff_seconds": settings.integration_retry_backoff_seconds,
        "max_response_bytes": settings.integration_max_response_bytes,
    }
    prometheus_client = PrometheusClient(base_url=settings.prometheus_url, **client_opts)
    loki_client = LokiClient(base_url=settings.loki_url, **client_opts)
    tempo_client = TempoClient(base_url=settings.tempo_url, **client_opts)
    grafana_client = GrafanaClient(
        base_url=settings.grafana_url,
        public_url=settings.grafana_public_url,
        username=settings.grafana_username,
        password=settings.grafana_password,
        **client_opts,
    )
    collector_client = CollectorClient(
        health_url=settings.otel_collector_health_url,
        prometheus_client=prometheus_client,
        **client_opts,
    )

    cache: BoundedTTLCache[Any] = BoundedTTLCache(
        max_entries=settings.cache_max_entries,
        default_ttl_seconds=settings.cache_ttl_seconds,
    )
    inventory_service = InventoryService(
        settings=settings,
        prometheus=prometheus_client,
        loki=loki_client,
        tempo=tempo_client,
        cache=cache,
    )
    telemetry_service = TelemetryService(
        settings=settings,
        prometheus=prometheus_client,
        loki=loki_client,
        tempo=tempo_client,
        grafana=grafana_client,
        collector=collector_client,
        cache=cache,
    )
    dashboard_service = DashboardService(
        settings=settings,
        prometheus=prometheus_client,
        loki=loki_client,
        telemetry_service=telemetry_service,
        inventory_service=inventory_service,
        cache=cache,
        session_factory=session_factory,
    )
    thresholds = load_waste_thresholds(settings.waste_thresholds_file)
    thresholds = thresholds.model_copy(
        update={
            "analysis_timeout_seconds": settings.analysis_timeout_seconds,
            "max_analysis_concurrency": settings.analysis_max_concurrency,
        }
    )
    waste_analyzer = WasteAnalyzer(
        prometheus=prometheus_client,
        loki=loki_client,
        tempo=tempo_client,
        collector=collector_client,
        thresholds=thresholds,
    )
    analysis_service = AnalysisService(
        settings=settings,
        thresholds=thresholds,
        waste_analyzer=waste_analyzer,
        session_factory=session_factory,
    )
    default_pricing_path = Path(__file__).resolve().parents[3] / "configs" / "pricing.example.yaml"
    cost_service = CostService(
        settings=settings,
        volume_estimator=VolumeEstimator(
            prometheus=prometheus_client, loki=loki_client, tempo=tempo_client
        ),
        cost_estimator=CostEstimator(),
        savings_estimator=SavingsEstimator(),
        session_factory=session_factory,
        default_pricing_path=default_pricing_path,
    )
    inc_thresholds = load_incident_thresholds(settings.waste_thresholds_file)
    incident_service = IncidentService(
        settings=settings,
        thresholds=inc_thresholds,
        health_collector=HealthMetricsCollector(
            prometheus=prometheus_client,
            collector=collector_client,
            thresholds=inc_thresholds,
        ),
        loki=loki_client,
        tempo=tempo_client,
        session_factory=session_factory,
    )
    incident_worker = IncidentWorker(incident_service)
    incident_scheduler = IncidentScheduler(
        worker=incident_worker,
        interval_seconds=inc_thresholds.evaluation_interval_seconds,
    )
    if settings.incident_scheduler_enabled:
        incident_scheduler.start()
    rec_thresholds = load_recommendation_thresholds(settings.waste_thresholds_file)
    recommendation_service = RecommendationService(
        settings=settings,
        thresholds=rec_thresholds,
        engine=RecommendationEngine(rec_thresholds),
        incident_service=incident_service,
        session_factory=session_factory,
    )
    audit_service = AuditService(session_factory=session_factory)
    policy_service = PolicyService(
        settings=settings,
        session_factory=session_factory,
        audit_service=audit_service,
        recommendation_service=recommendation_service,
        incident_service=incident_service,
    )
    governor_service = GovernorService(
        settings=settings,
        session_factory=session_factory,
        policy_service=policy_service,
        audit_service=audit_service,
    )
    governor_worker = GovernorWorker(governor_service)
    governor_scheduler = GovernorScheduler(governor_worker)
    if settings.governor_scheduler_enabled:
        governor_scheduler.start()
    evaluation_service = EvaluationService(
        settings=settings,
        session_factory=session_factory,
        audit_service=audit_service,
    )

    app.state.prometheus_client = prometheus_client
    app.state.loki_client = loki_client
    app.state.tempo_client = tempo_client
    app.state.grafana_client = grafana_client
    app.state.collector_client = collector_client
    app.state.telemetry_cache = cache
    app.state.inventory_service = inventory_service
    app.state.telemetry_service = telemetry_service
    app.state.dashboard_service = dashboard_service
    app.state.analysis_service = analysis_service
    app.state.cost_service = cost_service
    app.state.incident_service = incident_service
    app.state.incident_worker = incident_worker
    app.state.incident_scheduler = incident_scheduler
    app.state.recommendation_service = recommendation_service
    app.state.audit_service = audit_service
    app.state.policy_service = policy_service
    app.state.governor_service = governor_service
    app.state.governor_worker = governor_worker
    app.state.governor_scheduler = governor_scheduler
    app.state.evaluation_service = evaluation_service
    app.state.metrics_exporter = BackendMetricsExporter(session_factory=session_factory)

    db_ok, db_error = await anyio.to_thread.run_sync(check_database_connectivity, db_engine)
    if db_ok:
        logger.info(
            "application_startup status=ready app=%s version=%s env=%s",
            settings.app_name,
            settings.app_version,
            settings.app_env,
        )
    else:
        logger.warning(
            "application_startup status=degraded reason=%s app=%s version=%s",
            db_error,
            settings.app_name,
            settings.app_version,
        )

    try:
        yield
    finally:
        governor_scheduler.shutdown()
        incident_scheduler.shutdown()
        for client in (
            prometheus_client,
            loki_client,
            tempo_client,
            grafana_client,
            collector_client,
        ):
            await client.aclose()
        cache.clear()
        await anyio.to_thread.run_sync(dispose_db_engine, db_engine)
        logger.info("application_shutdown status=complete app=%s", settings.app_name)
