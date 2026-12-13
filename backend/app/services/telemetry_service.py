"""Application-facing telemetry query service with time-window validation and caching."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.cache import BoundedTTLCache
from app.core.config import Settings
from app.core.exceptions import InvalidQueryError
from app.integrations.collector_client import CollectorClient
from app.integrations.grafana_client import GrafanaClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient, build_selector
from app.integrations.tempo_client import TempoClient
from app.schemas.telemetry import (
    CollectorStatsResponse,
    LogsQueryResponse,
    LogSummaryResponse,
    MetricLabelsResponse,
    MetricMetadataResponse,
    MetricSeriesListResponse,
    MetricsQueryResponse,
    QueryWindowMetadata,
    TelemetrySourcesResponse,
    TelemetrySourceStatus,
    TraceDetailResponse,
    TracesSearchResponse,
)

WINDOW_PRESETS = {
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}


def resolve_time_window(
    *,
    window: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    step_seconds: int | None = None,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[datetime, datetime, int]:
    """Validate and resolve a consistent UTC (start, end, step_seconds) window."""
    ref_now = now or datetime.now(UTC)
    if start is not None or end is not None:
        if start is None or end is None:
            raise InvalidQueryError(
                "time_window", "Both 'start' and 'end' must be provided together."
            )
        s_utc = start.replace(tzinfo=UTC) if start.tzinfo is None else start.astimezone(UTC)
        e_utc = end.replace(tzinfo=UTC) if end.tzinfo is None else end.astimezone(UTC)
    else:
        preset = window or "15m"
        delta = WINDOW_PRESETS.get(preset)
        if delta is None:
            raise InvalidQueryError(
                "time_window",
                f"Unsupported window preset {preset!r}. Choose from {sorted(WINDOW_PRESETS)}.",
            )
        e_utc = ref_now
        s_utc = ref_now - delta

    if s_utc >= e_utc:
        raise InvalidQueryError("time_window", "'start' timestamp must precede 'end' timestamp.")

    max_delta = timedelta(hours=settings.max_query_range_hours)
    if (e_utc - s_utc) > max_delta:
        raise InvalidQueryError(
            "time_window",
            f"Requested time range exceeds maximum allowed ({settings.max_query_range_hours}h).",
        )

    step = step_seconds or settings.default_query_step_seconds
    if step < 1 or step > 3600:
        raise InvalidQueryError("time_window", "step_seconds must be between 1 and 3600.")
    return s_utc, e_utc, step


class TelemetryService:
    """Coordinates read-only metric, log, trace, collector, and source queries."""

    def __init__(
        self,
        *,
        settings: Settings,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
        grafana: GrafanaClient,
        collector: CollectorClient,
        cache: BoundedTTLCache[Any],
    ) -> None:
        self._settings = settings
        self._prometheus = prometheus
        self._loki = loki
        self._tempo = tempo
        self._grafana = grafana
        self._collector = collector
        self._cache = cache

    async def query_metrics(
        self,
        *,
        metric_name: str = "demo_http_requests_total",
        service_name: str | None = None,
        service_namespace: str | None = None,
        start: datetime,
        end: datetime,
        step_seconds: int,
        range_query: bool = False,
    ) -> MetricsQueryResponse:
        labels: dict[str, str] = {}
        if service_namespace:
            labels["service_namespace"] = service_namespace
        if service_name:
            labels["service_name"] = service_name
        sel = build_selector(metric_name, labels or None)

        if range_query:
            res = await self._prometheus.query_range(
                sel,
                start=start,
                end=end,
                step_seconds=step_seconds,
                max_series=self._settings.max_metric_series,
            )
        else:
            res = await self._prometheus.query_instant(
                sel,
                eval_time=end,
                max_series=self._settings.max_metric_series,
            )

        series = res.get("series", [])
        return MetricsQueryResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                step_seconds=step_seconds if range_query else None,
                source_backend="prometheus",
                result_count=len(series),
                limit=self._settings.max_metric_series,
                truncated=bool(res.get("truncated", False)),
                warnings=res.get("warnings", []),
            ),
            result_type=str(res.get("result_type", "vector")),
            series=series,
        )

    async def get_metric_metadata(
        self, *, metric_name: str | None = None, start: datetime, end: datetime
    ) -> MetricMetadataResponse:
        cache_key = f"prom_meta:{metric_name or '*'}"
        cached, is_stale, _ = self._cache.get(cache_key)
        if cached is not None and not is_stale:
            resp = MetricMetadataResponse.model_validate(cached)
            resp.metadata.cached = True
            return resp

        meta = await self._prometheus.get_metadata(metric_name)
        now_utc = datetime.now(UTC)
        resp = MetricMetadataResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=now_utc,
                source_backend="prometheus",
                result_count=len(meta),
            ),
            metrics=meta,
        )
        self._cache.set(cache_key, resp.model_dump(mode="json"), stored_at_utc=now_utc.isoformat())
        return resp

    async def get_metric_series(
        self,
        *,
        metric_name: str = "",
        service_name: str | None = None,
        service_namespace: str | None = None,
        start: datetime,
        end: datetime,
    ) -> MetricSeriesListResponse:
        labels: dict[str, str] = {}
        if service_namespace:
            labels["service_namespace"] = service_namespace
        if service_name:
            labels["service_name"] = service_name
        sel = build_selector(metric_name, labels or None)
        series, truncated = await self._prometheus.get_series(
            sel, start=start, end=end, limit=self._settings.max_metric_series
        )
        return MetricSeriesListResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                source_backend="prometheus",
                result_count=len(series),
                limit=self._settings.max_metric_series,
                truncated=truncated,
            ),
            series=series,
        )

    async def get_metric_labels(
        self,
        *,
        label_name: str | None = None,
        metric_name: str | None = None,
        start: datetime,
        end: datetime,
    ) -> MetricLabelsResponse:
        match = build_selector(metric_name) if metric_name else None
        labels = await self._prometheus.get_labels(match=match, start=start, end=end)
        values = (
            await self._prometheus.get_label_values(
                label_name,
                match=match,
                start=start,
                end=end,
                limit=self._settings.max_metric_series,
            )
            if label_name
            else None
        )
        return MetricLabelsResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                source_backend="prometheus",
                result_count=len(values) if values is not None else len(labels),
            ),
            labels=labels,
            label_values=values,
        )

    async def query_logs(
        self,
        *,
        start: datetime,
        end: datetime,
        service_namespace: str | None = None,
        service_name: str | None = None,
        severity: str | None = None,
        search_text: str | None = None,
        trace_id: str | None = None,
        limit: int | None = None,
    ) -> LogsQueryResponse:
        bounded_limit = min(limit or 50, self._settings.max_log_entries)
        res = await self._loki.query_logs(
            start=start,
            end=end,
            service_namespace=service_namespace,
            service_name=service_name,
            severity=severity,
            search_text=search_text,
            trace_id=trace_id,
            limit=bounded_limit,
        )
        records = res.get("records", [])
        return LogsQueryResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                source_backend="loki",
                result_count=len(records),
                limit=bounded_limit,
                truncated=bool(res.get("truncated", False)),
            ),
            stream_count=res.get("stream_count", 0),
            retrieved_payload_bytes=res.get("retrieved_payload_bytes", 0),
            records=records,
        )

    async def get_logs_summary(
        self,
        *,
        start: datetime,
        end: datetime,
        service_namespace: str | None = None,
        service_name: str | None = None,
    ) -> LogSummaryResponse:
        win_s = max(15, int((end - start).total_seconds()))
        by_svc_raw = await self._loki.count_logs(
            window_seconds=win_s,
            service_namespace=service_namespace,
            service_name=service_name,
            group_by=["service_name"],
            eval_time=end,
        )
        rep_raw = await self._loki.count_logs(
            window_seconds=win_s,
            service_namespace=service_namespace,
            service_name=service_name,
            search_text="demo_noise_repetitive_log",
            eval_time=end,
        )
        by_service: dict[str, float] = {}
        total = 0.0
        for item in by_svc_raw:
            sname = item.get("metric", {}).get("service_name", "unknown")
            val = item.get("value")
            if val is not None:
                by_service[sname] = val
                total += val
        rep_val = rep_raw[0]["value"] if rep_raw and rep_raw[0].get("value") is not None else 0.0
        return LogSummaryResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                source_backend="loki",
                result_count=len(by_service),
            ),
            total_logs=total if by_service else None,
            by_service=by_service,
            repetitive_noise_logs=rep_val,
        )

    async def search_traces(
        self,
        *,
        start: datetime,
        end: datetime,
        service_name: str | None = None,
        service_namespace: str | None = None,
        min_duration_ms: int | None = None,
        error_only: bool = False,
        limit: int | None = None,
    ) -> TracesSearchResponse:
        bounded_limit = min(limit or 20, self._settings.max_trace_results)
        res = await self._tempo.search_traces(
            start=start,
            end=end,
            service_name=service_name,
            service_namespace=service_namespace,
            min_duration_ms=min_duration_ms,
            error_only=error_only,
            limit=bounded_limit,
        )
        traces = res.get("traces", [])
        return TracesSearchResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=datetime.now(UTC),
                source_backend="tempo",
                result_count=len(traces),
                limit=bounded_limit,
                truncated=bool(res.get("truncated", False)),
            ),
            traces=traces,
        )

    async def get_trace_detail(self, trace_id: str) -> TraceDetailResponse:
        detail = await self._tempo.get_trace(trace_id)
        explore_url = (
            self._grafana.build_trace_explore_url(detail["trace_id"])
            if self._grafana.is_configured
            else None
        )
        return TraceDetailResponse(
            **detail,
            grafana_explore_url=explore_url,
        )

    async def get_collector_stats(self) -> CollectorStatsResponse:
        stats = await self._collector.get_operational_stats()
        return CollectorStatsResponse(**stats, queried_at=datetime.now(UTC))

    async def get_sources_status(self) -> TelemetrySourcesResponse:
        now_utc = datetime.now(UTC)
        checks = await asyncio.gather(
            self._prometheus.check_health(),
            self._loki.check_health(),
            self._tempo.check_health(),
            self._grafana.check_health(),
            self._collector.check_health(),
        )
        names = ["prometheus", "loki", "tempo", "grafana", "otel_collector"]
        sources: list[TelemetrySourceStatus] = []
        for name, (ok, dur, err) in zip(names, checks, strict=True):
            sources.append(
                TelemetrySourceStatus(
                    name=name,
                    status="healthy" if ok else "unavailable",
                    duration_ms=dur,
                    detail=err,
                    checked_at=now_utc,
                )
            )
        core_ok = [
            s.status == "healthy" for s in sources if s.name in {"prometheus", "loki", "tempo"}
        ]
        if all(core_ok):
            overall = "healthy"
        elif any(core_ok):
            overall = "degraded"
        else:
            overall = "unavailable"
        return TelemetrySourcesResponse(overall_status=overall, sources=sources, checked_at=now_utc)
