"""REST API endpoints for explainable recommendations, reevaluation, and review."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_recommendation_service
from app.intelligence.recommendations.models import PolicyHandoffContract
from app.schemas.recommendation import (
    RecommendationDismissRequest,
    RecommendationEventResponse,
    RecommendationGenerateRequest,
    RecommendationListResponse,
    RecommendationResponse,
    RecommendationReviewRequest,
    RecommendationRunListResponse,
    RecommendationRunResponse,
    RecommendationSummaryResponse,
)
from app.services.recommendation_service import RecommendationService

router = APIRouter(prefix="/recommendations", tags=["Recommendations"])


@router.get("", response_model=RecommendationListResponse, summary="List recommendations")
async def list_recommendations(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    service_id: Annotated[str | None, Query()] = None,
    signal: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    risk: Annotated[str | None, Query()] = None,
    priority: Annotated[str | None, Query()] = None,
    review_status: Annotated[str | None, Query()] = None,
    eligibility_status: Annotated[str | None, Query()] = None,
    analysis_run_id: Annotated[str | None, Query()] = None,
    generation_run_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RecommendationListResponse:
    return await service.list_recommendations(
        service_id=service_id,
        signal_type=signal,
        category=category,
        diagnostic_risk=risk,
        priority_tier=priority,
        review_status=review_status,
        eligibility_status=eligibility_status,
        analysis_run_id=analysis_run_id,
        generation_run_id=generation_run_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/summary",
    response_model=RecommendationSummaryResponse,
    summary="Get recommendation summary",
)
async def get_recommendation_summary(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationSummaryResponse:
    return await service.get_summary()


@router.post(
    "/generate",
    response_model=RecommendationRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate explainable recommendations from persisted evidence",
)
async def generate_recommendations(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    payload: RecommendationGenerateRequest | None = None,
) -> RecommendationRunResponse:
    return await service.generate(payload)


@router.get(
    "/runs",
    response_model=RecommendationRunListResponse,
    summary="List recommendation generation runs",
)
async def list_recommendation_runs(
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RecommendationRunListResponse:
    return await service.list_runs(limit=limit, offset=offset)


@router.get(
    "/runs/{run_id}",
    response_model=RecommendationRunResponse,
    summary="Get recommendation generation run detail",
)
async def get_recommendation_run(
    run_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationRunResponse:
    return await service.get_run(run_id)


@router.get(
    "/{recommendation_id}",
    response_model=RecommendationResponse,
    summary="Get recommendation detail",
)
async def get_recommendation(
    recommendation_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationResponse:
    return await service.get_recommendation(recommendation_id)


@router.get("/{recommendation_id}/evidence", summary="Get recommendation evidence")
async def get_recommendation_evidence(
    recommendation_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> dict[str, Any]:
    return await service.get_evidence(recommendation_id)


@router.get(
    "/{recommendation_id}/history",
    response_model=list[RecommendationEventResponse],
    summary="Get recommendation audit history",
)
async def get_recommendation_history(
    recommendation_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> list[RecommendationEventResponse]:
    return await service.get_history(recommendation_id)


@router.get(
    "/{recommendation_id}/policy-handoff",
    response_model=PolicyHandoffContract,
    summary="Get read-only policy handoff contract for Command 13",
)
async def get_policy_handoff(
    recommendation_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> PolicyHandoffContract:
    return await service.get_policy_handoff(recommendation_id)


@router.post(
    "/{recommendation_id}/reevaluate",
    response_model=RecommendationResponse,
    summary="Reevaluate recommendation eligibility and freshness against current health",
)
async def reevaluate_recommendation(
    recommendation_id: str,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationResponse:
    return await service.reevaluate(recommendation_id)


@router.post(
    "/{recommendation_id}/review",
    response_model=RecommendationResponse,
    summary="Mark recommendation under human review",
)
async def review_recommendation(
    recommendation_id: str,
    payload: RecommendationReviewRequest,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationResponse:
    return await service.review(recommendation_id, payload)


@router.post(
    "/{recommendation_id}/dismiss",
    response_model=RecommendationResponse,
    summary="Dismiss recommendation with documented reason",
)
async def dismiss_recommendation(
    recommendation_id: str,
    payload: RecommendationDismissRequest,
    service: Annotated[RecommendationService, Depends(get_recommendation_service)],
) -> RecommendationResponse:
    return await service.dismiss(recommendation_id, payload)
