"""REST API endpoints for pricing configuration, cost intelligence, and what-if simulations."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import get_cost_service
from app.schemas.cost import (
    CostEstimateCreateRequest,
    CostSnapshotListResponse,
    CostSnapshotResponse,
    PricingProfileListResponse,
    PricingProfileResponse,
    PricingProfileUpdateRequest,
    SavingsEstimateResponse,
    WhatIfSimulationRequest,
    WhatIfSimulationResponse,
)
from app.services.cost_service import CostService

router = APIRouter(tags=["Cost Intelligence & Pricing"])


@router.get("/pricing", response_model=PricingProfileResponse, summary="Get active pricing profile")
async def get_active_pricing(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> PricingProfileResponse:
    return await cost_service.get_active_pricing()


@router.put(
    "/pricing",
    response_model=PricingProfileResponse,
    summary="Update or create active pricing profile",
)
async def update_pricing(
    payload: PricingProfileUpdateRequest,
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> PricingProfileResponse:
    return await cost_service.update_pricing(payload)


@router.get(
    "/pricing/profiles",
    response_model=PricingProfileListResponse,
    summary="List pricing profiles",
)
async def list_pricing_profiles(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> PricingProfileListResponse:
    return await cost_service.list_pricing_profiles()


@router.get(
    "/pricing/profiles/{profile_id}",
    response_model=PricingProfileResponse,
    summary="Get pricing profile detail",
)
async def get_pricing_profile(
    profile_id: str,
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> PricingProfileResponse:
    return await cost_service.get_pricing_profile(profile_id)


@router.get("/costs", response_model=CostSnapshotResponse, summary="Get latest cost snapshot")
async def get_latest_costs(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> CostSnapshotResponse:
    return await cost_service.get_latest_snapshot()


@router.get("/costs/breakdown", summary="Get latest cost breakdown by signal")
async def get_cost_breakdown(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> dict[str, Any]:
    snap = await cost_service.get_latest_snapshot()
    return {
        "cost_snapshot_id": snap.id,
        "currency": snap.currency,
        "is_illustrative": snap.is_illustrative,
        "completeness": snap.completeness,
        "monthly_total_cost": snap.monthly_total_cost,
        "signal_breakdown": snap.signal_breakdown,
    }


@router.get("/costs/services", summary="Get latest service-level cost attribution")
async def get_cost_by_services(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
    service_id: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    snap = await cost_service.get_latest_snapshot()
    attrs = snap.service_attributions
    if service_id:
        attrs = [a for a in attrs if a.get("service_id") == service_id]
    return {
        "cost_snapshot_id": snap.id,
        "currency": snap.currency,
        "unattributed_monthly_cost": snap.unattributed_monthly_cost,
        "services": attrs,
    }


@router.post(
    "/costs/estimates",
    response_model=CostSnapshotResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Compute and persist a new cost snapshot and savings estimate",
)
async def create_cost_estimate(
    payload: CostEstimateCreateRequest,
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> CostSnapshotResponse:
    return await cost_service.create_estimate(payload)


@router.get(
    "/costs/estimates",
    response_model=CostSnapshotListResponse,
    summary="List persisted cost snapshots",
)
async def list_cost_estimates(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
    pricing_profile_id: Annotated[str | None, Query()] = None,
    analysis_run_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CostSnapshotListResponse:
    return await cost_service.list_snapshots(
        pricing_profile_id=pricing_profile_id,
        analysis_run_id=analysis_run_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/costs/estimates/{estimate_id}",
    response_model=CostSnapshotResponse,
    summary="Get persisted cost snapshot detail",
)
async def get_cost_estimate(
    estimate_id: str,
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> CostSnapshotResponse:
    return await cost_service.get_snapshot(estimate_id)


@router.get(
    "/costs/savings",
    response_model=SavingsEstimateResponse,
    summary="Get latest persisted savings estimate",
)
async def get_latest_savings(
    cost_service: Annotated[CostService, Depends(get_cost_service)],
    cost_snapshot_id: Annotated[str | None, Query()] = None,
) -> SavingsEstimateResponse:
    return await cost_service.get_latest_savings(cost_snapshot_id=cost_snapshot_id)


@router.post(
    "/costs/simulate",
    response_model=WhatIfSimulationResponse,
    summary="Run a read-only hypothetical what-if savings simulation",
)
async def simulate_what_if(
    payload: WhatIfSimulationRequest,
    cost_service: Annotated[CostService, Depends(get_cost_service)],
) -> WhatIfSimulationResponse:
    return await cost_service.simulate_what_if(payload)
