"""Operational overview API endpoint."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import get_app_settings, get_dashboard_service
from app.core.config import REPO_ROOT, Settings
from app.schemas.common import GrafanaDashboardInfo, GrafanaDashboardListResponse
from app.schemas.telemetry import OverviewResponse
from app.services.dashboard_service import DashboardService
from app.services.telemetry_service import resolve_time_window

router = APIRouter(tags=["Overview"])

_PROVISIONED_DASHBOARDS: tuple[dict[str, str], ...] = (
    {
        "uid": "signalsense-infra-overview",
        "title": "SignalSense Infrastructure Health",
        "category": "Infrastructure",
        "description": (
            "Collector pipeline throughput, buffering, memory, CPU, backend availability, "
            "and Prometheus scrape health."
        ),
        "file_name": "system-overview.json",
    },
    {
        "uid": "signalsense-telemetry-overview",
        "title": "SignalSense Telemetry Overview",
        "category": "Telemetry",
        "description": (
            "Cross-signal service request rates, technical errors, latency percentiles, "
            "Loki log volume, and Tempo trace drill-down."
        ),
        "file_name": "telemetry-overview.json",
    },
    {
        "uid": "signalsense-cost-intelligence",
        "title": "SignalSense Cost Intelligence",
        "category": "FinOps",
        "description": (
            "Estimated monthly telemetry cost, signal-level breakdown, savings opportunities, "
            "and budget utilisation."
        ),
        "file_name": "cost-intelligence.json",
    },
    {
        "uid": "signalsense-cardinality-analysis",
        "title": "SignalSense Cardinality & Waste Analysis",
        "category": "Waste Detection",
        "description": (
            "Active series cardinality, noise-metric patterns, waste findings by signal and "
            "classification, and diagnostic protection."
        ),
        "file_name": "cardinality-analysis.json",
    },
    {
        "uid": "signalsense-incident-monitoring",
        "title": "SignalSense Incident & Governor Monitoring",
        "category": "SRE & Governor",
        "description": (
            "Service health state, active incidents, budget exceptions, governor control/operating "
            "modes, and policy transition metrics."
        ),
        "file_name": "incident-monitoring.json",
    },
    {
        "uid": "signalsense-optimisation-results",
        "title": "SignalSense Optimisation Results",
        "category": "Evaluation",
        "description": (
            "Latest completed before-and-after evaluation metrics, eligible noise-log reduction, "
            "protected log retention, and trace-sampling support status."
        ),
        "file_name": "optimisation-results.json",
    },
)


@router.get(
    "/overview",
    response_model=OverviewResponse,
    summary="Operational telemetry overview",
    description="Returns live service counts, gateway metrics, log volume, and Collector stats.",
)
async def get_overview(
    dashboard: Annotated[DashboardService, Depends(get_dashboard_service)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    window: Annotated[str, Query(description="Time window preset (5m, 15m, 1h, 6h, 24h).")] = "15m",
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    namespace: Annotated[str | None, Query()] = None,
    use_cache: Annotated[bool, Query()] = True,
) -> OverviewResponse:
    start_utc, end_utc, _ = resolve_time_window(
        window=window, start=start, end=end, settings=settings
    )
    return await dashboard.get_overview(
        start=start_utc, end=end_utc, namespace=namespace, use_cache=use_cache
    )


@router.get(
    "/dashboards",
    response_model=GrafanaDashboardListResponse,
    summary="List provisioned Grafana dashboards",
    description=(
        "Returns read-only metadata and relative URLs for SignalSense AI Grafana dashboards."
    ),
)
def list_dashboards(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> GrafanaDashboardListResponse:
    dashboards_dir = REPO_ROOT / "infrastructure" / "grafana" / "dashboards"
    items = [
        GrafanaDashboardInfo(
            uid=item["uid"],
            title=item["title"],
            category=item["category"],
            description=item["description"],
            file_name=item["file_name"],
            relative_url=f"/d/{item['uid']}",
            available=(dashboards_dir / item["file_name"]).is_file(),
        )
        for item in _PROVISIONED_DASHBOARDS
    ]
    return GrafanaDashboardListResponse(
        grafana_base_url=str(settings.grafana_url).rstrip("/"),
        dashboards=items,
        total=len(items),
    )
