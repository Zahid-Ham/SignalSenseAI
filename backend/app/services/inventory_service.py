"""Telemetry-driven service discovery and inventory aggregation."""

import asyncio
from datetime import UTC, datetime
from typing import Any

from app.core.cache import BoundedTTLCache
from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient, build_selector
from app.integrations.tempo_client import TempoClient
from app.schemas.service import (
    ServiceDetailResponse,
    ServiceInventoryItem,
    ServiceInventoryResponse,
)
from app.schemas.telemetry import QueryWindowMetadata

_INVALID_SERVICE_NAMES = frozenset(
    {"", "unknown", "null", "none", "n/a", "<root span not yet received>"}
)


def is_valid_service_name(name: str | None) -> bool:
    """Return True if a discovered service identity is valid and non-placeholder."""
    if not isinstance(name, str):
        return False
    cleaned = name.strip()
    if not cleaned:
        return False
    if cleaned.lower() in _INVALID_SERVICE_NAMES:
        return False
    return not (cleaned.startswith("<") and cleaned.endswith(">"))


class InventoryService:
    """Discovers monitored services from Prometheus, Loki, and Tempo without hardcoding."""

    def __init__(
        self,
        *,
        settings: Settings,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
        cache: BoundedTTLCache[Any],
    ) -> None:
        self._settings = settings
        self._prometheus = prometheus
        self._loki = loki
        self._tempo = tempo
        self._cache = cache

    async def list_services(
        self,
        *,
        namespace: str | None = None,
        start: datetime,
        end: datetime,
        use_cache: bool = True,
    ) -> ServiceInventoryResponse:
        target_ns = namespace if namespace is not None else self._settings.default_service_namespace
        cache_key = f"inventory:{target_ns}:{int(start.timestamp())}:{int(end.timestamp())}"
        if use_cache:
            cached, is_stale, _ = self._cache.get(cache_key)
            if cached is not None and not is_stale:
                resp = ServiceInventoryResponse.model_validate(cached)
                resp.metadata.cached = True
                return resp

        window_seconds = max(15, int((end - start).total_seconds()))
        warnings: list[str] = []
        partial_data = False

        prom_task = self._discover_from_prometheus(target_ns, window_seconds, end)
        loki_task = self._discover_from_loki(target_ns, start, end, window_seconds)
        tempo_task = self._discover_from_tempo(target_ns, start, end)

        prom_res, loki_res, tempo_res = await asyncio.gather(
            prom_task, loki_task, tempo_task, return_exceptions=True
        )

        services_map: dict[str, ServiceInventoryItem] = {}

        def _ensure_item(ns: str, name: str) -> ServiceInventoryItem:
            sid = f"{ns}/{name}"
            if sid not in services_map:
                services_map[sid] = ServiceInventoryItem(
                    service_id=sid, service_name=name, service_namespace=ns
                )
            return services_map[sid]

        if isinstance(prom_res, Exception):
            partial_data = True
            err_detail = getattr(prom_res, "message", type(prom_res).__name__)
            warnings.append(f"Prometheus discovery unavailable: {err_detail}")
        else:
            for (ns, name), metrics_data in prom_res.items():
                item = _ensure_item(ns, name)
                item.metrics_available = True
                item.discovery_sources.append("prometheus")
                item.request_rate = metrics_data.get("request_rate")
                item.technical_error_rate = metrics_data.get("technical_error_rate")
                item.mean_latency_ms = metrics_data.get("mean_latency_ms")
                item.p95_latency_ms = metrics_data.get("p95_latency_ms")
                item.metric_series_count = metrics_data.get("series_count")

        if isinstance(loki_res, Exception):
            partial_data = True
            err_detail = getattr(loki_res, "message", type(loki_res).__name__)
            warnings.append(f"Loki discovery unavailable: {err_detail}")
        else:
            for (ns, name), log_cnt in loki_res.items():
                item = _ensure_item(ns, name)
                item.logs_available = True
                if "loki" not in item.discovery_sources:
                    item.discovery_sources.append("loki")
                item.log_count_window = log_cnt

        if isinstance(tempo_res, Exception):
            partial_data = True
            err_detail = getattr(tempo_res, "message", type(tempo_res).__name__)
            warnings.append(f"Tempo discovery unavailable: {err_detail}")
        else:
            tempo_counts, tempo_warnings = tempo_res
            warnings.extend(tempo_warnings)
            for (ns, name), trace_cnt in tempo_counts.items():
                item = _ensure_item(ns, name)
                item.traces_available = True
                if "tempo" not in item.discovery_sources:
                    item.discovery_sources.append("tempo")
                item.recent_trace_count = trace_cnt

        items = sorted(services_map.values(), key=lambda s: s.service_id)
        now_utc = datetime.now(UTC)
        response = ServiceInventoryResponse(
            metadata=QueryWindowMetadata(
                start=start,
                end=end,
                queried_at=now_utc,
                source_backend="multi",
                result_count=len(items),
                warnings=warnings,
            ),
            partial_data=partial_data,
            services=items,
        )
        if not partial_data:
            self._cache.set(
                cache_key, response.model_dump(mode="json"), stored_at_utc=now_utc.isoformat()
            )
        return response

    async def get_service_detail(
        self, *, service_id: str, start: datetime, end: datetime
    ) -> ServiceDetailResponse:
        ns_filter = "*" if "/" in service_id else None
        inventory = await self.list_services(namespace=ns_filter, start=start, end=end)
        match = next(
            (
                s
                for s in inventory.services
                if s.service_id == service_id or s.service_name == service_id
            ),
            None,
        )
        if match is None:
            raise NotFoundError(f"Service '{service_id}' was not observed in active telemetry.")
        return ServiceDetailResponse(
            metadata=inventory.metadata,
            partial_data=inventory.partial_data,
            service=match,
            queried_at=datetime.now(UTC),
        )

    async def _discover_from_prometheus(
        self, namespace: str, window_seconds: int, eval_time: datetime
    ) -> dict[tuple[str, str], dict[str, Any]]:
        labels = {"service_namespace": namespace} if namespace and namespace != "*" else None
        rate_res = await self._prometheus.get_counter_rate(
            "demo_http_requests_total",
            labels=labels,
            window_seconds=window_seconds,
            group_by=["service_namespace", "service_name"],
            eval_time=eval_time,
        )
        err_res = await self._prometheus.get_counter_rate(
            "demo_http_technical_errors_total",
            labels=labels,
            window_seconds=window_seconds,
            group_by=["service_namespace", "service_name"],
            eval_time=eval_time,
        )
        p95_res = await self._prometheus.get_histogram_quantile_ms(
            "demo_http_request_duration_ms_milliseconds_bucket",
            0.95,
            labels=labels,
            window_seconds=window_seconds,
            group_by=["service_namespace", "service_name"],
            eval_time=eval_time,
        )

        match_sel = build_selector("", labels) if labels else '{service_name!=""}'
        series_list, _ = await self._prometheus.get_series(
            match_sel, limit=self._settings.max_metric_series
        )

        discovered: dict[tuple[str, str], dict[str, Any]] = {}
        for s in series_list:
            sname = s.get("service_name")
            if not is_valid_service_name(sname):
                continue
            sns = s.get("service_namespace", "default")
            entry = discovered.setdefault((sns, sname), {"series_count": 0})
            entry["series_count"] += 1

        for item in rate_res.get("series", []):
            m = item.get("metric", {})
            if "service_name" in m:
                key = (m.get("service_namespace", "default"), m["service_name"])
                discovered.setdefault(key, {})["request_rate"] = item["samples"][0]["value"]

        for item in err_res.get("series", []):
            m = item.get("metric", {})
            if "service_name" in m:
                key = (m.get("service_namespace", "default"), m["service_name"])
                discovered.setdefault(key, {})["technical_error_rate"] = item["samples"][0]["value"]

        for item in p95_res.get("series", []):
            m = item.get("metric", {})
            if "service_name" in m:
                key = (m.get("service_namespace", "default"), m["service_name"])
                discovered.setdefault(key, {})["p95_latency_ms"] = item["samples"][0]["value"]

        return discovered

    async def _discover_from_loki(
        self, namespace: str, start: datetime, end: datetime, window_seconds: int
    ) -> dict[tuple[str, str], float]:
        ns_arg = None if namespace == "*" else namespace
        counts = await self._loki.count_logs(
            window_seconds=window_seconds,
            service_namespace=ns_arg,
            group_by=["service_namespace", "service_name"],
            eval_time=end,
        )
        out: dict[tuple[str, str], float] = {}
        for item in counts:
            m = item.get("metric", {})
            sname = m.get("service_name")
            val = item.get("value")
            if is_valid_service_name(sname) and val is not None:
                out[(m.get("service_namespace", ns_arg or "default"), sname)] = val
        if not out:
            names = await self._loki.get_label_values("service_name", start=start, end=end)
            for n in names:
                if is_valid_service_name(n):
                    out[(ns_arg or "default", n)] = 0.0
        return out

    async def _discover_from_tempo(
        self, namespace: str, start: datetime, end: datetime
    ) -> tuple[dict[tuple[str, str], int], list[str]]:
        ns_arg = None if namespace == "*" else namespace
        search = await self._tempo.search_traces(
            start=start,
            end=end,
            service_namespace=ns_arg,
            limit=self._settings.max_trace_results,
        )
        counts: dict[tuple[str, str], int] = {}
        invalid_names: set[str] = set()
        invalid_count = 0
        for tr in search.get("traces", []):
            root_svc = tr.get("root_service")
            if is_valid_service_name(root_svc):
                key = (ns_arg or "default", str(root_svc).strip())
                counts[key] = counts.get(key, 0) + 1
            elif root_svc is not None and str(root_svc).strip():
                invalid_count += 1
                invalid_names.add(str(root_svc).strip())

        tag_vals = await self._tempo.get_tag_values("resource.service.name")
        for sname in tag_vals:
            if is_valid_service_name(sname):
                counts.setdefault((ns_arg or "default", sname.strip()), 0)

        tempo_warnings: list[str] = []
        if invalid_count > 0:
            joined = ", ".join(sorted(invalid_names))
            tempo_warnings.append(
                f"Tempo returned {invalid_count} trace(s) with incomplete or placeholder "
                f"root service identity ({joined}); excluded from canonical service inventory."
            )
        return counts, tempo_warnings
