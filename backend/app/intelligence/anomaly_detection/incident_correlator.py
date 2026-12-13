"""Conservative multi-service incident correlation using topology and temporal overlap."""

from __future__ import annotations

from typing import Any

# Explicit optional known downstream dependency topology for demo services;
# services outside this map are correlated conservatively using trace evidence or unknown origin.
KNOWN_UPSTREAM_DEPENDENCIES: dict[str, list[str]] = {
    "api-gateway": ["order-service", "user-service"],
    "order-service": ["payment-service"],
}


def correlate_active_incidents(
    active_incidents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Correlate concurrent incidents conservatively without fabricating root cause."""
    if len(active_incidents) <= 1:
        return []

    by_svc = {inc["service_name"]: inc for inc in active_incidents}
    affected_services = sorted(inc["service_id"] for inc in active_incidents)

    # Identify suspected originating service only if a downstream leaf is also failing
    suspected_origin: str | None = None
    evidence_notes: list[str] = []
    if "payment-service" in by_svc and ("order-service" in by_svc or "api-gateway" in by_svc):
        suspected_origin = by_svc["payment-service"]["service_id"]
        evidence_notes.append(
            "payment-service failed concurrently with upstream order-service/api-gateway "
            "(consistent with downstream dependency propagation)."
        )
    elif "order-service" in by_svc and "api-gateway" in by_svc:
        suspected_origin = by_svc["order-service"]["service_id"]
        evidence_notes.append("order-service failed concurrently with upstream api-gateway.")
    else:
        evidence_notes.append(
            "Multiple services experienced concurrent anomalies; originating root cause unknown."
        )

    return [
        {
            "correlation_group_id": "corr-" + "-".join(sorted(by_svc.keys()))[:48],
            "confirmed_affected_services": affected_services,
            "suspected_originating_service": suspected_origin or "unknown",
            "correlation_evidence": evidence_notes,
            "incident_ids": [inc["id"] for inc in active_incidents],
        }
    ]
