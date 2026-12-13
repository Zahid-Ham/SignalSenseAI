"""Version 1 API router registering active endpoint modules."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    analysis,
    audit,
    costs,
    dashboard,
    evaluations,
    governor,
    health,
    incidents,
    logs,
    metrics,
    policies,
    recommendations,
    services,
    traces,
)

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(dashboard.router)
api_v1_router.include_router(incidents.services_health_router)
api_v1_router.include_router(services.router)
api_v1_router.include_router(metrics.router)
api_v1_router.include_router(logs.router)
api_v1_router.include_router(traces.router)
api_v1_router.include_router(analysis.router)
api_v1_router.include_router(costs.router)
api_v1_router.include_router(incidents.router)
api_v1_router.include_router(recommendations.router)
api_v1_router.include_router(policies.router)
api_v1_router.include_router(audit.router)
api_v1_router.include_router(governor.router)
api_v1_router.include_router(evaluations.router)
