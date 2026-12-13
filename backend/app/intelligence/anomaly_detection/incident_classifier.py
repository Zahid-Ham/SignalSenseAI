"""Explainable incident classification and deterministic fingerprinting."""

from __future__ import annotations

import hashlib
from typing import Any

from app.intelligence.anomaly_detection.models import (
    AnomalyEvidence,
    IncidentSeverity,
    ServiceHealthObservation,
)


def compute_incident_fingerprint(*, service_id: str, category: str) -> str:
    """Return a deterministic SHA-256 fingerprint for deduplicating active incidents."""
    raw = f"{service_id}|{category}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def classify_service_anomalies(
    *,
    obs: ServiceHealthObservation,
    anomalies: list[AnomalyEvidence],
) -> dict[str, Any] | None:
    """Classify technical anomalies on a service into an incident candidate, or None."""
    tech_anomalies = [a for a in anomalies if a.is_technical_incident_signal]
    if not tech_anomalies:
        return None

    has_err = any(a.metric_name == "technical_error_rate" for a in tech_anomalies)
    has_lat = any(a.metric_name == "p95_latency_ms" for a in tech_anomalies)

    if has_err and has_lat:
        category = "combined_error_and_latency_incident"
        title = f"Combined error-rate and latency degradation on {obs.service_name}"
    elif has_err:
        category = "technical_error_incident"
        title = f"Elevated technical error rate on {obs.service_name}"
    elif has_lat:
        category = "latency_degradation"
        title = f"Latency degradation on {obs.service_name}"
    else:
        category = "service_degradation"
        title = f"Service degradation on {obs.service_name}"

    sev_rank = {"informational": 0, "warning": 1, "critical": 2}
    highest_sev: IncidentSeverity = max(
        (a.severity for a in tech_anomalies), key=lambda s: sev_rank[s]
    )
    fingerprint = compute_incident_fingerprint(service_id=obs.service_id, category=category)
    summary = " ".join(a.explanation for a in tech_anomalies)

    return {
        "fingerprint": fingerprint,
        "service_id": obs.service_id,
        "service_name": obs.service_name,
        "service_namespace": obs.service_namespace,
        "category": category,
        "severity": highest_sev,
        "title": title,
        "summary": summary,
        "anomalies": tech_anomalies,
    }
