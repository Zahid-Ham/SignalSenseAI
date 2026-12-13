"""REST API endpoints for the Before-and-After Evaluation Engine (Command 15)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_evaluation_service
from app.schemas.evaluation import CreateEvaluationRequest, EvaluationDetailResponse
from app.services.evaluation_service import EvaluationService

router = APIRouter(prefix="/evaluations", tags=["evaluations"])
EvalDep = Annotated[EvaluationService, Depends(get_evaluation_service)]


@router.get("")
def list_evaluations(
    service: EvalDep,
    experiment_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    scenario_name: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return service.list_evaluations(
        experiment_type=experiment_type,
        status=status_filter,
        scenario_name=scenario_name,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=EvaluationDetailResponse, status_code=status.HTTP_201_CREATED)
def create_evaluation(
    payload: CreateEvaluationRequest,
    service: EvalDep,
) -> dict[str, Any]:
    return service.create_evaluation(
        name=payload.name,
        description=payload.description,
        experiment_type=payload.experiment_type,
        scenario_name=payload.scenario_name,
        seed=payload.seed,
        policy_id=payload.policy_id,
    )


@router.get("/summary")
def get_evaluation_summary(service: EvalDep) -> dict[str, Any]:
    return service.get_summary()


@router.get("/{evaluation_id}", response_model=EvaluationDetailResponse)
def get_evaluation(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        return service.get_evaluation(evaluation_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/comparison")
def get_evaluation_comparison(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        return {
            "evaluation_id": evaluation_id,
            "comparability": ev["comparability"],
            "comparison": ev["comparison"],
        }
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/retention")
def get_evaluation_retention(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        return {"evaluation_id": evaluation_id, "retention": ev["retention"]}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/costs")
def get_evaluation_costs(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        return {"evaluation_id": evaluation_id, "financial": ev["financial"]}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/performance")
def get_evaluation_performance(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        return {"evaluation_id": evaluation_id, "overhead": ev["overhead"]}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/timeline")
def get_evaluation_timeline(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        return {"evaluation_id": evaluation_id, "governor": ev["governor"]}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/report")
def get_evaluation_report(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        md_path = (ev.get("report_paths") or {}).get("markdown_report_path")
        md_content = (
            Path(md_path).read_text(encoding="utf-8")
            if md_path and Path(md_path).exists()
            else None
        )
        return {
            "evaluation_id": evaluation_id,
            "report_paths": ev["report_paths"],
            "markdown": md_content,
        }
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/{evaluation_id}/export")
def export_evaluation(
    evaluation_id: str,
    service: EvalDep,
    fmt: str = Query(default="json", pattern="^(json|csv|markdown)$"),
) -> dict[str, Any]:
    try:
        ev = service.get_evaluation(evaluation_id)
        paths = ev.get("report_paths") or {}
        key = {
            "json": "json_report_path",
            "csv": "csv_export_path",
            "markdown": "markdown_report_path",
        }[fmt]
        target = paths.get(key)
        content = (
            Path(target).read_text(encoding="utf-8") if target and Path(target).exists() else None
        )
        parsed = json.loads(content) if (fmt == "json" and content) else content
        return {"evaluation_id": evaluation_id, "format": fmt, "path": target, "data": parsed}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("/{evaluation_id}/cancel", response_model=EvaluationDetailResponse)
def cancel_evaluation(evaluation_id: str, service: EvalDep) -> dict[str, Any]:
    try:
        return service.cancel_evaluation(evaluation_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
