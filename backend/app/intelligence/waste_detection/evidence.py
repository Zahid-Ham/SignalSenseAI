"""Deterministic evidence, redaction, and scoring helpers for waste findings."""

from __future__ import annotations

import hashlib
import re

from app.intelligence.waste_detection.models import AssessmentBand

_SAFE_PREFIX_RE = re.compile(r"^([A-Za-z0-9_-]{1,12})[-_:].+$")


def hash_identifier(value: str) -> str:
    """Return a short deterministic SHA-256 digest for an identifier without exposing raw value."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def redact_example(value: str, max_len: int = 24) -> str:
    """Return a bounded, redacted representation of a sample label or identifier value."""
    cleaned = value.strip()
    if len(cleaned) <= 4:
        return "***"
    m = _SAFE_PREFIX_RE.match(cleaned)
    if m:
        prefix = m.group(1)
        return f"{prefix}-***({hash_identifier(cleaned)[:6]})"
    head = cleaned[: min(4, len(cleaned))]
    return f"{head}***({hash_identifier(cleaned)[:6]})"[:max_len]


def assess_confidence_band(
    *,
    sample_size: int,
    min_sample_size: int,
    completeness: str,
    threshold_ratio: float = 1.0,
) -> AssessmentBand:
    """Deterministically assess evidence confidence band from sample size and completeness."""
    if completeness == "insufficient" or sample_size < min_sample_size:
        return "low"
    if completeness == "complete" and sample_size >= min_sample_size * 2 and threshold_ratio >= 1.5:
        return "high"
    if completeness in {"complete", "sampled"} and sample_size >= min_sample_size:
        return "medium" if threshold_ratio < 2.0 else "high"
    return "low"


def assess_severity_band(ratio_to_threshold: float) -> AssessmentBand:
    """Map observed measurement / threshold ratio into low, medium, or high severity."""
    if ratio_to_threshold >= 3.0:
        return "high"
    if ratio_to_threshold >= 1.5:
        return "medium"
    return "low"
