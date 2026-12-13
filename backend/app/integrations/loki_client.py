"""Asynchronous Grafana Loki HTTP API integration client and LogQL safety helpers."""

import re
from datetime import UTC, datetime
from typing import Any

from app.core.exceptions import InvalidExternalResponseError, InvalidQueryError
from app.integrations.base_client import BaseIntegrationClient
from app.integrations.prometheus_client import safe_float, unix_to_utc

_LOKI_LABEL_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_TRACE_ID_RE = re.compile(r"^[0-9a-fA-F]{16,32}$")


def validate_loki_label(name: str) -> str:
    """Validate a Loki label identifier."""
    cleaned = name.strip()
    if not _LOKI_LABEL_RE.fullmatch(cleaned):
        raise InvalidQueryError("loki", f"Invalid Loki label name: {name!r}")
    return cleaned


def escape_logql_string(value: str) -> str:
    """Escape a string literal for safe LogQL matcher/filter interpolation."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")


def build_logql_selector(
    *,
    service_namespace: str | None = None,
    service_name: str | None = None,
    severity: str | None = None,
    search_text: str | None = None,
    trace_id: str | None = None,
) -> str:
    """Construct a safe, bounded LogQL stream selector + pipeline filter."""
    matchers: list[str] = []
    if service_namespace:
        matchers.append(f'service_namespace="{escape_logql_string(service_namespace)}"')
    if service_name:
        matchers.append(f'service_name="{escape_logql_string(service_name)}"')
    if not matchers:
        matchers.append('service_name=~".+"')

    query = "{" + ", ".join(matchers) + "}"
    if severity:
        sev = escape_logql_string(severity.upper())
        query += f' | severity_text="{sev}"'
    if trace_id:
        cleaned_tid = trace_id.strip()
        if not _TRACE_ID_RE.fullmatch(cleaned_tid):
            raise InvalidQueryError("loki", f"Invalid trace_id filter: {trace_id!r}")
        query += f' | trace_id="{cleaned_tid}"'
    if search_text:
        query += f' |= "{escape_logql_string(search_text)}"'
    return query


def _ns_to_utc(ns_str: str) -> datetime | None:
    try:
        ns_int = int(ns_str)
        return datetime.fromtimestamp(ns_int / 1_000_000_000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class LokiClient(BaseIntegrationClient):
    """Async read-only client for the Grafana Loki HTTP API."""

    def __init__(self, *, base_url: str, **kwargs: Any) -> None:
        super().__init__(backend_name="loki", base_url=base_url, **kwargs)

    async def check_health(self) -> tuple[bool, float, str | None]:
        """Check Loki readiness via /ready."""
        try:
            status_code, text, dur = await self.get_text("/ready")
            ok = status_code == 200 and "ready" in text.lower()
            return ok, dur, None if ok else text.strip()[:200]
        except Exception as exc:
            return False, 0.0, getattr(exc, "message", "Loki readiness check failed.")

    async def get_labels(
        self, *, start: datetime | None = None, end: datetime | None = None
    ) -> list[str]:
        params: dict[str, Any] = {}
        if start:
            params["start"] = str(int(start.astimezone(UTC).timestamp() * 1_000_000_000))
        if end:
            params["end"] = str(int(end.astimezone(UTC).timestamp() * 1_000_000_000))
        payload, _ = await self.get_json("/loki/api/v1/labels", params=params or None)
        data = self._unwrap_data(payload)
        return [str(x) for x in data] if isinstance(data, list) else []

    async def get_label_values(
        self,
        label_name: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 500,
    ) -> list[str]:
        ln = validate_loki_label(label_name)
        params: dict[str, Any] = {}
        if start:
            params["start"] = str(int(start.astimezone(UTC).timestamp() * 1_000_000_000))
        if end:
            params["end"] = str(int(end.astimezone(UTC).timestamp() * 1_000_000_000))
        payload, _ = await self.get_json(f"/loki/api/v1/label/{ln}/values", params=params or None)
        data = self._unwrap_data(payload)
        return [str(x) for x in data[:limit]] if isinstance(data, list) else []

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
        limit: int = 100,
        direction: str = "backward",
    ) -> dict[str, Any]:
        """Query Loki logs via /loki/api/v1/query_range and normalise records."""
        logql = build_logql_selector(
            service_namespace=service_namespace,
            service_name=service_name,
            severity=severity,
            search_text=search_text,
            trace_id=trace_id,
        )
        bounded_limit = max(1, min(limit, 2000))
        params = {
            "query": logql,
            "start": str(int(start.astimezone(UTC).timestamp() * 1_000_000_000)),
            "end": str(int(end.astimezone(UTC).timestamp() * 1_000_000_000)),
            "limit": str(bounded_limit),
            "direction": direction if direction in ("forward", "backward") else "backward",
        }
        payload, dur = await self.get_json("/loki/api/v1/query_range", params=params)
        data = self._unwrap_data(payload)
        if not isinstance(data, dict):
            raise InvalidExternalResponseError("loki", "Missing 'data' object in Loki response.")

        streams = data.get("result", [])
        records: list[dict[str, Any]] = []
        stream_count = len(streams) if isinstance(streams, list) else 0
        retrieved_bytes = 0

        if isinstance(streams, list):
            for stream_obj in streams:
                stream_meta = dict(stream_obj.get("stream", {}))
                for entry in stream_obj.get("values", []):
                    if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                        continue
                    ts_ns = str(entry[0])
                    msg = str(entry[1])
                    retrieved_bytes += len(msg.encode("utf-8", errors="replace"))
                    records.append(
                        {
                            "timestamp": _ns_to_utc(ts_ns),
                            "timestamp_ns": ts_ns,
                            "service_name": stream_meta.get("service_name"),
                            "service_namespace": stream_meta.get("service_namespace"),
                            "severity": stream_meta.get("severity_text")
                            or stream_meta.get("detected_level"),
                            "message": msg,
                            "trace_id": stream_meta.get("trace_id"),
                            "span_id": stream_meta.get("span_id"),
                            "correlation_id": stream_meta.get("correlation_id"),
                            "operation": stream_meta.get("operation"),
                            "outcome": stream_meta.get("outcome"),
                            "labels": stream_meta,
                            "source_backend": "loki",
                        }
                    )

        records = records[:bounded_limit]
        return {
            "records": records,
            "stream_count": stream_count,
            "retrieved_payload_bytes": retrieved_bytes,
            "truncated": len(records) >= bounded_limit,
            "query_duration_ms": dur,
        }

    async def query_metric_instant(
        self, logql_metric: str, *, eval_time: datetime | None = None
    ) -> list[dict[str, Any]]:
        """Execute an instant LogQL metric query via /loki/api/v1/query."""
        params: dict[str, Any] = {"query": logql_metric}
        if eval_time is not None:
            params["time"] = str(int(eval_time.astimezone(UTC).timestamp() * 1_000_000_000))
        payload, _ = await self.get_json("/loki/api/v1/query", params=params)
        data = self._unwrap_data(payload)
        if not isinstance(data, dict):
            return []
        result = data.get("result", [])
        out: list[dict[str, Any]] = []
        if isinstance(result, list):
            for item in result:
                val = item.get("value", [None, None])
                out.append(
                    {
                        "metric": item.get("metric", {}),
                        "timestamp": unix_to_utc(val[0]),
                        "value": safe_float(val[1]),
                    }
                )
        return out

    async def count_logs(
        self,
        *,
        window_seconds: int,
        service_namespace: str | None = None,
        service_name: str | None = None,
        search_text: str | None = None,
        group_by: list[str] | None = None,
        eval_time: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Count matching logs over a window using count_over_time."""
        selector = build_logql_selector(
            service_namespace=service_namespace,
            service_name=service_name,
            search_text=search_text,
        )
        win = f"{max(15, window_seconds)}s"
        expr = f"count_over_time({selector}[{win}])"
        if group_by:
            cols = ", ".join(validate_loki_label(c) for c in group_by)
            expr = f"sum by ({cols}) ({expr})"
        else:
            expr = f"sum({expr})"
        return await self.query_metric_instant(expr, eval_time=eval_time)

    def _unwrap_data(self, payload: Any) -> Any:
        if not isinstance(payload, dict):
            raise InvalidExternalResponseError("loki", "Expected JSON object from Loki.")
        if payload.get("status") != "success":
            raise InvalidExternalResponseError(
                "loki", str(payload.get("error", "Loki query failed."))
            )
        return payload.get("data")
