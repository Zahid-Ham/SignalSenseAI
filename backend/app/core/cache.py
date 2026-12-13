"""Bounded in-memory TTL cache using monotonic timestamps."""

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass
class _CacheEntry(Generic[T]):
    value: T
    expires_at: float
    stored_at_utc: str


class BoundedTTLCache(Generic[T]):
    """Thread-safe-enough single-process LRU + TTL cache with explicit stale retrieval."""

    def __init__(self, *, max_entries: int = 256, default_ttl_seconds: float = 15.0) -> None:
        self._max_entries = max(1, max_entries)
        self._default_ttl = max(0.0, default_ttl_seconds)
        self._entries: OrderedDict[str, _CacheEntry[T]] = OrderedDict()

    def get(self, key: str, *, allow_stale: bool = False) -> tuple[T | None, bool, str | None]:
        """Return (value, is_stale, stored_at_utc) or (None, False, None) on miss."""
        entry = self._entries.get(key)
        if entry is None:
            return None, False, None

        now = time.monotonic()
        is_expired = now > entry.expires_at
        if is_expired and not allow_stale:
            self._entries.pop(key, None)
            return None, False, None

        self._entries.move_to_end(key)
        return entry.value, is_expired, entry.stored_at_utc

    def set(
        self,
        key: str,
        value: T,
        *,
        stored_at_utc: str,
        ttl_seconds: float | None = None,
    ) -> None:
        """Store a value with bounded capacity and TTL."""
        ttl = self._default_ttl if ttl_seconds is None else max(0.0, ttl_seconds)
        if ttl <= 0.0:
            return
        self._entries[key] = _CacheEntry(
            value=value,
            expires_at=time.monotonic() + ttl,
            stored_at_utc=stored_at_utc,
        )
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        """Remove all cached entries."""
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
