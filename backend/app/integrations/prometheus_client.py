"""Asynchronous Prometheus HTTP API integration client and safe query primitives."""

import math
import re
from datetime import UTC, datetime
from typing import Any

from app.core.exceptions import InvalidExternalResponseError, InvalidQueryError
from app.integrations.base_client import BaseIntegrationClient

_METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_LABEL_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def validate_metric_name(name: str) -> str:
    """Validate a Prometheus metric name to prevent PromQL injection."""
    cleaned = name.strip()
    if not _METRIC_NAME_RE.fullmatch(cleaned):
        raise InvalidQueryError("prometheus", f"Invalid metric name: {name!r}")
    return cleaned


def validate_label_name(name: str) -> str:
    """Validate a Prometheus label name."""
    cleaned = name.strip()
    if not _LABEL_NAME_RE.fullmatch(cleaned):
        raise InvalidQueryError("prometheus", f"Invalid label name: {name!r}")
    return cleaned


def escape_promql_value(value: str) -> str:
    """Escape a string value for safe inclusion inside PromQL double-quoted matchers."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def safe_float(raw: object) -> float | None:
    """Parse Prometheus numeric string safely; return None for NaN, Inf, or invalid values."""
    try:
        val = float(str(raw))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return val


def unix_to_utc(ts: object) -> datetime | None:
    """Convert a Prometheus Unix timestamp (seconds) to a UTC datetime."""
    val = safe_float(ts)
    if val is None:
        return None
    try:
        return datetime.fromtimestamp(val, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def build_selector(metric_name: str = "", labels: dict[str, str] | None = None) -> str:
    """Build a safe PromQL instant selector from validated metric and exact-match labels."""
    parts: list[str] = []
    if labels:
        for k, v in sorted(labels.items()):
            lk = validate_label_name(k)
            parts.append(f'{lk}="{escape_promql_value(v)}"')
    matcher = "{" + ",".join(parts) + "}" if parts else ""
    if metric_name:
        mn = validate_metric_name(metric_name)
        return f"{mn}{matcher}"
    if not matcher:
        raise InvalidQueryError("prometheus", "At least metric_name or labels must be provided.")
    return matcher


class PrometheusClient(BaseIntegrationClient):
    """Async read-only client for the Prometheus HTTP API."""

    def __init__(self, *, base_url: str, **kwargs: Any) -> None:
        super().__init__(backend_name="prometheus", base_url=base_url, **kwargs)

    async def check_health(self) -> tuple[bool, float, str | None]:
        """Check Prometheus readiness via /-/ready."""
        try:
            status_code, text, dur = await self.get_text("/-/ready")
            ok = status_code == 200 and "ready" in text.lower()
            return ok, dur, None if ok else text.strip()[:200]
        except Exception as exc:
            return False, 0.0, getattr(exc, "message", "Prometheus readiness check failed.")

    async def get_build_info(self) -> dict[str, Any]:
        payload, _ = await self.get_json("/api/v1/status/buildinfo")
        return self._unwrap_data(payload)

    async def query_instant(
        self,
        promql: str,
        *,
        eval_time: datetime | None = None,
        max_series: int = 500,
    ) -> dict[str, Any]:
        """Execute /api/v1/query and return normalised vector/matrix/scalar result."""
        params: dict[str, Any] = {"query": promql}
        if eval_time is not None:
            params["time"] = f"{eval_time.astimezone(UTC).timestamp():.3f}"
        payload, dur = await self.get_json("/api/v1/query", params=params)
        return self._normalise_query_payload(payload, dur, max_series=max_series)

    async def query_range(
        self,
        promql: str,
        *,
        start: datetime,
        end: datetime,
        step_seconds: int = 15,
        max_series: int = 500,
    ) -> dict[str, Any]:
        """Execute /api/v1/query_range and return normalised matrix result."""
        params = {
            "query": promql,
            "start": f"{start.astimezone(UTC).timestamp():.3f}",
            "end": f"{end.astimezone(UTC).timestamp():.3f}",
            "step": f"{max(1, step_seconds)}s",
        }
        payload, dur = await self.get_json("/api/v1/query_range", params=params)
        return self._normalise_query_payload(payload, dur, max_series=max_series)

    async def get_labels(
        self,
        *,
        match: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[str]:
        params: list[tuple[str, Any]] = []
        if match:
            params.append(("match[]", match))
        if start:
            params.append(("start", f"{start.astimezone(UTC).timestamp():.3f}"))
        if end:
            params.append(("end", f"{end.astimezone(UTC).timestamp():.3f}"))
        payload, _ = await self.get_json("/api/v1/labels", params=params or None)
        data = self._unwrap_data(payload)
        return [str(x) for x in data] if isinstance(data, list) else []

    async def get_label_values(
        self,
        label_name: str,
        *,
        match: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 500,
    ) -> list[str]:
        ln = validate_label_name(label_name)
        params: list[tuple[str, Any]] = []
        if match:
            params.append(("match[]", match))
        if start:
            params.append(("start", f"{start.astimezone(UTC).timestamp():.3f}"))
        if end:
            params.append(("end", f"{end.astimezone(UTC).timestamp():.3f}"))
        payload, _ = await self.get_json(f"/api/v1/label/{ln}/values", params=params or None)
        data = self._unwrap_data(payload)
        return [str(x) for x in data[:limit]] if isinstance(data, list) else []

    async def get_series(
        self,
        match: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 500,
    ) -> tuple[list[dict[str, str]], bool]:
        params: list[tuple[str, Any]] = [("match[]", match)]
        if start:
            params.append(("start", f"{start.astimezone(UTC).timestamp():.3f}"))
        if end:
            params.append(("end", f"{end.astimezone(UTC).timestamp():.3f}"))
        payload, _ = await self.get_json("/api/v1/series", params=params)
        data = self._unwrap_data(payload)
        if not isinstance(data, list):
            return [], False
        truncated = len(data) > limit
        return data[:limit], truncated

    async def get_metadata(self, metric_name: str | None = None) -> dict[str, list[dict[str, Any]]]:
        params: dict[str, Any] = {}
        if metric_name:
            params["metric"] = validate_metric_name(metric_name)
        payload, _ = await self.get_json("/api/v1/metadata", params=params or None)
        data = self._unwrap_data(payload)
        return data if isinstance(data, dict) else {}

    async def get_targets(self) -> list[dict[str, Any]]:
        payload, _ = await self.get_json("/api/v1/targets")
        data = self._unwrap_data(payload)
        if isinstance(data, dict):
            return list(data.get("activeTargets", []))
        return []

    @staticmethod
    def _window_expr(window_seconds: int) -> str:
        return f"{max(15, window_seconds)}s"

    async def get_counter_rate(
        self,
        metric_name: str,
        *,
        labels: dict[str, str] | None = None,
        window_seconds: int = 300,
        group_by: list[str] | None = None,
        eval_time: datetime | None = None,
    ) -> dict[str, Any]:
        sel = build_selector(metric_name, labels)
        expr = f"rate({sel}[{self._window_expr(window_seconds)}])"
        if group_by:
            cols = ", ".join(validate_label_name(c) for c in group_by)
            expr = f"sum by ({cols}) ({expr})"
        else:
            expr = f"sum({expr})"
        return await self.query_instant(expr, eval_time=eval_time)

    async def get_counter_increase(
        self,
        metric_name: str,
        *,
        labels: dict[str, str] | None = None,
        window_seconds: int = 900,
        group_by: list[str] | None = None,
        eval_time: datetime | None = None,
    ) -> dict[str, Any]:
        sel = build_selector(metric_name, labels)
        expr = f"increase({sel}[{self._window_expr(window_seconds)}])"
        if group_by:
            cols = ", ".join(validate_label_name(c) for c in group_by)
            expr = f"sum by ({cols}) ({expr})"
        else:
            expr = f"sum({expr})"
        return await self.query_instant(expr, eval_time=eval_time)

    async def get_histogram_quantile_ms(
        self,
        bucket_metric_name: str,
        quantile: float,
        *,
        labels: dict[str, str] | None = None,
        window_seconds: int = 300,
        group_by: list[str] | None = None,
        eval_time: datetime | None = None,
    ) -> dict[str, Any]:
        if not (0.0 <= quantile <= 1.0):
            raise InvalidQueryError("prometheus", "Quantile must be between 0.0 and 1.0.")
        sel = build_selector(bucket_metric_name, labels)
        cols = ["le"] + ([validate_label_name(c) for c in group_by] if group_by else [])
        by_clause = ", ".join(cols)
        expr = (
            f"histogram_quantile({quantile}, sum by ({by_clause}) "
            f"(rate({sel}[{self._window_expr(window_seconds)}])))"
        )
        return await self.query_instant(expr, eval_time=eval_time)

    async def get_mean_histogram_ms(
        self,
        sum_metric_name: str,
        count_metric_name: str,
        *,
        labels: dict[str, str] | None = None,
        window_seconds: int = 300,
        eval_time: datetime | None = None,
    ) -> float | None:
        sum_sel = build_selector(sum_metric_name, labels)
        cnt_sel = build_selector(count_metric_name, labels)
        win = self._window_expr(window_seconds)
        expr = f"sum(rate({sum_sel}[{win}])) / sum(rate({cnt_sel}[{win}]))"
        res = await self.query_instant(expr, eval_time=eval_time)
        series = res.get("series", [])
        if not series:
            return None
        return series[0]["samples"][0]["value"]

    async def count_series_for_metric(
        self,
        metric_name: str,
        *,
        labels: dict[str, str] | None = None,
        eval_time: datetime | None = None,
    ) -> int | None:
        sel = build_selector(metric_name, labels)
        res = await self.query_instant(f"count({sel})", eval_time=eval_time)
        series = res.get("series", [])
        if not series:
            return None
        val = series[0]["samples"][0]["value"]
        return int(val) if val is not None else None

    def _unwrap_data(self, payload: Any) -> Any:
        if not isinstance(payload, dict):
            raise InvalidExternalResponseError(
                "prometheus", "Expected JSON object from Prometheus."
            )
        if payload.get("status") != "success":
            err = payload.get("error") or "Prometheus query failed."
            err_type = payload.get("errorType", "")
            if err_type == "bad_data":
                raise InvalidQueryError("prometheus", str(err))
            raise InvalidExternalResponseError("prometheus", str(err))
        return payload.get("data")

    def _normalise_query_payload(
        self, payload: Any, duration_ms: float, *, max_series: int
    ) -> dict[str, Any]:
        data = self._unwrap_data(payload)
        if not isinstance(data, dict):
            raise InvalidExternalResponseError("prometheus", "Missing 'data' object.")

        result_type = str(data.get("resultType", "unknown"))
        raw_results = data.get("result", [])
        warnings = (
            [str(w) for w in payload.get("warnings", [])] if isinstance(payload, dict) else []
        )

        series_out: list[dict[str, Any]] = []
        truncated = False

        if result_type == "vector" and isinstance(raw_results, list):
            truncated = len(raw_results) > max_series
            for item in raw_results[:max_series]:
                val_pair = item.get("value", [None, None])
                series_out.append(
                    {
                        "metric": item.get("metric", {}),
                        "samples": [
                            {
                                "timestamp": unix_to_utc(val_pair[0]),
                                "value": safe_float(val_pair[1]),
                            }
                        ],
                    }
                )
        elif result_type == "matrix" and isinstance(raw_results, list):
            truncated = len(raw_results) > max_series
            for item in raw_results[:max_series]:
                samples = [
                    {
                        "timestamp": unix_to_utc(pair[0]),
                        "value": safe_float(pair[1]),
                    }
                    for pair in item.get("values", [])
                    if isinstance(pair, (list, tuple)) and len(pair) == 2
                ]
                series_out.append({"metric": item.get("metric", {}), "samples": samples})
        elif result_type == "scalar" and isinstance(raw_results, list) and len(raw_results) == 2:
            series_out.append(
                {
                    "metric": {},
                    "samples": [
                        {
                            "timestamp": unix_to_utc(raw_results[0]),
                            "value": safe_float(raw_results[1]),
                        }
                    ],
                }
            )

        return {
            "result_type": result_type,
            "series": series_out,
            "truncated": truncated,
            "warnings": warnings,
            "query_duration_ms": duration_ms,
        }
