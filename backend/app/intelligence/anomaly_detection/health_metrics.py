"""Prometheus & Collector service-health telemetry collector (sampling-independent)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from app.integrations.collector_client import CollectorClient
from app.integrations.prometheus_client import PrometheusClient, build_selector
from app.intelligence.anomaly_detection.models import ServiceHealthObservation
from app.intelligence.anomaly_detection.thresholds import IncidentDetectionThresholds
from app.services.inventory_service import is_valid_service_name


class HealthMetricsCollector:
    """Queries Prometheus request, error, business-decline, and histogram metrics."""

    def __init__(
        self,
        *,
        prometheus: PrometheusClient,
        collector: CollectorClient | None = None,
        thresholds: IncidentDetectionThresholds,
    ) -> None:
        self._prometheus = prometheus
        self._collector = collector
        self._t = thresholds

    async def collect(
        self,
        *,
        start: datetime,
        end: datetime,
        service_namespace: str | None = None,
        service_names: list[str] | None = None,
    ) -> tuple[list[ServiceHealthObservation], bool, list[str]]:
        """Collect per-service health observations; returns (observations, prom_ok, warnings)."""
        window_secs = max(30, int((end - start).total_seconds()))
        ns_arg = None if service_namespace in {None, "*"} else service_namespace
        labels = {"service_namespace": ns_arg} if ns_arg else None
        sel = build_selector("", labels) if labels else ""

        by_svc = "sum by (service_namespace, service_name)"
        by_le = "sum by (service_namespace, service_name, le)"
        dur_bucket = "demo_http_request_duration_ms_milliseconds_bucket"
        dur_cnt = "demo_http_request_duration_ms_milliseconds_count"

        q_req_cnt = f"{by_svc} (increase(demo_http_requests_total{sel}[{window_secs}s]))"
        q_req_rate = f"{by_svc} (rate(demo_http_requests_total{sel}[{window_secs}s]))"
        q_err_cnt = f"{by_svc} (increase(demo_http_technical_errors_total{sel}[{window_secs}s]))"
        q_dec_cnt = f"{by_svc} (increase(demo_payments_declined_total{sel}[{window_secs}s]))"
        q_hist_cnt = f"{by_svc} (increase({dur_cnt}{sel}[{window_secs}s]))"
        q_p50 = f"histogram_quantile(0.50, {by_le} (rate({dur_bucket}{sel}[{window_secs}s])))"
        q_p95 = f"histogram_quantile(0.95, {by_le} (rate({dur_bucket}{sel}[{window_secs}s])))"
        q_p99 = f"histogram_quantile(0.99, {by_le} (rate({dur_bucket}{sel}[{window_secs}s])))"

        tasks = [
            self._prometheus.query_instant(q_req_cnt, eval_time=end),
            self._prometheus.query_instant(q_req_rate, eval_time=end),
            self._prometheus.query_instant(q_err_cnt, eval_time=end),
            self._prometheus.query_instant(q_dec_cnt, eval_time=end),
            self._prometheus.query_instant(q_hist_cnt, eval_time=end),
            self._prometheus.query_instant(q_p50, eval_time=end),
            self._prometheus.query_instant(q_p95, eval_time=end),
            self._prometheus.query_instant(q_p99, eval_time=end),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        warnings: list[str] = []
        if all(isinstance(r, Exception) for r in results):
            err_msg = getattr(results[0], "message", type(results[0]).__name__)
            return [], False, [f"Prometheus health queries unavailable: {err_msg}"]

        collector_degraded = False
        if self._collector is not None:
            try:
                col_stats = await self._collector.get_operational_stats()
                if not col_stats.get("healthy", True):
                    collector_degraded = True
                    warnings.append("OpenTelemetry Collector health endpoint reported unhealthy.")
                refused = col_stats.get("refused_metric_points") or 0.0
                if refused > 0:
                    collector_degraded = True
                    warnings.append(f"Collector refused {refused} metric points.")
            except Exception:
                warnings.append("Collector operational status unavailable during health check.")

        def _extract(res: Any) -> dict[tuple[str, str], tuple[float, float | None]]:
            out: dict[tuple[str, str], tuple[float, float | None]] = {}
            if isinstance(res, Exception):
                return out
            for item in res.get("series", []):
                m = item.get("metric", {})
                sname = m.get("service_name")
                if not is_valid_service_name(sname):
                    continue
                sns = m.get("service_namespace", ns_arg or "default")
                sample = item.get("samples", [{}])[0]
                val = sample.get("value")
                ts_raw = sample.get("timestamp")
                ts_epoch = ts_raw.timestamp() if hasattr(ts_raw, "timestamp") else None
                if val is not None:
                    out[(sns, str(sname))] = (float(val), ts_epoch)
            return out

        req_cnt_map = _extract(results[0])
        req_rate_map = _extract(results[1])
        err_cnt_map = _extract(results[2])
        dec_cnt_map = _extract(results[3])
        hist_cnt_map = _extract(results[4])
        p50_map = _extract(results[5])
        p95_map = _extract(results[6])
        p99_map = _extract(results[7])

        allowed_svcs = set(service_names) if service_names else None
        all_keys = sorted(set(req_cnt_map) | set(req_rate_map) | set(hist_cnt_map))
        if allowed_svcs is not None:
            all_keys = [k for k in all_keys if k[1] in allowed_svcs]
        all_keys = all_keys[: self._t.max_monitored_services]

        observations: list[ServiceHealthObservation] = []
        end_epoch = end.timestamp()
        for sns, sname in all_keys:
            sid = f"{sns}/{sname}"
            rc_entry = req_cnt_map.get((sns, sname))
            rr_entry = req_rate_map.get((sns, sname))
            ec_entry = err_cnt_map.get((sns, sname))
            dc_entry = dec_cnt_map.get((sns, sname))
            hc_entry = hist_cnt_map.get((sns, sname))
            p50_entry = p50_map.get((sns, sname))
            p95_entry = p95_map.get((sns, sname))
            p99_entry = p99_map.get((sns, sname))

            req_cnt = max(0.0, rc_entry[0]) if rc_entry else None
            req_rate = max(0.0, rr_entry[0]) if rr_entry else None
            err_cnt = max(0.0, ec_entry[0]) if ec_entry else (0.0 if req_cnt is not None else None)
            dec_cnt = max(0.0, dc_entry[0]) if dc_entry else None
            hist_cnt = max(0.0, hc_entry[0]) if hc_entry else None

            err_rate: float | None = None
            if req_cnt is not None and req_cnt > 0 and err_cnt is not None:
                err_rate = min(1.0, err_cnt / req_cnt)

            dec_rate: float | None = None
            if req_cnt is not None and req_cnt > 0 and dec_cnt is not None:
                dec_rate = min(1.0, dec_cnt / req_cnt)

            p50 = p50_entry[0] if p50_entry and (hist_cnt or 0) > 0 else None
            p95 = p95_entry[0] if p95_entry and (hist_cnt or 0) > 0 else None
            p99 = p99_entry[0] if p99_entry and (hist_cnt or 0) > 0 else None

            sample_ts = (rc_entry or rr_entry or hc_entry or (0.0, None))[1]
            freshness = max(0.0, round(end_epoch - sample_ts, 2)) if sample_ts else None

            svc_warnings: list[str] = []
            if req_cnt is None:
                completeness = "unavailable"
                conf = "low"
                svc_warnings.append("Request counter unavailable.")
            elif req_cnt < self._t.min_request_count:
                completeness = "insufficient"
                conf = "low"
                svc_warnings.append(
                    f"Request count ({req_cnt:.1f}) below min_request_count "
                    f"({self._t.min_request_count})."
                )
            elif p95 is None:
                completeness = "partial"
                conf = "medium"
                svc_warnings.append("Histogram latency P95 unavailable.")
            else:
                completeness = "complete"
                conf = "medium" if collector_degraded else "high"

            observations.append(
                ServiceHealthObservation(
                    service_id=sid,
                    service_name=sname,
                    service_namespace=sns,
                    window_start=start,
                    window_end=end,
                    observed_at=end,
                    request_count=round(req_cnt, 3) if req_cnt is not None else None,
                    request_rate=round(req_rate, 6) if req_rate is not None else None,
                    technical_failure_count=round(err_cnt, 3) if err_cnt is not None else None,
                    technical_error_rate=round(err_rate, 6) if err_rate is not None else None,
                    business_decline_count=round(dec_cnt, 3) if dec_cnt is not None else None,
                    business_decline_rate=round(dec_rate, 6) if dec_rate is not None else None,
                    p50_latency_ms=round(p50, 3) if p50 is not None else None,
                    p95_latency_ms=round(p95, 3) if p95 is not None else None,
                    p99_latency_ms=round(p99, 3) if p99 is not None else None,
                    histogram_observations=round(hist_cnt, 3) if hist_cnt is not None else None,
                    data_freshness_seconds=freshness,
                    completeness=completeness,  # type: ignore[arg-type]
                    confidence=conf,  # type: ignore[arg-type]
                    collector_degraded=collector_degraded,
                    warnings=svc_warnings,
                )
            )

        return observations, True, warnings
