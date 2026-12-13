"""Post-deployment and post-rollback Collector & telemetry verification (Command 13)."""

from __future__ import annotations

import time
from typing import Any

import httpx


def verify_collector_and_backends(
    *,
    collector_health_url: str = "http://127.0.0.1:13133",
    prometheus_url: str = "http://127.0.0.1:9090",
    loki_url: str = "http://127.0.0.1:3100",
    tempo_url: str = "http://127.0.0.1:3200",
    timeout_seconds: float = 20.0,
) -> tuple[bool, dict[str, Any]]:
    """Poll Collector health, Prometheus scrape targets, Loki, and Tempo readiness."""
    deadline = time.monotonic() + timeout_seconds
    details: dict[str, Any] = {
        "collector_healthy": False,
        "prometheus_ready": False,
        "loki_ready": False,
        "tempo_ready": False,
        "collector_targets_up": False,
        "operational_metrics_present": False,
        "errors": [],
    }
    with httpx.Client(timeout=3.0) as client:
        while time.monotonic() < deadline:
            try:
                c_resp = client.get(f"{collector_health_url}/")
                details["collector_healthy"] = c_resp.status_code == 200
            except Exception:
                details["collector_healthy"] = False

            try:
                p_resp = client.get(f"{prometheus_url}/-/ready")
                details["prometheus_ready"] = p_resp.status_code == 200
                t_resp = client.get(f"{prometheus_url}/api/v1/targets")
                if t_resp.status_code == 200:
                    active = (t_resp.json().get("data") or {}).get("activeTargets") or []
                    up_jobs = {
                        (t.get("labels") or {}).get("job")
                        for t in active
                        if t.get("health") == "up"
                    }
                    details["collector_targets_up"] = (
                        "otel-collector-internal" in up_jobs
                        and "otel-collector-exported" in up_jobs
                    )
                m_resp = client.get(
                    f"{prometheus_url}/api/v1/query",
                    params={"query": "otelcol_receiver_accepted_metric_points_total"},
                )
                if m_resp.status_code == 200:
                    res = (m_resp.json().get("data") or {}).get("result") or []
                    details["operational_metrics_present"] = len(res) > 0
            except Exception:
                pass

            try:
                l_resp = client.get(f"{loki_url}/ready")
                details["loki_ready"] = l_resp.status_code == 200
            except Exception:
                details["loki_ready"] = False

            try:
                te_resp = client.get(f"{tempo_url}/ready")
                details["tempo_ready"] = te_resp.status_code == 200
            except Exception:
                details["tempo_ready"] = False

            if (
                details["collector_healthy"]
                and details["prometheus_ready"]
                and details["loki_ready"]
                and details["tempo_ready"]
                and details["collector_targets_up"]
            ):
                return True, details
            time.sleep(1.0)

    for key in (
        "collector_healthy",
        "prometheus_ready",
        "loki_ready",
        "tempo_ready",
        "collector_targets_up",
    ):
        if not details[key]:
            details["errors"].append(f"Post-deployment check failed: {key}=False")
    return False, details
