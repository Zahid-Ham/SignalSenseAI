"""Metric cardinality, dimension projection, and series-growth analyser."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from app.integrations.prometheus_client import PrometheusClient, build_selector
from app.intelligence.waste_detection.evidence import (
    assess_confidence_band,
    assess_severity_band,
    hash_identifier,
    redact_example,
)
from app.intelligence.waste_detection.models import SignalExecutionResult, WasteFindingDomain
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds


class CardinalityAnalyzer:
    """Analyses Prometheus metric series, label cardinality, and protected dimensions."""

    def __init__(
        self, *, prometheus: PrometheusClient, thresholds: WasteDetectionThresholds
    ) -> None:
        self._prometheus = prometheus
        self._t = thresholds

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
            "Series counts reflect Prometheus active/recent series in the inspected window, "
            "not ingestion byte volume or storage cost.",
            "Dimension reduction projection estimates distinct label combinations only; "
            "removing a label may merge semantically distinct series or alter aggregations.",
        ]

        labels_filter: dict[str, str] = {}
        if service_namespace and service_namespace != "*":
            labels_filter["service_namespace"] = service_namespace
        match_sel = build_selector("", labels_filter) if labels_filter else '{__name__!=""}'

        try:
            series_list, truncated = await self._prometheus.get_series(
                match_sel,
                start=start,
                end=end,
                limit=self._t.max_metric_series_inspected,
            )
        except Exception as exc:
            msg = getattr(exc, "message", type(exc).__name__)
            return SignalExecutionResult(
                signal_type="metrics",
                available=False,
                warnings=[f"Prometheus series discovery failed: {msg}"],
                limitations=limitations,
                summary_stats={"metrics_inspected": 0, "series_inspected": 0},
                findings=[],
            )

        if truncated:
            warnings.append(
                f"Prometheus series result reached the inspection cap of "
                f"{self._t.max_metric_series_inspected} series; findings reflect a bounded sample."
            )

        # Optional historical comparison over equivalent preceding window
        window_delta = end - start
        prev_counts: dict[tuple[str, str, str], int] = {}
        prev_available = False
        if window_delta >= timedelta(minutes=1):
            try:
                prev_series, _ = await self._prometheus.get_series(
                    match_sel,
                    start=start - window_delta,
                    end=start,
                    limit=self._t.max_metric_series_inspected,
                )
                prev_available = len(prev_series) > 0
                for ps in prev_series:
                    pname = ps.get("__name__", "")
                    psvc = ps.get("service_name", "unknown")
                    pns = ps.get("service_namespace", service_namespace or "default")
                    if pname:
                        prev_counts[(pns, psvc, pname)] = prev_counts.get((pns, psvc, pname), 0) + 1
            except Exception:
                prev_available = False

        if not prev_available:
            limitations.append(
                "Historical series comparison over the preceding equivalent window was "
                "unavailable or empty; series growth trends could not be verified."
            )

        # Group series by (service_namespace, service_name, metric_name)
        allowed_svcs = set(service_names) if service_names else None
        grouped: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
        for s in series_list:
            mname = s.get("__name__", "")
            if not mname:
                continue
            sname = s.get("service_name", "unknown")
            sns = s.get("service_namespace", service_namespace or "default")
            if allowed_svcs is not None and sname not in allowed_svcs:
                continue
            grouped[(sns, sname, mname)].append(s)

        completeness = "sampled" if truncated else "complete"
        findings: list[WasteFindingDomain] = []
        protected_set = {lbl.lower() for lbl in self._t.protected_metric_labels}
        hint_set = {lbl.lower() for lbl in self._t.high_cardinality_label_hints}

        sorted_groups = sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        inspected_groups = sorted_groups[: self._t.max_metrics_per_analysis]
        if len(sorted_groups) > self._t.max_metrics_per_analysis:
            warnings.append(
                f"Inspected top {self._t.max_metrics_per_analysis} of "
                f"{len(sorted_groups)} metric-service groups."
            )

        for (sns, sname, mname), m_series in inspected_groups:
            series_count = len(m_series)
            sid = f"{sns}/{sname}"
            is_histogram_bucket = mname.endswith("_bucket") and any("le" in s for s in m_series)

            # Collect label distributions
            label_values: dict[str, set[str]] = defaultdict(set)
            label_presence: dict[str, int] = defaultdict(int)
            for s in m_series:
                for k, v in s.items():
                    if k == "__name__":
                        continue
                    label_values[k].add(v)
                    label_presence[k] += 1

            # 1) Label-level cardinality & dimension reduction projection
            sorted_labels = sorted(label_values.items(), key=lambda kv: (-len(kv[1]), kv[0]))[
                : self._t.max_labels_per_metric
            ]

            for lbl, vals in sorted_labels:
                distinct_cnt = len(vals)
                present_cnt = label_presence[lbl]
                if series_count < self._t.metric_min_series_for_cardinality or present_cnt == 0:
                    continue

                # Uniqueness ratio = distinct_label_values / series_containing_label
                uniqueness_ratio = round(distinct_cnt / present_cnt, 4)
                coverage_ratio = round(present_cnt / series_count, 4)
                lbl_lower = lbl.lower()
                is_protected = lbl_lower in protected_set or (
                    is_histogram_bucket and lbl_lower == "le"
                )
                is_hinted = lbl_lower in hint_set

                exceeds_distinct = distinct_cnt >= self._t.label_distinct_values_threshold
                exceeds_ratio = (
                    uniqueness_ratio >= self._t.label_uniqueness_ratio_threshold
                    and coverage_ratio >= self._t.label_min_coverage_ratio
                )
                if not (exceeds_distinct and (exceeds_ratio or is_hinted)):
                    continue

                # Read-only dimension reduction projection: project onto remaining labels
                projected_keys: set[tuple[tuple[str, str], ...]] = set()
                for s in m_series:
                    rem = tuple(sorted((k, v) for k, v in s.items() if k != lbl))
                    projected_keys.add(rem)
                projected_count = len(projected_keys)
                reduction = series_count - projected_count

                sample_redacted = [redact_example(v) for v in sorted(vals)[:3]]
                measurements: dict[str, Any] = {
                    "observed_series_count": series_count,
                    "series_containing_label": present_cnt,
                    "distinct_label_values": distinct_cnt,
                    "uniqueness_ratio": uniqueness_ratio,
                    "uniqueness_denominator": "series_containing_label",
                    "coverage_ratio": coverage_ratio,
                    "projected_series_count_without_label": projected_count,
                    "potential_series_reduction": reduction,
                }
                evidence: dict[str, Any] = {
                    "metric_name": mname,
                    "candidate_label": lbl,
                    "redacted_value_examples": sample_redacted,
                    "is_histogram_bucket": is_histogram_bucket,
                    "is_known_high_cardinality_hint": is_hinted,
                }

                ratio = distinct_cnt / max(1, self._t.label_distinct_values_threshold)
                conf = assess_confidence_band(
                    sample_size=series_count,
                    min_sample_size=self._t.metric_min_series_for_cardinality,
                    completeness=completeness,
                    threshold_ratio=ratio,
                )

                if is_protected:
                    prot_reason = (
                        "Histogram bucket boundary label 'le' is structurally required."
                        if lbl_lower == "le"
                        else f"Label '{lbl}' is in protected operational dimensions."
                    )
                    findings.append(
                        WasteFindingDomain(
                            finding_key=f"metrics:protected:{sid}:{mname}:{lbl}",
                            signal_type="metrics",
                            finding_category="protected_high_cardinality_dimension",
                            service_id=sid,
                            service_name=sname,
                            service_namespace=sns,
                            target_identifier=f"{mname}{{{lbl}}}",
                            title=f"Protected high-cardinality label '{lbl}' on {mname}",
                            explanation=(
                                f"Metric '{mname}' on '{sid}' has {distinct_cnt} distinct values "
                                f"for '{lbl}' across {series_count} series, but '{lbl}' is "
                                f"protected ({prot_reason})."
                            ),
                            observed_measurements=measurements,
                            supporting_evidence=evidence,
                            measurement_units="series",
                            sample_size=series_count,
                            coverage={"inspected_series": series_count, "truncated": truncated},
                            measurement_completeness=completeness,
                            waste_severity="low",
                            confidence=conf,
                            diagnostic_risk="high",
                            protection_status="protected",
                            protection_reasons=[prot_reason],
                            potential_optimisation=None,
                            limitations=limitations,
                        )
                    )
                else:
                    cat = (
                        "potentially_unbounded_dimension" if is_hinted else "high_cardinality_label"
                    )
                    sev = assess_severity_band(ratio)
                    findings.append(
                        WasteFindingDomain(
                            finding_key=f"metrics:{cat}:{sid}:{mname}:{lbl}",
                            signal_type="metrics",
                            finding_category=cat,
                            service_id=sid,
                            service_name=sname,
                            service_namespace=sns,
                            target_identifier=f"{mname}{{{lbl}}}",
                            title=f"High-cardinality label '{lbl}' on {mname}",
                            explanation=(
                                f"Metric '{mname}' on '{sid}' exhibits {distinct_cnt} distinct "
                                f"values for label '{lbl}' across {present_cnt} series "
                                f"(uniqueness ratio {uniqueness_ratio:.2f}). Projecting series "
                                f"without '{lbl}' reduces combinations from {series_count} "
                                f"to {projected_count} (-{reduction} series). Note: projection "
                                "does not prove safe removability without checking queries."
                            ),
                            observed_measurements=measurements,
                            supporting_evidence=evidence,
                            measurement_units="series",
                            sample_size=series_count,
                            coverage={"inspected_series": series_count, "truncated": truncated},
                            measurement_completeness=completeness,
                            waste_severity=sev,
                            confidence=conf,
                            diagnostic_risk="medium",
                            protection_status="eligible_for_review",
                            protection_reasons=[],
                            potential_optimisation=(
                                f"Review whether label '{lbl}' on '{mname}' can be dropped, "
                                "bounded, or aggregated before export."
                            ),
                            limitations=limitations,
                        )
                    )

            # 2) Metric-level excessive series count (skip histogram buckets)
            if series_count >= self._t.metric_high_series_threshold and not is_histogram_bucket:
                ratio = series_count / max(1, self._t.metric_high_series_threshold)
                cat = (
                    "excessive_observed_series_count"
                    if series_count >= self._t.metric_excessive_series_threshold
                    else "excessive_observed_series_count"
                )
                findings.append(
                    WasteFindingDomain(
                        finding_key=f"metrics:series_count:{sid}:{mname}:{hash_identifier(mname)}",
                        signal_type="metrics",
                        finding_category=cat,
                        service_id=sid,
                        service_name=sname,
                        service_namespace=sns,
                        target_identifier=mname,
                        title=f"Elevated series count ({series_count}) for {mname}",
                        explanation=(
                            f"Metric '{mname}' on '{sid}' has {series_count} observed series "
                            f"(threshold {self._t.metric_high_series_threshold})."
                        ),
                        observed_measurements={
                            "observed_series_count": series_count,
                            "distinct_labels_count": len(label_values),
                        },
                        supporting_evidence={
                            "metric_name": mname,
                            "top_labels_by_cardinality": [
                                {"label": k, "distinct_values": len(v)}
                                for k, v in sorted_labels[:5]
                            ],
                        },
                        measurement_units="series",
                        sample_size=series_count,
                        coverage={"inspected_series": series_count, "truncated": truncated},
                        measurement_completeness=completeness,
                        waste_severity=assess_severity_band(ratio),
                        confidence=assess_confidence_band(
                            sample_size=series_count,
                            min_sample_size=self._t.metric_min_series_for_cardinality,
                            completeness=completeness,
                            threshold_ratio=ratio,
                        ),
                        diagnostic_risk="low",
                        protection_status="eligible_for_review",
                        protection_reasons=[],
                        potential_optimisation=(
                            f"Audit label combinations on '{mname}' to confirm all dimensions "
                            "are queried."
                        ),
                        limitations=limitations,
                    )
                )

            # 3) Historical growth comparison when previous window is available
            if prev_available:
                prev_cnt = prev_counts.get((sns, sname, mname), 0)
                delta = series_count - prev_cnt
                if (
                    prev_cnt > 0
                    and delta >= self._t.metric_min_growth_delta
                    and (series_count / prev_cnt) >= self._t.metric_growth_ratio_threshold
                ):
                    growth_ratio = round(series_count / prev_cnt, 2)
                    findings.append(
                        WasteFindingDomain(
                            finding_key=f"metrics:growth:{sid}:{mname}",
                            signal_type="metrics",
                            finding_category="unusual_series_growth",
                            service_id=sid,
                            service_name=sname,
                            service_namespace=sns,
                            target_identifier=mname,
                            title=f"Unusual series growth ({growth_ratio}x) for {mname}",
                            explanation=(
                                f"Metric '{mname}' on '{sid}' grew from {prev_cnt} series in the "
                                f"preceding equivalent window to {series_count} series (+{delta})."
                            ),
                            observed_measurements={
                                "previous_window_series": prev_cnt,
                                "current_window_series": series_count,
                                "series_delta": delta,
                                "growth_ratio": growth_ratio,
                            },
                            supporting_evidence={"metric_name": mname},
                            measurement_units="series",
                            sample_size=series_count,
                            coverage={"inspected_series": series_count, "truncated": truncated},
                            measurement_completeness=completeness,
                            waste_severity=assess_severity_band(growth_ratio),
                            confidence="medium",
                            diagnostic_risk="medium",
                            protection_status="eligible_for_review",
                            protection_reasons=[],
                            potential_optimisation=(
                                f"Investigate recent label value expansion on '{mname}'."
                            ),
                            limitations=limitations,
                        )
                    )

        return SignalExecutionResult(
            signal_type="metrics",
            available=True,
            warnings=warnings,
            limitations=limitations,
            summary_stats={
                "metrics_inspected": len(inspected_groups),
                "series_inspected": len(series_list),
                "series_truncated": truncated,
                "previous_window_compared": prev_available,
            },
            findings=findings,
        )
