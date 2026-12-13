"""Conservative health-state aggregation consuming Command 11 GovernorHealthContract."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.intelligence.anomaly_detection.models import GovernorHealthContract


class GovernorHealthAssessment(BaseModel):
    """Aggregated health and freshness status for governor decision-making."""

    aggregated_state: str  # healthy | degraded | incident | recovering | unknown
    active_incident_count: int = 0
    critical_incident_count: int = 0
    affected_services: list[str] = Field(default_factory=list)
    health_evaluation_id: str | None = None
    evaluated_at: datetime | None = None
    freshness_seconds: float | None = None
    is_stale: bool = False
    recovery_in_progress: bool = False
    reasons: list[str] = Field(default_factory=list)


def assess_governor_health(
    *,
    contract: GovernorHealthContract | None,
    health_evaluation_id: str | None,
    evaluated_at: datetime | None,
    now: datetime,
    max_health_age_seconds: int = 600,
) -> GovernorHealthAssessment:
    """Conservatively aggregate service health; missing/stale data is always 'unknown'."""
    if contract is None or evaluated_at is None:
        return GovernorHealthAssessment(
            aggregated_state="unknown",
            health_evaluation_id=health_evaluation_id,
            evaluated_at=evaluated_at,
            is_stale=True,
            reasons=["No recent service health evaluation available; treating health as unknown."],
        )

    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    ev_utc = (
        evaluated_at.replace(tzinfo=UTC)
        if evaluated_at.tzinfo is None
        else evaluated_at.astimezone(UTC)
    )
    age_sec = round(max(0.0, (now_utc - ev_utc).total_seconds()), 2)
    is_stale = age_sec > max_health_age_seconds
    if is_stale:
        return GovernorHealthAssessment(
            aggregated_state="unknown",
            active_incident_count=contract.active_incident_count,
            critical_incident_count=contract.critical_incident_count,
            affected_services=list(contract.affected_services),
            health_evaluation_id=health_evaluation_id,
            evaluated_at=ev_utc,
            freshness_seconds=age_sec,
            is_stale=True,
            reasons=[
                f"Health observation is stale ({age_sec:.0f}s > {max_health_age_seconds}s); "
                "cannot assume healthy."
            ],
        )

    states = list(contract.service_health_states.values())
    if (
        contract.global_health_state == "incident"
        or contract.active_incident_count > 0
        or "incident" in states
    ):
        agg = "incident"
        reasons = [
            f"Active incidents ({contract.active_incident_count}) detected across "
            f"{contract.affected_services or ['monitored services']}."
        ]
    elif contract.global_health_state == "degraded" or "degraded" in states:
        agg = "degraded"
        reasons = ["One or more services are in degraded health state."]
    elif (
        contract.global_health_state == "recovering"
        or contract.recovery_in_progress
        or "recovering" in states
    ):
        agg = "recovering"
        reasons = ["Sustained recovery in progress; diagnostic visibility must be maintained."]
    elif (
        not states
        or contract.global_health_state in {"unknown", "initialising"}
        or any(s in {"unknown", "initialising"} for s in states)
    ):
        agg = "unknown"
        reasons = ["One or more services have unknown or initialising health."]
    else:
        agg = "healthy"
        reasons = ["All monitored services are healthy within freshness bounds."]

    return GovernorHealthAssessment(
        aggregated_state=agg,
        active_incident_count=contract.active_incident_count,
        critical_incident_count=contract.critical_incident_count,
        affected_services=list(contract.affected_services),
        health_evaluation_id=health_evaluation_id,
        evaluated_at=ev_utc,
        freshness_seconds=age_sec,
        is_stale=False,
        recovery_in_progress=agg == "recovering",
        reasons=reasons,
    )
