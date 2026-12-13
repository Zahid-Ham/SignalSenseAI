"""Asynchronous read-only Grafana HTTP API integration client."""

import json
from typing import Any
from urllib.parse import quote

from app.integrations.base_client import BaseIntegrationClient


class GrafanaClient(BaseIntegrationClient):
    """Optional read-only client for Grafana health, datasource checks, and Explore links."""

    def __init__(
        self,
        *,
        base_url: str,
        public_url: str = "",
        username: str = "",
        password: str = "",
        **kwargs: Any,
    ) -> None:
        auth = (username, password) if username and password else None
        super().__init__(backend_name="grafana", base_url=base_url, auth=auth, **kwargs)
        self.public_url = (public_url or base_url).rstrip("/")
        self._has_credentials = auth is not None

    async def check_health(self) -> tuple[bool, float, str | None]:
        """Check Grafana availability via /api/health (unauthenticated)."""
        try:
            payload, dur = await self.get_json("/api/health")
            ok = isinstance(payload, dict) and payload.get("database") == "ok"
            return ok, dur, None if ok else "Grafana database health not ok."
        except Exception as exc:
            return False, 0.0, getattr(exc, "message", "Grafana health check failed.")

    async def list_datasources(self) -> dict[str, Any]:
        """List provisioned datasources when Grafana credentials are configured."""
        if not self._has_credentials:
            return {
                "authorised": False,
                "datasources": [],
                "detail": "Grafana credentials not configured; datasource discovery skipped.",
            }
        try:
            payload, _ = await self.get_json("/api/datasources")
            if not isinstance(payload, list):
                return {"authorised": True, "datasources": [], "detail": None}
            items = [
                {
                    "uid": ds.get("uid"),
                    "name": ds.get("name"),
                    "type": ds.get("type"),
                    "is_default": bool(ds.get("isDefault", False)),
                }
                for ds in payload
                if isinstance(ds, dict)
            ]
            return {"authorised": True, "datasources": items, "detail": None}
        except Exception as exc:
            return {
                "authorised": False,
                "datasources": [],
                "detail": getattr(exc, "message", "Grafana datasource listing failed."),
            }

    async def check_datasource_health(self, uid: str) -> dict[str, Any]:
        """Check datasource connectivity, accounting for Tempo's unsupported /health endpoint."""
        if not self._has_credentials:
            return {"uid": uid, "status": "not_checked", "detail": "Credentials not configured."}
        try:
            _, raw_bytes, dur = await self.request_raw("GET", f"/api/datasources/uid/{uid}/health")
            data = json.loads(raw_bytes.decode("utf-8"))
            return {
                "uid": uid,
                "status": "healthy" if data.get("status") == "OK" else "unavailable",
                "duration_ms": dur,
                "detail": data.get("message"),
            }
        except Exception as exc:
            msg = getattr(exc, "message", "")
            if "not found" in msg.lower() or "404" in msg:
                return {
                    "uid": uid,
                    "status": "unsupported_health_endpoint",
                    "detail": (
                        "Datasource plugin does not implement /health; verify via direct queries."
                    ),
                }
            return {"uid": uid, "status": "unavailable", "detail": msg}

    def build_trace_explore_url(self, trace_id: str, tempo_uid: str = "signalsense-tempo") -> str:
        """Build a Grafana Explore URL for inspecting a trace ID in Tempo."""
        left = json.dumps(
            {
                "datasource": tempo_uid,
                "queries": [{"queryType": "traceql", "query": trace_id, "refId": "A"}],
            },
            separators=(",", ":"),
        )
        return f"{self.public_url}/explore?left={quote(left)}"
