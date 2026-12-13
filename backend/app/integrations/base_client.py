"""Shared asynchronous HTTP integration client with pooling, retries, and safety bounds."""

import asyncio
import json
import time
from typing import Any

import httpx

from app.core.exceptions import (
    BackendConnectionError,
    BackendRateLimitedError,
    BackendTimeoutError,
    BackendUnavailableError,
    InvalidExternalResponseError,
    InvalidQueryError,
    NotFoundError,
    ResponseTooLargeError,
    UnsupportedCapabilityError,
)
from app.core.logging import get_logger

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})


class BaseIntegrationClient:
    """Base async HTTP client for read-only observability backend queries."""

    def __init__(
        self,
        *,
        backend_name: str,
        base_url: str,
        connect_timeout_seconds: float = 3.0,
        read_timeout_seconds: float = 10.0,
        max_connections: int = 20,
        max_keepalive_connections: int = 10,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.25,
        max_response_bytes: int = 5_242_880,
        auth: tuple[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.backend_name = backend_name
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self.max_response_bytes = max_response_bytes
        self.logger = get_logger(f"integrations.{backend_name}")

        timeout = httpx.Timeout(
            connect=connect_timeout_seconds,
            read=read_timeout_seconds,
            write=connect_timeout_seconds,
            pool=connect_timeout_seconds,
        )
        limits = httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
        )
        client_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "limits": limits,
            "follow_redirects": False,
        }
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        if auth is not None:
            client_kwargs["auth"] = auth
        if transport is not None:
            client_kwargs["transport"] = transport

        self._client = httpx.AsyncClient(**client_kwargs)

    @property
    def is_configured(self) -> bool:
        """Return True when a non-empty base URL is configured."""
        return bool(self.base_url)

    async def aclose(self) -> None:
        """Close underlying HTTPX connection pool."""
        await self._client.aclose()

    async def request_raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    ) -> tuple[int, bytes, float]:
        """Execute a bounded-retry HTTP request, returning (status, body, duration_ms)."""
        if not self.is_configured:
            raise BackendUnavailableError(
                self.backend_name,
                f"Observability backend '{self.backend_name}' URL is not configured.",
                retryable=False,
            )

        attempts = self.max_retries + 1
        last_exc: Exception | None = None

        for attempt in range(attempts):
            start = time.perf_counter()
            try:
                response = await self._client.request(method, path, params=params)
                duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
                raw_bytes = response.content

                if len(raw_bytes) > self.max_response_bytes:
                    raise ResponseTooLargeError(self.backend_name, self.max_response_bytes)

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    if attempt < attempts - 1:
                        await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                        continue
                    if response.status_code == 429:
                        raise BackendRateLimitedError(self.backend_name)
                    raise BackendUnavailableError(
                        self.backend_name,
                        f"Backend '{self.backend_name}' returned HTTP {response.status_code}.",
                    )

                self._raise_for_client_status(response.status_code, path)
                self.logger.debug(
                    "integration_request backend=%s method=%s path=%s status=%d duration_ms=%.2f",
                    self.backend_name,
                    method,
                    path,
                    response.status_code,
                    duration_ms,
                )
                return response.status_code, raw_bytes, duration_ms

            except httpx.TimeoutException as exc:
                last_exc = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                self.logger.warning(
                    "integration_timeout backend=%s path=%s", self.backend_name, path
                )
                raise BackendTimeoutError(self.backend_name) from exc

            except httpx.RequestError as exc:
                last_exc = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(self.retry_backoff_seconds * (2**attempt))
                    continue
                self.logger.warning(
                    "integration_connection_error backend=%s path=%s error_type=%s",
                    self.backend_name,
                    path,
                    type(exc).__name__,
                )
                raise BackendConnectionError(self.backend_name) from exc

        raise BackendUnavailableError(self.backend_name) from last_exc

    def _raise_for_client_status(self, status_code: int, path: str) -> None:
        if 200 <= status_code < 300:
            return
        if status_code in (400, 422):
            raise InvalidQueryError(
                self.backend_name,
                f"Backend '{self.backend_name}' rejected query on {path} (HTTP {status_code}).",
            )
        if status_code == 404:
            raise NotFoundError(f"Requested resource not found on '{self.backend_name}'.")
        if status_code == 501:
            raise UnsupportedCapabilityError(self.backend_name)
        raise BackendUnavailableError(
            self.backend_name,
            f"Backend '{self.backend_name}' returned unexpected HTTP {status_code}.",
            retryable=False,
        )

    async def get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
    ) -> tuple[Any, float]:
        """Execute GET request, decode JSON safely, and return (payload, duration_ms)."""
        _, raw_bytes, duration_ms = await self.request_raw("GET", path, params=params)
        try:
            return json.loads(raw_bytes.decode("utf-8")), duration_ms
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.logger.warning(
                "integration_invalid_json backend=%s path=%s", self.backend_name, path
            )
            raise InvalidExternalResponseError(
                self.backend_name,
                f"Malformed JSON response from '{self.backend_name}'.",
            ) from exc

    async def get_text(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, str, float]:
        """Execute GET request and return (status_code, decoded_text, duration_ms)."""
        status_code, raw_bytes, duration_ms = await self.request_raw("GET", path, params=params)
        try:
            return status_code, raw_bytes.decode("utf-8"), duration_ms
        except UnicodeDecodeError as exc:
            raise InvalidExternalResponseError(
                self.backend_name,
                f"Non-UTF8 response from '{self.backend_name}'.",
            ) from exc
