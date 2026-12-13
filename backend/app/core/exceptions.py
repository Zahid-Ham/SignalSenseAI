"""Centralised application exception hierarchy and FastAPI handlers."""

from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger, request_id_ctx
from app.schemas.common import ErrorDetail, ErrorResponse

logger = get_logger("exceptions")

_STATUS_CODE_MAP = {
    status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
    status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
    status.HTTP_403_FORBIDDEN: "FORBIDDEN",
    status.HTTP_404_NOT_FOUND: "RESOURCE_NOT_FOUND",
    status.HTTP_405_METHOD_NOT_ALLOWED: "METHOD_NOT_ALLOWED",
    status.HTTP_409_CONFLICT: "CONFLICT",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "VALIDATION_ERROR",
    status.HTTP_503_SERVICE_UNAVAILABLE: "SERVICE_UNAVAILABLE",
}


class AppError(Exception):
    """Base application exception producing structured API error responses."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "APPLICATION_ERROR",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
        self.headers = headers


class NotFoundError(AppError):
    """Raised when a requested resource cannot be found."""

    def __init__(self, message: str = "The requested resource was not found.", details: Any = None):
        super().__init__(
            message,
            code="RESOURCE_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
            details=details,
        )


class ConflictError(AppError):
    """Raised when an operation conflicts with current resource state."""

    def __init__(
        self,
        message: str = "The request conflicts with current state.",
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            code="CONFLICT",
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )


class ValidationAppError(AppError):
    """Raised for domain or input validation failures."""

    def __init__(self, message: str = "Request validation failed.", details: Any = None):
        super().__init__(
            message,
            code="VALIDATION_ERROR",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            details=details,
        )


class ServiceUnavailableError(AppError):
    """Raised when a required service or dependency is unavailable."""

    def __init__(
        self,
        message: str = "A required service is temporarily unavailable.",
        *,
        code: str = "SERVICE_UNAVAILABLE",
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            details=details,
            headers=headers,
        )


class DatabaseUnavailableError(ServiceUnavailableError):
    """Raised when the application database cannot be reached."""

    def __init__(self, message: str = "The application database is unavailable.") -> None:
        super().__init__(message, code="DATABASE_UNAVAILABLE")


class IntegrationError(AppError):
    """Base exception for external observability backend integration failures."""

    def __init__(
        self,
        backend: str,
        message: str,
        *,
        code: str = "INTEGRATION_ERROR",
        status_code: int = status.HTTP_502_BAD_GATEWAY,
        retryable: bool = False,
        details: Any = None,
    ) -> None:
        structured = {
            "backend": backend,
            "retryable": retryable,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        if isinstance(details, dict):
            structured.update(details)
        elif details is not None:
            structured["detail"] = details
        super().__init__(message, code=code, status_code=status_code, details=structured)
        self.backend = backend
        self.retryable = retryable


class BackendUnavailableError(IntegrationError):
    """Raised when an observability backend is unreachable or unhealthy."""

    def __init__(self, backend: str, message: str | None = None, *, retryable: bool = True) -> None:
        super().__init__(
            backend,
            message or f"Observability backend '{backend}' is unavailable.",
            code="BACKEND_UNAVAILABLE",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            retryable=retryable,
        )


class BackendConnectionError(IntegrationError):
    """Raised on network connection failures to an observability backend."""

    def __init__(self, backend: str, message: str | None = None) -> None:
        super().__init__(
            backend,
            message or f"Failed to connect to observability backend '{backend}'.",
            code="BACKEND_CONNECTION_ERROR",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            retryable=True,
        )


class BackendTimeoutError(IntegrationError):
    """Raised when an observability backend query exceeds its timeout."""

    def __init__(self, backend: str, message: str | None = None) -> None:
        super().__init__(
            backend,
            message or f"Query to observability backend '{backend}' timed out.",
            code="BACKEND_TIMEOUT",
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            retryable=True,
        )


class InvalidQueryError(IntegrationError):
    """Raised when a query or filter parameter is invalid."""

    def __init__(self, backend: str, message: str = "Invalid observability query.") -> None:
        super().__init__(
            backend,
            message,
            code="INVALID_QUERY",
            status_code=status.HTTP_400_BAD_REQUEST,
            retryable=False,
        )


class InvalidExternalResponseError(IntegrationError):
    """Raised when an observability backend returns malformed JSON or unexpected structure."""

    def __init__(
        self, backend: str, message: str = "Unexpected response from observability backend."
    ) -> None:
        super().__init__(
            backend,
            message,
            code="INVALID_EXTERNAL_RESPONSE",
            status_code=status.HTTP_502_BAD_GATEWAY,
            retryable=False,
        )


class UnsupportedCapabilityError(IntegrationError):
    """Raised when a backend does not support the requested endpoint or operation."""

    def __init__(
        self, backend: str, message: str = "Requested capability is not supported by backend."
    ) -> None:
        super().__init__(
            backend,
            message,
            code="UNSUPPORTED_CAPABILITY",
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            retryable=False,
        )


class ResponseTooLargeError(IntegrationError):
    """Raised when an external response exceeds configured size safeguards."""

    def __init__(self, backend: str, max_bytes: int) -> None:
        super().__init__(
            backend,
            f"Response from '{backend}' exceeded maximum allowed size ({max_bytes} bytes).",
            code="RESPONSE_TOO_LARGE",
            status_code=status.HTTP_502_BAD_GATEWAY,
            retryable=False,
        )


class BackendRateLimitedError(IntegrationError):
    """Raised when an observability backend responds with HTTP 429."""

    def __init__(self, backend: str) -> None:
        super().__init__(
            backend,
            f"Observability backend '{backend}' rate-limited the request.",
            code="BACKEND_RATE_LIMITED",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            retryable=True,
        )


def _extract_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


def _build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=message,
            request_id=request_id,
            details=details,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register structured exception handlers on the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _build_error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=_extract_request_id(request),
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODE_MAP.get(exc.status_code, f"HTTP_{exc.status_code}")
        message = str(exc.detail) if exc.detail else "HTTP request failed."
        return _build_error_response(
            status_code=exc.status_code,
            code=code,
            message=message,
            request_id=_extract_request_id(request),
            headers=dict(exc.headers) if exc.headers else None,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        safe_details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        return _build_error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            request_id=_extract_request_id(request),
            details=safe_details,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception path=%s", request.url.path, exc_info=exc)
        return _build_error_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
            request_id=_extract_request_id(request),
        )
