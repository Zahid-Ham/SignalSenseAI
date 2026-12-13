"""Independent ground-truth diagnostic retention analyzer (Command 15)."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import httpx

from app.intelligence.evaluation.models import RetentionCategoryResult

EXPECTED_CATEGORIES = (
    "healthy",
    "technical_error",
    "slow",
    "business_decline",
    "unknown_probe",
)


def evaluate_trace_retention_from_ground_truth(
    *,
    ground_truth_jsonl: Path,
    tempo_url: str = "http://127.0.0.1:3200",
    unknown_probe_trace_ids: list[str] | None = None,
) -> list[RetentionCategoryResult]:
    """Measure trace retention per critical category using independent ground-truth IDs."""
    by_cat: dict[str, list[str]] = defaultdict(list)
    if ground_truth_jsonl.exists():
        for line in ground_truth_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            tid = rec.get("trace_id")
            if not tid:
                continue
            outcome = rec.get("outcome_category") or "success"
            fault = rec.get("expected_fault_mode") or "none"
            dur = float(rec.get("duration_ms") or 0.0)
            if outcome == "technical_failure" or fault == "technical_error":
                cat = "technical_error"
            elif outcome == "business_decline" or fault == "payment_decline":
                cat = "business_decline"
            elif fault == "slow" or dur >= 500.0:
                cat = "slow"
            else:
                cat = "healthy"
            by_cat[cat].append(tid)

    if unknown_probe_trace_ids:
        by_cat["unknown_probe"].extend(unknown_probe_trace_ids)

    results: list[RetentionCategoryResult] = []
    base_url = tempo_url.rstrip("/")
    with httpx.Client(timeout=4.0) as client:
        for cat in EXPECTED_CATEGORIES:
            tids = by_cat.get(cat, [])
            if not tids:
                results.append(
                    RetentionCategoryResult(
                        category=cat,
                        expected_count=0,
                        observed_count=0,
                        missing_count=0,
                        retention_pct=None,
                        status="not_tested",
                        note="No ground-truth samples in this workload.",
                    )
                )
                continue
            obs = 0
            span_counts: list[int] = []
            for tid in tids:
                try:
                    resp = client.get(f"{base_url}/api/traces/{tid}")
                    if resp.status_code == 200:
                        obs += 1
                        spans = sum(
                            len(ss.get("spans") or [])
                            for b in (resp.json().get("batches") or [])
                            for ss in (b.get("scopeSpans") or [])
                        )
                        span_counts.append(spans)
                except Exception:
                    pass
            missing = len(tids) - obs
            ret_pct = round(obs / len(tids) * 100.0, 2)
            avg_sp = round(sum(span_counts) / len(span_counts), 2) if span_counts else None
            results.append(
                RetentionCategoryResult(
                    category=cat,
                    expected_count=len(tids),
                    observed_count=obs,
                    missing_count=missing,
                    retention_pct=ret_pct,
                    avg_spans_per_trace=avg_sp,
                    status="verified" if obs == len(tids) else "degraded",
                    note=(
                        "Full ground-truth retention verified."
                        if obs == len(tids)
                        else f"{missing} expected traces missing from Tempo."
                    ),
                )
            )
    return results
