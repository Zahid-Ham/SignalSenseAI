"""Deterministic, bounded log-message normalisation and template hashing."""

from __future__ import annotations

import hashlib
import re

# Ordered, linear-time regex rules (avoiding nested quantifiers / catastrophic backtracking)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_ISO_TS_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:?\d{2})?\b"
)
_HEX32_RE = re.compile(r"\b[0-9a-fA-F]{32}\b")
_HEX16_RE = re.compile(r"\b[0-9a-fA-F]{16}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_SEQ_PAIR_RE = re.compile(r"\bseq=\d+/\d+\b")
_PREF_ID_RE = re.compile(r"\b(?:sim|req|ord|pay|sess|corr|tx|user)-[A-Za-z0-9_-]{2,48}\b")
_DURATION_KV_RE = re.compile(
    r"\b(duration_ms|latency_ms|elapsed_ms)=\d+(?:\.\d+)?\b", re.IGNORECASE
)
_PORT_RE = re.compile(r":\d{2,5}\b")


def normalise_log_message(message: str, max_length: int = 512) -> str:
    """Normalise dynamic identifiers and timestamps while preserving status/error semantics."""
    text = message[:max_length].strip()
    if not text:
        return "<empty>"
    text = _UUID_RE.sub("<UUID>", text)
    text = _ISO_TS_RE.sub("<TIMESTAMP>", text)
    text = _HEX32_RE.sub("<TRACE_ID>", text)
    text = _HEX16_RE.sub("<SPAN_ID>", text)
    text = _IPV4_RE.sub("<IP>", text)
    text = _SEQ_PAIR_RE.sub("seq=<SEQ>", text)
    text = _PREF_ID_RE.sub("<ID>", text)
    text = _DURATION_KV_RE.sub(r"\1=<NUM>", text)
    text = _PORT_RE.sub(":<PORT>", text)
    return text


def compute_template_id(
    *,
    service_id: str,
    severity: str,
    template: str,
    operation: str | None = None,
    outcome: str | None = None,
) -> str:
    """Return a deterministic SHA-256 template identifier scoped to service and semantics."""
    parts = [service_id, severity.upper(), operation or "", outcome or "", template]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
