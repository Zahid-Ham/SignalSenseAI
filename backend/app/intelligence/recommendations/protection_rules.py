"""Centralised, non-overridable diagnostic protection rules for recommendations."""

from __future__ import annotations

from typing import Any

from app.intelligence.waste_detection.thresholds import (
    DEFAULT_PROTECTED_LOG_KEYWORDS,
    DEFAULT_PROTECTED_LOG_SEVERITIES,
    DEFAULT_PROTECTED_METRIC_LABELS,
)

# Operational metrics required by Command 11 incident detection & Collector observability
PROTECTED_OPERATIONAL_METRICS: frozenset[str] = frozenset(
    {
        "demo_http_requests_total",
        "demo_http_technical_errors_total",
        "demo_http_request_duration_ms_milliseconds_bucket",
        "demo_http_request_duration_ms_milliseconds_count",
        "demo_http_request_duration_ms_milliseconds_sum",
        "demo_payments_declined_total",
        "demo_payments_technical_failures_total",
        "otelcol_receiver_accepted_spans",
        "otelcol_receiver_accepted_metric_points",
        "otelcol_receiver_accepted_log_records",
        "otelcol_exporter_sent_spans",
    }
)

PROTECTED_METRIC_LABELS: frozenset[str] = frozenset(DEFAULT_PROTECTED_METRIC_LABELS)
PROTECTED_LOG_SEVERITIES: frozenset[str] = frozenset(DEFAULT_PROTECTED_LOG_SEVERITIES)
PROTECTED_LOG_KEYWORDS: tuple[str, ...] = tuple(DEFAULT_PROTECTED_LOG_KEYWORDS)


def evaluate_hard_protection(finding: dict[str, Any]) -> tuple[bool, list[str]]:
    """Return (is_hard_protected, reasons); protected telemetry can never become executable."""
    reasons: list[str] = []
    prot_status = str(finding.get("protection_status") or "")
    if prot_status == "protected":
        reasons.extend(finding.get("protection_reasons") or ["Marked protected by waste analyser."])
    elif prot_status in {"unknown_eligibility", "insufficient_evidence"}:
        reasons.append(f"Finding has non-actionable protection status '{prot_status}'.")

    sig = str(finding.get("signal_type") or "")
    evid = finding.get("supporting_evidence") or {}

    if sig == "metrics":
        mname = str(evid.get("metric_name") or finding.get("target_identifier") or "")
        lbl = str(evid.get("candidate_label") or "").lower()
        if mname in PROTECTED_OPERATIONAL_METRICS and not lbl:
            reasons.append(f"Operational metric '{mname}' is required by incident detection.")
        if lbl and lbl in PROTECTED_METRIC_LABELS:
            reasons.append(f"Dimension '{lbl}' is a protected operational or structural label.")

    elif sig == "logs":
        sev = str(evid.get("severity") or "UNKNOWN").upper()
        tmpl = str(evid.get("normalised_template") or "").lower()
        if sev in PROTECTED_LOG_SEVERITIES:
            reasons.append(f"Log severity '{sev}' is protected.")
        matched = [kw for kw in PROTECTED_LOG_KEYWORDS if kw in tmpl]
        if matched:
            reasons.append(
                f"Protected diagnostic/audit keywords present: {', '.join(matched[:4])}."
            )

    elif sig == "traces":
        cat = str(finding.get("finding_category") or "")
        if "protected" in cat or cat in {
            "protected_technical_error_traces",
            "protected_slow_traces",
            "protected_incomplete_traces",
            "protected_business_decline_traces",
        }:
            reasons.append(f"Trace category '{cat}' is protected from sampling.")

    return len(reasons) > 0, list(dict.fromkeys(reasons))
