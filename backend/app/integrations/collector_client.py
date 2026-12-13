"""Asynchronous OpenTelemetry Collector health and operational metrics client."""

from typing import Any

from app.integrations.base_client import BaseIntegrationClient
from app.integrations.prometheus_client import PrometheusClient


class CollectorClient(BaseIntegrationClient):
    """Read-only client inspecting Collector health and Prometheus-scraped internal metrics."""

    def __init__(
        self,
        *,
        health_url: str,
        prometheus_client: PrometheusClient,
        **kwargs: Any,
    ) -> None:
        super().__init__(backend_name="otel_collector", base_url=health_url, **kwargs)
        self._prometheus = prometheus_client

    async def check_health(self) -> tuple[bool, float, str | None]:
        """Check Collector availability via health_check extension (port 13133)."""
        try:
            payload, dur = await self.get_json("/")
            ok = isinstance(payload, dict) and payload.get("status") == "Server available"
            return ok, dur, None if ok else "Collector health extension reported unavailable."
        except Exception as exc:
            return False, 0.0, getattr(exc, "message", "Collector health check failed.")

    async def get_operational_stats(self) -> dict[str, Any]:
        """Query actual Collector 0.159.0 operational metrics via Prometheus."""
        healthy, health_dur, health_err = await self.check_health()

        job_filter = 'job="otel-collector-internal"'
        metric_queries = {
            "accepted_spans": f"sum(otelcol_receiver_accepted_spans{{{job_filter}}})",
            "accepted_metric_points": (
                f"sum(otelcol_receiver_accepted_metric_points{{{job_filter}}})"
            ),
            "accepted_log_records": f"sum(otelcol_receiver_accepted_log_records{{{job_filter}}})",
            "exported_spans": f"sum(otelcol_exporter_sent_spans{{{job_filter}}})",
            "exported_metric_points": f"sum(otelcol_exporter_sent_metric_points{{{job_filter}}})",
            "exported_log_records": f"sum(otelcol_exporter_sent_log_records{{{job_filter}}})",
            "refused_spans": f"sum(otelcol_receiver_refused_spans{{{job_filter}}})",
            "refused_metric_points": f"sum(otelcol_receiver_refused_metric_points{{{job_filter}}})",
            "refused_log_records": f"sum(otelcol_receiver_refused_log_records{{{job_filter}}})",
            "failed_spans": f"sum(otelcol_receiver_failed_spans{{{job_filter}}})",
            "failed_metric_points": f"sum(otelcol_receiver_failed_metric_points{{{job_filter}}})",
            "failed_log_records": f"sum(otelcol_receiver_failed_log_records{{{job_filter}}})",
            "exporter_queue_size": f"sum(otelcol_exporter_queue_size{{{job_filter}}})",
            "exporter_queue_capacity": f"sum(otelcol_exporter_queue_capacity{{{job_filter}}})",
            "exporter_send_failed_spans": (
                f"sum(otelcol_exporter_send_failed_spans{{{job_filter}}})"
            ),
        }

        values: dict[str, float | None] = {}
        warnings: list[str] = []
        scrape_targets: list[dict[str, Any]] = []

        try:
            targets = await self._prometheus.get_targets()
            for t in targets:
                job = t.get("labels", {}).get("job", "")
                if "otel-collector" in job:
                    scrape_targets.append(
                        {
                            "job": job,
                            "health": t.get("health"),
                            "scrape_url": t.get("scrapeUrl"),
                        }
                    )

            for key, expr in metric_queries.items():
                res = await self._prometheus.query_instant(expr)
                series = res.get("series", [])
                values[key] = series[0]["samples"][0]["value"] if series else None

            if values.get("exporter_send_failed_spans") is None:
                warnings.append(
                    "otelcol_exporter_send_failed_spans is not emitted "
                    "until an export failure occurs."
                )
        except Exception as exc:
            err_detail = getattr(exc, "message", type(exc).__name__)
            warnings.append(
                f"Collector operational metrics unavailable via Prometheus: {err_detail}"
            )
            for key in metric_queries:
                values.setdefault(key, None)

        return {
            "healthy": healthy,
            "health_check_duration_ms": health_dur,
            "health_detail": health_err,
            "scrape_targets": scrape_targets,
            "metrics": values,
            "warnings": warnings,
        }
