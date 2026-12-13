"""Repetitive log-pattern detection and diagnostic log protection analyser."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any

from app.integrations.loki_client import LokiClient
from app.intelligence.waste_detection.evidence import (
    assess_confidence_band,
    assess_severity_band,
)
from app.intelligence.waste_detection.log_normalizer import (
    compute_template_id,
    normalise_log_message,
)
from app.intelligence.waste_detection.models import SignalExecutionResult, WasteFindingDomain
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds


class LogPatternAnalyzer:
    """Analyses Loki log volume aggregations and bounded log samples for repetitive templates."""

    def __init__(self, *, loki: LokiClient, thresholds: WasteDetectionThresholds) -> None:
        self._loki = loki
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
            "Template analysis operates on bounded retrieved log samples from Loki, "
            "not the entire stored log population.",
            "Retrieved message payload bytes measure raw UTF-8 text of sampled lines only; "
            "they are not compressed Loki storage bytes or billing volume.",
        ]

        window_seconds = max(60, int((end - start).total_seconds()))
        ns_arg = None if service_namespace in {None, "*"} else service_namespace

        # 1) Exact LogQL aggregation by service and severity where supported
        backend_totals_by_service: dict[str, float] = defaultdict(float)
        backend_totals_by_severity: dict[str, float] = defaultdict(float)
        try:
            svc_counts = await self._loki.count_logs(
                window_seconds=window_seconds,
                service_namespace=ns_arg,
                group_by=["service_name"],
                eval_time=end,
            )
            for item in svc_counts:
                sname = item.get("metric", {}).get("service_name")
                val = item.get("value")
                if sname and val is not None:
                    backend_totals_by_service[sname] += float(val)

            sev_counts = await self._loki.count_logs(
                window_seconds=window_seconds,
                service_namespace=ns_arg,
                group_by=["severity_text"],
                eval_time=end,
            )
            for item in sev_counts:
                sev = item.get("metric", {}).get("severity_text") or "UNKNOWN"
                val = item.get("value")
                if val is not None:
                    backend_totals_by_severity[str(sev).upper()] += float(val)
        except Exception as exc:
            msg = getattr(exc, "message", type(exc).__name__)
            return SignalExecutionResult(
                signal_type="logs",
                available=False,
                warnings=[f"Loki aggregation unavailable: {msg}"],
                limitations=limitations,
                summary_stats={"log_records_inspected": 0, "log_templates_identified": 0},
                findings=[],
            )

        # 2) Bounded log sample retrieval
        entries: list[dict[str, Any]] = []
        truncated = False
        try:
            if service_names and len(service_names) == 1:
                res = await self._loki.query_logs(
                    start=start,
                    end=end,
                    service_namespace=ns_arg,
                    service_name=service_names[0],
                    limit=self._t.max_log_records_retrieved,
                )
            else:
                res = await self._loki.query_logs(
                    start=start,
                    end=end,
                    service_namespace=ns_arg,
                    limit=self._t.max_log_records_retrieved,
                )
            entries = res.get("records", [])
            truncated = bool(res.get("truncated", False))
        except Exception as exc:
            msg = getattr(exc, "message", type(exc).__name__)
            warnings.append(f"Loki sample retrieval failed: {msg}")

        allowed_svcs = set(service_names) if service_names else None
        filtered_entries = [
            e for e in entries if allowed_svcs is None or e.get("service_name") in allowed_svcs
        ]

        if truncated:
            warnings.append(
                f"Loki log retrieval reached the cap of {self._t.max_log_records_retrieved} "
                "entries; template frequencies reflect the retrieved sample."
            )

        inspected_count = len(filtered_entries)
        if inspected_count < self._t.log_min_sample_size:
            return SignalExecutionResult(
                signal_type="logs",
                available=True,
                warnings=warnings,
                limitations=limitations,
                summary_stats={
                    "log_records_inspected": inspected_count,
                    "log_templates_identified": 0,
                    "backend_totals_by_service": dict(backend_totals_by_service),
                    "backend_totals_by_severity": dict(backend_totals_by_severity),
                },
                findings=[],
            )

        # Group by (service_namespace, service_name, severity, template, operation, outcome)
        groups: dict[tuple[str, str, str, str, str, str], dict[str, Any]] = {}
        for entry in filtered_entries:
            sname = str(entry.get("service_name") or "unknown")
            sns = str(entry.get("service_namespace") or ns_arg or "default")
            sev = str(entry.get("severity") or "UNKNOWN").upper()
            raw_msg = str(entry.get("message") or "")
            labels = entry.get("labels") or {}
            op = str(entry.get("operation") or labels.get("operation") or "")
            outcome = str(entry.get("outcome") or labels.get("outcome") or "")
            noise_type = str(labels.get("noise_type") or "")
            template = normalise_log_message(raw_msg)
            gkey = (sns, sname, sev, template, op, outcome)
            grp = groups.get(gkey)
            if grp is None:
                grp = {
                    "count": 0,
                    "raw_messages": set(),
                    "payload_bytes": 0,
                    "timestamps": [],
                    "noise_type": noise_type,
                    "exception_type": labels.get("exception.type") or labels.get("error_type"),
                }
                groups[gkey] = grp
            grp["count"] += 1
            if len(grp["raw_messages"]) < 50:
                grp["raw_messages"].add(raw_msg[:256])
            grp["payload_bytes"] += len(raw_msg.encode("utf-8"))
            if entry.get("timestamp"):
                grp["timestamps"].append(entry["timestamp"])

        completeness = "sampled" if truncated else "complete"
        protected_sevs = {s.upper() for s in self._t.protected_log_severities}
        protected_kws = [k.lower() for k in self._t.protected_log_keywords]
        findings: list[WasteFindingDomain] = []

        for (sns, sname, sev, template, op, outcome), grp in sorted(
            groups.items(), key=lambda kv: (-kv[1]["count"], kv[0])
        ):
            occ = grp["count"]
            share = round(occ / inspected_count, 4)
            repeated_beyond_first = max(0, occ - 1)
            if occ < self._t.log_min_group_occurrences:
                continue
            if (
                share < self._t.log_repetition_share_threshold
                and occ < self._t.log_high_repetition_count
            ):
                continue

            sid = f"{sns}/{sname}"
            tid = compute_template_id(
                service_id=sid, severity=sev, template=template, operation=op, outcome=outcome
            )
            lower_tmpl = template.lower()
            lower_outcome = outcome.lower()

            # Check diagnostic protection rules
            prot_reasons: list[str] = []
            if sev in protected_sevs:
                prot_reasons.append(f"Severity '{sev}' is protected for diagnostic visibility.")
            if grp["exception_type"]:
                prot_reasons.append(f"Exception metadata present ({grp['exception_type']}).")
            matched_kws = [kw for kw in protected_kws if kw in lower_tmpl or kw in lower_outcome]
            if matched_kws:
                prot_reasons.append(
                    f"Diagnostic/audit/error keywords present: {', '.join(matched_kws[:4])}."
                )

            is_explicit_noise = (
                grp["noise_type"] == "repetitive_log" or "demo_noise_repetitive_log" in lower_tmpl
            )

            measurements: dict[str, Any] = {
                "group_occurrences_in_sample": occ,
                "inspected_log_records": inspected_count,
                "repeated_beyond_first": repeated_beyond_first,
                "share_of_inspected_logs": share,
                "distinct_raw_messages_in_sample": len(grp["raw_messages"]),
                "sampled_payload_bytes": grp["payload_bytes"],
                "backend_service_total_logs": backend_totals_by_service.get(sname),
            }
            evidence: dict[str, Any] = {
                "template_id": tid,
                "normalised_template": template,
                "severity": sev,
                "operation": op or None,
                "outcome": outcome or None,
                "is_explicit_demo_noise": is_explicit_noise,
            }

            ratio = max(
                share / max(0.01, self._t.log_repetition_share_threshold),
                occ / max(1, self._t.log_high_repetition_count),
            )
            conf = assess_confidence_band(
                sample_size=inspected_count,
                min_sample_size=self._t.log_min_sample_size,
                completeness=completeness,
                threshold_ratio=ratio,
            )

            if prot_reasons:
                findings.append(
                    WasteFindingDomain(
                        finding_key=f"logs:protected:{sid}:{tid}",
                        signal_type="logs",
                        finding_category="protected_repetitive_diagnostic_log",
                        service_id=sid,
                        service_name=sname,
                        service_namespace=sns,
                        target_identifier=f"{sev}:{tid}",
                        title=f"Protected repetitive {sev} log pattern on {sname}",
                        explanation=(
                            f"Log template '{template[:120]}' on '{sid}' appeared {occ} times "
                            f"({share * 100:.1f}% of {inspected_count} inspected records), but is "
                            f"protected ({'; '.join(prot_reasons)})."
                        ),
                        observed_measurements=measurements,
                        supporting_evidence=evidence,
                        measurement_units="log_records",
                        sample_size=inspected_count,
                        coverage={"inspected_records": inspected_count, "truncated": truncated},
                        measurement_completeness=completeness,
                        waste_severity="low",
                        confidence=conf,
                        diagnostic_risk="high",
                        protection_status="protected",
                        protection_reasons=prot_reasons,
                        potential_optimisation=None,
                        limitations=limitations,
                    )
                )
            else:
                cat = (
                    "explicit_demo_noise_log"
                    if is_explicit_noise
                    else "repetitive_low_value_log_pattern"
                )
                findings.append(
                    WasteFindingDomain(
                        finding_key=f"logs:repetitive:{sid}:{tid}",
                        signal_type="logs",
                        finding_category=cat,
                        service_id=sid,
                        service_name=sname,
                        service_namespace=sns,
                        target_identifier=f"{sev}:{tid}",
                        title=f"Repetitive {sev} log pattern ({occ}x) on {sname}",
                        explanation=(
                            f"Normalised {sev} log template '{template[:120]}' on '{sid}' "
                            f"occurred {occ} times in {inspected_count} inspected records "
                            f"({share * 100:.1f}% share, {repeated_beyond_first} repeated beyond "
                            f"first, {grp['payload_bytes']} UTF-8 sample bytes)."
                        ),
                        observed_measurements=measurements,
                        supporting_evidence=evidence,
                        measurement_units="log_records",
                        sample_size=inspected_count,
                        coverage={"inspected_records": inspected_count, "truncated": truncated},
                        measurement_completeness=completeness,
                        waste_severity=assess_severity_band(ratio),
                        confidence=conf,
                        diagnostic_risk="low" if is_explicit_noise else "medium",
                        protection_status="eligible_for_review",
                        protection_reasons=[],
                        potential_optimisation=(
                            f"Consider rate-limiting, deduplicating, or suppressing repetitive "
                            f"{sev} template '{tid}' after verifying no audit dependency."
                        ),
                        limitations=limitations,
                    )
                )

        return SignalExecutionResult(
            signal_type="logs",
            available=True,
            warnings=warnings,
            limitations=limitations,
            summary_stats={
                "log_records_inspected": inspected_count,
                "log_templates_identified": len(groups),
                "sample_truncated": truncated,
                "backend_totals_by_service": dict(backend_totals_by_service),
                "backend_totals_by_severity": dict(backend_totals_by_severity),
            },
            findings=findings,
        )
