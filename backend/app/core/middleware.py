"""Lightweight request-context middleware for correlation IDs and timing."""

import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger, request_id_ctx

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = get_logger("middleware")


def resolve_request_id(raw_value: str | None) -> str:
    """Accept a safe incoming request ID or generate a fresh UUID hex identifier."""
    if raw_value:
        candidate = raw_value.strip()
        if _REQUEST_ID_PATTERN.fullmatch(candidate):
            return candidate
    return uuid.uuid4().hex


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign correlation IDs, measure request duration, and isolate request context."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
        token = request_id_ctx.set(request_id)
        request.state.request_id = request_id
        start = time.perf_counter()

        try:
            response = await call_next(request)
            duration_s = max(0.0, time.perf_counter() - start)
            duration_ms = round(duration_s * 1000.0, 2)
            response.headers[REQUEST_ID_HEADER] = request_id
            exporter = getattr(request.app.state, "metrics_exporter", None)
            if exporter is not None and request.url.path != "/metrics":
                exporter.record_http_request(
                    method=request.method,
                    status_code=response.status_code,
                    duration_seconds=duration_s,
                )
            logger.info(
                "http_request method=%s path=%s status=%s duration_ms=%.2f",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
            )
            return response
        finally:
            request_id_ctx.reset(token)
