"""Asynchronous Grafana Tempo HTTP API integration client and OTLP trace normaliser."""

import re
from datetime import UTC, datetime
from typing import Any

from app.core.exceptions import InvalidExternalResponseError, InvalidQueryError
from app.integrations.base_client import BaseIntegrationClient

_TRACE_ID_RE = re.compile(r"^[0-9a-fA-F]{16,32}$")


def validate_trace_id(trace_id: str) -> str:
    """Validate hex trace identifier."""
    cleaned = trace_id.strip().lower()
    if not _TRACE_ID_RE.fullmatch(cleaned):
        raise InvalidQueryError("tempo", f"Invalid trace_id format: {trace_id!r}")
    return cleaned


def _ns_to_utc(ns_raw: object) -> datetime | None:
    try:
        ns_int = int(str(ns_raw))
        return datetime.fromtimestamp(ns_int / 1_000_000_000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _otlp_attr_value(val_obj: dict[str, Any]) -> Any:
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in val_obj:
            return val_obj[key]
    return str(val_obj)


def _extract_otlp_attrs(attr_list: list[dict[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not attr_list:
        return out
    for item in attr_list:
        key = item.get("key")
        val = item.get("value")
        if key and isinstance(val, dict):
            out[str(key)] = _otlp_attr_value(val)
    return out


class TempoClient(BaseIntegrationClient):
    """Async read-only client for the Grafana Tempo HTTP API (2.7.x)."""

    def __init__(self, *, base_url: str, **kwargs: Any) -> None:
        super().__init__(backend_name="tempo", base_url=base_url, **kwargs)

    async def check_health(self) -> tuple[bool, float, str | None]:
        """Check Tempo readiness via /ready."""
        try:
            status_code, text, dur = await self.get_text("/ready")
            ok = status_code == 200 and "ready" in text.lower()
            return ok, dur, None if ok else text.strip()[:200]
        except Exception as exc:
            return False, 0.0, getattr(exc, "message", "Tempo readiness check failed.")

    async def get_search_tags(self) -> dict[str, list[str]]:
        """Discover search tags via /api/v2/search/tags."""
        payload, _ = await self.get_json("/api/v2/search/tags")
        if not isinstance(payload, dict):
            raise InvalidExternalResponseError("tempo", "Unexpected tags response from Tempo.")
        scopes = payload.get("scopes", [])
        out: dict[str, list[str]] = {}
        if isinstance(scopes, list):
            for scope in scopes:
                name = str(scope.get("name", "unknown"))
                tags = [str(t) for t in scope.get("tags", [])]
                out[name] = tags
        return out

    async def get_tag_values(self, tag_name: str, *, limit: int = 200) -> list[str]:
        """Discover values for a Tempo tag via /api/v2/search/tag/{tag}/values."""
        cleaned = tag_name.strip()
        if not cleaned or any(c in cleaned for c in ("/", "?", "#", " ")):
            raise InvalidQueryError("tempo", f"Invalid tag name: {tag_name!r}")
        payload, _ = await self.get_json(f"/api/v2/search/tag/{cleaned}/values")
        if not isinstance(payload, dict):
            return []
        vals = payload.get("tagValues", [])
        if isinstance(vals, list):
            out: list[str] = []
            for item in vals[:limit]:
                if isinstance(item, dict) and "value" in item:
                    out.append(str(item["value"]))
                else:
                    out.append(str(item))
            return out
        return []

    async def search_traces(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        service_name: str | None = None,
        service_namespace: str | None = None,
        min_duration_ms: int | None = None,
        error_only: bool = False,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search traces via /api/search using internally constructed TraceQL."""
        clauses: list[str] = []
        if service_namespace:
            ns = service_namespace.replace('"', "")
            clauses.append(f'resource.service.namespace="{ns}"')
        if service_name:
            sn = service_name.replace('"', "")
            clauses.append(f'resource.service.name="{sn}"')
        if error_only:
            clauses.append("status=error")
        if min_duration_ms is not None and min_duration_ms > 0:
            clauses.append(f"duration>{int(min_duration_ms)}ms")

        bounded_limit = max(1, min(limit, 500))
        params: dict[str, Any] = {"limit": str(bounded_limit)}
        if clauses:
            params["q"] = "{ " + " && ".join(clauses) + " }"
        if start is not None:
            params["start"] = str(int(start.astimezone(UTC).timestamp()))
        if end is not None:
            params["end"] = str(int(end.astimezone(UTC).timestamp()))

        payload, dur = await self.get_json("/api/search", params=params)
        if not isinstance(payload, dict):
            raise InvalidExternalResponseError("tempo", "Unexpected search response from Tempo.")

        raw_traces = payload.get("traces", [])
        summaries: list[dict[str, Any]] = []
        if isinstance(raw_traces, list):
            for item in raw_traces[:bounded_limit]:
                summaries.append(
                    {
                        "trace_id": str(item.get("traceID", "")),
                        "root_service": item.get("rootServiceName"),
                        "root_operation": item.get("rootTraceName"),
                        "start_time": _ns_to_utc(item.get("startTimeUnixNano")),
                        "duration_ms": item.get("durationMs"),
                        "span_count": item.get("spanSet", {}).get("matched")
                        if isinstance(item.get("spanSet"), dict)
                        else None,
                    }
                )

        return {
            "traces": summaries,
            "truncated": len(raw_traces) >= bounded_limit
            if isinstance(raw_traces, list)
            else False,
            "query_duration_ms": dur,
        }

    async def get_trace(self, trace_id: str) -> dict[str, Any]:
        """Retrieve and normalise a full OTLP JSON trace from /api/traces/{trace_id}."""
        tid = validate_trace_id(trace_id)
        payload, dur = await self.get_json(f"/api/traces/{tid}")
        if not isinstance(payload, dict):
            raise InvalidExternalResponseError(
                "tempo", "Unexpected trace detail response from Tempo."
            )

        batches = payload.get("batches", [])
        services: set[str] = set()
        spans_out: list[dict[str, Any]] = []
        has_error = False

        if isinstance(batches, list):
            for batch in batches:
                res_attrs = _extract_otlp_attrs(
                    batch.get("resource", {}).get("attributes")
                    if isinstance(batch.get("resource"), dict)
                    else None
                )
                svc_name = str(res_attrs.get("service.name", "unknown"))
                services.add(svc_name)

                for scope_span in batch.get("scopeSpans", []):
                    for sp in scope_span.get("spans", []):
                        start_ns = sp.get("startTimeUnixNano")
                        end_ns = sp.get("endTimeUnixNano")
                        dur_ms: float | None = None
                        try:
                            if start_ns is not None and end_ns is not None:
                                dur_ms = round((int(end_ns) - int(start_ns)) / 1_000_000.0, 3)
                        except (TypeError, ValueError):
                            dur_ms = None

                        status_obj = (
                            sp.get("status", {}) if isinstance(sp.get("status"), dict) else {}
                        )
                        status_code = str(status_obj.get("code", "STATUS_CODE_UNSET"))
                        if status_code == "STATUS_CODE_ERROR":
                            has_error = True

                        spans_out.append(
                            {
                                "trace_id": str(sp.get("traceId", tid)),
                                "span_id": str(sp.get("spanId", "")),
                                "parent_span_id": sp.get("parentSpanId") or None,
                                "service_name": svc_name,
                                "name": str(sp.get("name", "")),
                                "kind": str(sp.get("kind", "SPAN_KIND_UNSPECIFIED")),
                                "start_time": _ns_to_utc(start_ns),
                                "end_time": _ns_to_utc(end_ns),
                                "duration_ms": dur_ms,
                                "status_code": status_code,
                                "status_message": status_obj.get("message"),
                                "attributes": _extract_otlp_attrs(sp.get("attributes")),
                                "events": sp.get("events", []),
                            }
                        )

        return {
            "trace_id": tid,
            "services": sorted(services),
            "span_count": len(spans_out),
            "has_error": has_error,
            "spans": spans_out,
            "query_duration_ms": dur,
        }
