"""Trace repetition analysis and slow/error/incomplete trace protection."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from app.integrations.collector_client import CollectorClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.waste_detection.evidence import (
    assess_confidence_band,
    assess_severity_band,
)
from app.intelligence.waste_detection.models import SignalExecutionResult, WasteFindingDomain
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds
from app.intelligence.waste_detection.trace_fingerprint import inspect_trace_structure


class TraceWasteAnalyzer:
    """Analyses Tempo traces for repetitive healthy groups while protecting diagnostic traces."""

    def __init__(
        self,
        *,
        tempo: TempoClient,
        collector: CollectorClient | None = None,
        thresholds: WasteDetectionThresholds,
    ) -> None:
        self._tempo = tempo
        self._collector = collector
        self._t = thresholds

    def _classify_trace(
        self,
        *,
        trace_detail: dict[str, Any],
        structure: dict[str, Any],
    ) -> tuple[str, list[str], float | None]:
        """Classify a trace and return (primary_class, protection_reasons, duration_ms)."""
        spans = trace_detail.get("spans", [])
        prot_reasons: list[str] = []

        # Compute root or max span duration_ms
        durations = [float(sp["duration_ms"]) for sp in spans if sp.get("duration_ms") is not None]
        trace_dur_ms = max(durations) if durations else None

        if not structure["is_complete"]:
            prot_reasons.extend(structure["incomplete_reasons"])

        # Inspect span statuses and HTTP / outcome attributes
        has_tech_err = bool(trace_detail.get("has_error"))
        has_5xx = False
        has_business_decline = False
        for sp in spans:
            attrs = sp.get("attributes") or {}
            status_code_attr = attrs.get("http.response.status_code") or attrs.get(
                "http.status_code"
            )
            outcome_attr = str(attrs.get("outcome") or attrs.get("payment.outcome") or "").lower()
            if status_code_attr is not None:
                try:
                    code_int = int(status_code_attr)
                    if code_int >= 500:
                        has_5xx = True
                    elif code_int in {402, 422} or (
                        400 <= code_int < 500 and "decline" in outcome_attr
                    ):
                        has_business_decline = True
                except (TypeError, ValueError):
                    pass
            if "decline" in outcome_attr:
                has_business_decline = True
            if str(sp.get("status_code", "")) == "STATUS_CODE_ERROR" and (
                not has_business_decline or has_5xx
            ):
                has_tech_err = True

        if has_tech_err or has_5xx:
            prot_reasons.append("Trace contains error span status or HTTP 5xx failure.")
        if has_business_decline:
            prot_reasons.append("Trace represents a business decline outcome.")

        root_op = structure["root_operation"]
        slow_limit = self._t.trace_operation_slow_thresholds_ms.get(
            root_op, self._t.trace_slow_threshold_ms
        )
        is_slow = trace_dur_ms is not None and trace_dur_ms >= slow_limit
        if is_slow:
            prot_reasons.append(
                f"Trace duration ({trace_dur_ms:.1f} ms) exceeds slow threshold "
                f"({slow_limit:.1f} ms)."
            )

        if not structure["is_complete"]:
            return "incomplete", prot_reasons, trace_dur_ms
        if has_tech_err or has_5xx:
            return "technical_error", prot_reasons, trace_dur_ms
        if is_slow:
            return "slow", prot_reasons, trace_dur_ms
        if has_business_decline:
            return "business_decline", prot_reasons, trace_dur_ms
        if trace_dur_ms is None:
            prot_reasons.append("Trace duration unavailable; cannot confirm healthy latency.")
            return "unknown", prot_reasons, None
        return "healthy", [], trace_dur_ms

    async def analyze(
        self,
        *,
        start: datetime,
        end: datetime,
        service_names: list[str] | None = None,
        service_namespace: str | None = None,
    ) -> SignalExecutionResult:
        warnings: list[str] = []
        limitations: list[str] = [
            "Trace analysis inspects a bounded Tempo search and full-trace sample, "
            "not the complete trace population.",
            "Collector accepted spans are span counts, not trace counts; "
            "sampling candidate counts apply only to the inspected sample.",
        ]

        ns_arg = None if service_namespace in {None, "*"} else service_namespace
        svc_arg = service_names[0] if service_names and len(service_names) == 1 else None

        try:
            search_res = await self._tempo.search_traces(
                start=start,
                end=end,
                service_name=svc_arg,
                service_namespace=ns_arg,
                limit=self._t.max_trace_search_results,
            )
        except Exception as exc:
            msg = getattr(exc, "message", type(exc).__name__)
            return SignalExecutionResult(
                signal_type="traces",
                available=False,
                warnings=[f"Tempo trace search failed: {msg}"],
                limitations=limitations,
                summary_stats={"traces_inspected": 0, "spans_inspected": 0},
                findings=[],
            )

        search_traces = search_res.get("traces", [])
        search_truncated = bool(search_res.get("truncated", False))
        if search_truncated:
            warnings.append(
                f"Tempo search reached the cap of {self._t.max_trace_search_results} traces."
            )

        # Optional Collector context
        collector_context: dict[str, Any] = {}
        if self._collector is not None:
            try:
                col_stats = await self._collector.get_operational_stats()
                collector_context = {
                    "collector_healthy": col_stats.get("healthy"),
                    "accepted_spans": col_stats.get("accepted_spans"),
                    "exported_spans": col_stats.get("exported_spans"),
                }
            except Exception:
                warnings.append("Collector operational context unavailable during trace analysis.")

        to_fetch = search_traces[: self._t.max_full_traces_retrieved]
        if len(search_traces) > self._t.max_full_traces_retrieved:
            warnings.append(
                f"Retrieved full OTLP details for {self._t.max_full_traces_retrieved} of "
                f"{len(search_traces)} searched traces."
            )

        allowed_svcs = set(service_names) if service_names else None
        inspected_traces = 0
        inspected_spans = 0
        retrieval_failures = 0
        classifications: dict[str, int] = defaultdict(int)
        healthy_groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        protected_groups: dict[tuple[str, str, str], dict[str, Any]] = {}

        for tr_summary in to_fetch:
            if inspected_spans >= self._t.max_spans_inspected:
                warnings.append(
                    "Stopped full-trace inspection at "
                    f"max_spans_inspected={self._t.max_spans_inspected}."
                )
                break
            tid = tr_summary.get("trace_id")
            if not tid:
                continue
            try:
                detail = await self._tempo.get_trace(tid)
            except Exception:
                retrieval_failures += 1
                continue

            spans = detail.get("spans", [])
            inspected_traces += 1
            inspected_spans += len(spans)

            structure = inspect_trace_structure(spans)
            if allowed_svcs is not None and not (set(structure["services"]) & allowed_svcs):
                continue

            cls_label, prot_reasons, dur_ms = self._classify_trace(
                trace_detail=detail, structure=structure
            )
            classifications[cls_label] += 1

            r_svc = structure["root_service"]
            r_op = structure["root_operation"]
            fp = structure["fingerprint"]

            if cls_label == "healthy":
                gkey = (r_svc, r_op, fp)
                grp = healthy_groups.setdefault(
                    gkey,
                    {
                        "count": 0,
                        "durations": [],
                        "span_counts": [],
                        "services": structure["services"],
                    },
                )
                grp["count"] += 1
                if dur_ms is not None:
                    grp["durations"].append(dur_ms)
                grp["span_counts"].append(structure["span_count"])
            else:
                pkey = (r_svc, cls_label, fp)
                pgrp = protected_groups.setdefault(
                    pkey,
                    {
                        "count": 0,
                        "reasons": set(),
                        "root_operation": r_op,
                        "durations": [],
                    },
                )
                pgrp["count"] += 1
                pgrp["reasons"].update(prot_reasons)
                if dur_ms is not None:
                    pgrp["durations"].append(dur_ms)

        if retrieval_failures > 0:
            warnings.append(f"Failed to retrieve {retrieval_failures} full trace(s) from Tempo.")

        completeness = (
            "sampled"
            if (search_truncated or len(search_traces) > len(to_fetch) or retrieval_failures > 0)
            else "complete"
        )
        ns_label = ns_arg or "default"
        findings: list[WasteFindingDomain] = []

        if inspected_traces >= self._t.trace_min_sample_size:
            for (r_svc, r_op, fp), grp in sorted(
                healthy_groups.items(), key=lambda kv: (-kv[1]["count"], kv[0])
            ):
                cnt = grp["count"]
                if cnt < self._t.trace_min_healthy_group_size:
                    continue
                sid = f"{ns_label}/{r_svc}"
                durs = sorted(grp["durations"])
                mean_dur = round(sum(durs) / len(durs), 2) if durs else None
                max_dur = round(max(durs), 2) if durs else None
                ratio = cnt / max(1, self._t.trace_min_healthy_group_size)
                findings.append(
                    WasteFindingDomain(
                        finding_key=f"traces:healthy_rep:{sid}:{fp}",
                        signal_type="traces",
                        finding_category="repetitive_healthy_trace_group",
                        service_id=sid,
                        service_name=r_svc,
                        service_namespace=ns_label,
                        target_identifier=f"{r_op}#{fp[:8]}",
                        title=f"Repetitive healthy trace group ({cnt}x) for {r_op}",
                        explanation=(
                            f"Found {cnt} complete, healthy traces for '{r_op}' on '{sid}' "
                            f"sharing structural fingerprint '{fp}' (mean duration {mean_dur} ms, "
                            f"max {max_dur} ms). Potential sampling candidate in inspected sample."
                        ),
                        observed_measurements={
                            "group_trace_count": cnt,
                            "inspected_traces": inspected_traces,
                            "share_of_inspected_traces": round(cnt / inspected_traces, 4),
                            "mean_duration_ms": mean_dur,
                            "max_duration_ms": max_dur,
                            "span_counts": sorted(set(grp["span_counts"])),
                        },
                        supporting_evidence={
                            "fingerprint": fp,
                            "root_operation": r_op,
                            "services_in_path": grp["services"],
                            "collector_context": collector_context,
                        },
                        measurement_units="traces",
                        sample_size=inspected_traces,
                        coverage={
                            "searched_traces": len(search_traces),
                            "inspected_traces": inspected_traces,
                            "inspected_spans": inspected_spans,
                            "truncated": search_truncated,
                        },
                        measurement_completeness=completeness,
                        waste_severity=assess_severity_band(ratio),
                        confidence=assess_confidence_band(
                            sample_size=inspected_traces,
                            min_sample_size=self._t.trace_min_sample_size,
                            completeness=completeness,
                            threshold_ratio=ratio,
                        ),
                        diagnostic_risk="low",
                        protection_status="eligible_for_review",
                        protection_reasons=[],
                        potential_optimisation=(
                            f"Consider tail/probabilistic sampling review for healthy group "
                            f"'{r_op}' ({fp[:8]}) while keeping error and slow traces at 100%."
                        ),
                        limitations=limitations,
                    )
                )

        # Emit explicit protection findings for error/slow/incomplete/decline trace populations
        for (r_svc, cls_label, fp), pgrp in sorted(
            protected_groups.items(), key=lambda kv: (-kv[1]["count"], kv[0])
        ):
            sid = f"{ns_label}/{r_svc}"
            reasons = sorted(pgrp["reasons"])
            durs = pgrp["durations"]
            findings.append(
                WasteFindingDomain(
                    finding_key=f"traces:protected:{sid}:{cls_label}:{fp}",
                    signal_type="traces",
                    finding_category=f"protected_{cls_label}_traces",
                    service_id=sid,
                    service_name=r_svc,
                    service_namespace=ns_label,
                    target_identifier=f"{pgrp['root_operation']}#{fp[:8]}",
                    title=f"Protected {cls_label.replace('_', ' ')} trace group ({pgrp['count']}x)",
                    explanation=(
                        f"{pgrp['count']} trace(s) for '{pgrp['root_operation']}' on '{sid}' "
                        f"were classified as '{cls_label}' and protected from sampling "
                        f"({'; '.join(reasons[:2])})."
                    ),
                    observed_measurements={
                        "group_trace_count": pgrp["count"],
                        "inspected_traces": inspected_traces,
                        "max_duration_ms": round(max(durs), 2) if durs else None,
                    },
                    supporting_evidence={
                        "classification": cls_label,
                        "fingerprint": fp,
                        "root_operation": pgrp["root_operation"],
                    },
                    measurement_units="traces",
                    sample_size=inspected_traces,
                    coverage={
                        "searched_traces": len(search_traces),
                        "inspected_traces": inspected_traces,
                        "truncated": search_truncated,
                    },
                    measurement_completeness=completeness,
                    waste_severity="low",
                    confidence="high" if cls_label in {"technical_error", "slow"} else "medium",
                    diagnostic_risk="high",
                    protection_status="protected",
                    protection_reasons=reasons,
                    potential_optimisation=None,
                    limitations=limitations,
                )
            )

        return SignalExecutionResult(
            signal_type="traces",
            available=True,
            warnings=warnings,
            limitations=limitations,
            summary_stats={
                "traces_searched": len(search_traces),
                "traces_inspected": inspected_traces,
                "spans_inspected": inspected_spans,
                "healthy_traces": classifications.get("healthy", 0),
                "protected_traces": inspected_traces - classifications.get("healthy", 0),
                "classifications": dict(classifications),
                "repetitive_healthy_groups": sum(
                    1
                    for grp in healthy_groups.values()
                    if grp["count"] >= self._t.trace_min_healthy_group_size
                ),
            },
            findings=findings,
        )
