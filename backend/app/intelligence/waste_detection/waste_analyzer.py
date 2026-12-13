"""Unified multi-signal telemetry waste detection engine."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from app.integrations.collector_client import CollectorClient
from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient
from app.integrations.tempo_client import TempoClient
from app.intelligence.waste_detection.cardinality_analyzer import CardinalityAnalyzer
from app.intelligence.waste_detection.log_pattern_analyzer import LogPatternAnalyzer
from app.intelligence.waste_detection.models import (
    AnalysisRunSummaryDomain,
    AnalysisStatus,
    SignalExecutionResult,
    SignalType,
    WasteFindingDomain,
)
from app.intelligence.waste_detection.thresholds import WasteDetectionThresholds
from app.intelligence.waste_detection.trace_waste_analyzer import TraceWasteAnalyzer


class WasteAnalyzer:
    """Coordinates metrics, logs, and traces waste analysers with partial-failure resilience."""

    def __init__(
        self,
        *,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
        collector: CollectorClient | None = None,
        thresholds: WasteDetectionThresholds | None = None,
    ) -> None:
        self._t = thresholds or WasteDetectionThresholds()
        self._cardinality = CardinalityAnalyzer(prometheus=prometheus, thresholds=self._t)
        self._logs = LogPatternAnalyzer(loki=loki, thresholds=self._t)
        self._traces = TraceWasteAnalyzer(tempo=tempo, collector=collector, thresholds=self._t)

    async def analyze(
        self,
        *,
        start: datetime,
        end: datetime,
        window_preset: str | None = None,
        signals: list[SignalType] | None = None,
        service_names: list[str] | None = None,
        service_namespace: str | None = None,
        timeout_seconds: float | None = None,
    ) -> AnalysisRunSummaryDomain:
        requested_signals: list[SignalType] = list(
            dict.fromkeys(signals or ["metrics", "logs", "traces"])
        )
        started_at = datetime.now(UTC)
        t0 = time.perf_counter()
        deadline = timeout_seconds or self._t.analysis_timeout_seconds

        tasks: dict[SignalType, asyncio.Task[SignalExecutionResult]] = {}
        if "metrics" in requested_signals:
            tasks["metrics"] = asyncio.create_task(
                self._cardinality.analyze(
                    start=start,
                    end=end,
                    service_names=service_names,
                    service_namespace=service_namespace,
                )
            )
        if "logs" in requested_signals:
            tasks["logs"] = asyncio.create_task(
                self._logs.analyze(
                    start=start,
                    end=end,
                    service_names=service_names,
                    service_namespace=service_namespace,
                )
            )
        if "traces" in requested_signals:
            tasks["traces"] = asyncio.create_task(
                self._traces.analyze(
                    start=start,
                    end=end,
                    service_names=service_names,
                    service_namespace=service_namespace,
                )
            )

        warnings: list[str] = []
        results: dict[SignalType, SignalExecutionResult] = {}
        timed_out = False

        try:
            done, pending = await asyncio.wait(tasks.values(), timeout=deadline)
            if pending:
                timed_out = True
                warnings.append(
                    f"Analysis deadline ({deadline}s) exceeded; "
                    f"{len(pending)} signal task(s) cancelled."
                )
                for p in pending:
                    p.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

            for sig, task in tasks.items():
                if task in done and not task.cancelled():
                    exc = task.exception()
                    if exc is not None:
                        msg = getattr(exc, "message", type(exc).__name__)
                        warnings.append(f"{sig} analyser failed: {msg}")
                        results[sig] = SignalExecutionResult(
                            signal_type=sig, available=False, warnings=[msg]
                        )
                    else:
                        results[sig] = task.result()
                else:
                    results[sig] = SignalExecutionResult(
                        signal_type=sig,
                        available=False,
                        warnings=[f"{sig} analyser timed out before completion."],
                    )
        except asyncio.CancelledError:
            for task in tasks.values():
                task.cancel()
            raise

        source_availability: dict[str, str] = {}
        analysed_signals: list[SignalType] = []
        raw_findings: list[WasteFindingDomain] = []
        signal_stats: dict[str, Any] = {}

        for sig in requested_signals:
            res = results.get(sig)
            if res is None or not res.available:
                source_availability[sig] = "unavailable"
                if res is not None:
                    warnings.extend(res.warnings)
            else:
                source_availability[sig] = "available"
                analysed_signals.append(sig)
                warnings.extend(res.warnings)
                raw_findings.extend(res.findings)
                signal_stats[sig] = res.summary_stats

        # Deduplicate equivalent findings by finding_key; protection takes precedence
        deduped: dict[str, WasteFindingDomain] = {}
        for f in raw_findings:
            existing = deduped.get(f.finding_key)
            if (
                existing is None
                or f.protection_status == "protected"
                and existing.protection_status != "protected"
            ):
                deduped[f.finding_key] = f

        findings = sorted(
            deduped.values(),
            key=lambda x: (
                0 if x.protection_status == "eligible_for_review" else 1,
                x.signal_type,
                x.service_id,
                x.finding_key,
            ),
        )

        if not analysed_signals:
            status: AnalysisStatus = "failed"
        elif len(analysed_signals) < len(requested_signals) or timed_out:
            status = "partial"
        else:
            status = "completed"

        services_analysed = sorted(
            {f.service_id for f in findings}
            | ({f"{service_namespace or 'default'}/{s}" for s in (service_names or [])})
        )

        by_signal: dict[str, int] = {}
        by_category: dict[str, int] = {}
        by_confidence: dict[str, int] = {}
        protected_count = 0
        candidate_count = 0
        insufficient_count = 0

        for f in findings:
            by_signal[f.signal_type] = by_signal.get(f.signal_type, 0) + 1
            by_category[f.finding_category] = by_category.get(f.finding_category, 0) + 1
            by_confidence[f.confidence] = by_confidence.get(f.confidence, 0) + 1
            if f.protection_status == "protected":
                protected_count += 1
            elif f.protection_status == "eligible_for_review":
                candidate_count += 1
            elif f.protection_status == "insufficient_evidence":
                insufficient_count += 1

        completed_at = datetime.now(UTC)
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        summary_metrics: dict[str, Any] = {
            "services_analysed_count": len(services_analysed),
            "signals_requested": requested_signals,
            "signals_analysed": analysed_signals,
            "signal_stats": signal_stats,
            "findings_by_signal": by_signal,
            "findings_by_category": by_category,
            "findings_by_confidence": by_confidence,
            "protected_observations": protected_count,
            "optimisation_candidates": candidate_count,
            "insufficient_evidence_observations": insufficient_count,
        }

        return AnalysisRunSummaryDomain(
            analysis_type="waste_detection",
            requested_signals=requested_signals,
            analysed_signals=analysed_signals,
            requested_services=service_names or [],
            services_analysed=services_analysed,
            window_start=start,
            window_end=end,
            window_preset=window_preset,
            algorithm_version=self._t.algorithm_version,
            config_fingerprint=self._t.config_fingerprint(),
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            status=status,
            source_availability=source_availability,
            summary_metrics=summary_metrics,
            findings=findings,
            warnings=list(dict.fromkeys(warnings)),
            error_message=(
                "All requested observability sources were unavailable or failed."
                if status == "failed"
                else None
            ),
        )
