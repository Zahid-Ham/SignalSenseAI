"""FastAPI dependency providers for settings, database sessions, and integration services."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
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


def get_app_settings(request: Request) -> Settings:
    """Return application settings attached to app state (with fallback to cached settings)."""
    settings: Settings | None = getattr(request.app.state, "settings", None)
    return settings if settings is not None else get_settings()


def get_db_engine(request: Request) -> Engine:
    """Return the SQLAlchemy engine stored in application state."""
    return request.app.state.db_engine


def get_db_session(request: Request) -> Iterator[Session]:
    """Yield a request-scoped synchronous database session with safe rollback and close."""
    session_factory = request.app.state.session_factory
    session: Session = session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_prometheus_client(request: Request) -> PrometheusClient:
    return request.app.state.prometheus_client


def get_loki_client(request: Request) -> LokiClient:
    return request.app.state.loki_client


def get_tempo_client(request: Request) -> TempoClient:
    return request.app.state.tempo_client


def get_grafana_client(request: Request) -> GrafanaClient:
    return request.app.state.grafana_client


def get_collector_client(request: Request) -> CollectorClient:
    return request.app.state.collector_client


def get_inventory_service(request: Request) -> InventoryService:
    return request.app.state.inventory_service


def get_telemetry_service(request: Request) -> TelemetryService:
    return request.app.state.telemetry_service


def get_dashboard_service(request: Request) -> DashboardService:
    return request.app.state.dashboard_service


def get_analysis_service(request: Request) -> AnalysisService:
    return request.app.state.analysis_service


def get_cost_service(request: Request) -> CostService:
    return request.app.state.cost_service


def get_incident_service(request: Request) -> IncidentService:
    return request.app.state.incident_service


def get_recommendation_service(request: Request) -> RecommendationService:
    return request.app.state.recommendation_service


def get_policy_service(request: Request) -> PolicyService:
    return request.app.state.policy_service


def get_audit_service(request: Request) -> AuditService:
    return request.app.state.audit_service


def get_governor_service(request: Request) -> GovernorService:
    return request.app.state.governor_service


def get_evaluation_service(request: Request) -> EvaluationService:
    return request.app.state.evaluation_service
