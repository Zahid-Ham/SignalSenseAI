"""Telemetry volume and quantity estimation with explicit provenance."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.integrations.loki_client import LokiClient
from app.integrations.prometheus_client import PrometheusClient, build_selector
from app.integrations.tempo_client import TempoClient
from app.intelligence.cost_estimation.models import (
    MeasurementProvenance,
    VolumeEstimateBundle,
)
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.units import to_decimal
from app.services.inventory_service import is_valid_service_name


class VolumeEstimator:
    """Retrieves and qualifies telemetry quantities from Prometheus, Loki, and Tempo."""

    def __init__(
        self,
        *,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
    ) -> None:
        self._prometheus = prometheus
        self._loki = loki
        self._tempo = tempo

    async def estimate(
        self,
        *,
        start: datetime,
        end: datetime,
        pricing: PricingProfileSpec,
        service_namespace: str | None = None,
    ) -> VolumeEstimateBundle:
        obs_seconds = max(Decimal("1"), Decimal(str(int((end - start).total_seconds()))))
        window_secs = max(60, int(obs_seconds))
        ns_arg = None if service_namespace in {None, "*"} else service_namespace

        prom_task = self._collect_metrics(start, end, window_secs, ns_arg, obs_seconds, pricing)
        loki_task = self._collect_logs(start, end, window_secs, ns_arg, pricing)
        tempo_task = self._collect_traces(start, end, window_secs, ns_arg, pricing)

        prom_res, loki_res, tempo_res = await asyncio.gather(
            prom_task, loki_task, tempo_task, return_exceptions=True
        )

        provenance: list[MeasurementProvenance] = []
        warnings: list[str] = []

        if obs_seconds < Decimal("300"):
            warnings.append(
                f"Short observation window ({obs_seconds}s); steady-rate daily/monthly "
                "projections amplify short bursts and are not production forecasts."
            )

        # Metrics
        metrics_ok = False
        active_series_total: int | None = None
        active_series_by_service: dict[str, int] = {}
        metric_samples_obs: Decimal | None = None
        metric_samples_by_svc: dict[str, Decimal] = {}
        if isinstance(prom_res, Exception):
            err_msg = getattr(prom_res, "message", type(prom_res).__name__)
            warnings.append(f"Prometheus volume unavailable: {err_msg}")
            provenance.append(
                MeasurementProvenance(
                    signal="metrics",
                    service_scope="all",
                    measurement_name="active_series_and_samples",
                    value=None,
                    unit="series",
                    window_start=start,
                    window_end=end,
                    source_backend="prometheus",
                    method="unavailable",
                    provenance_category="unavailable",
                    completeness="unavailable",
                    confidence="low",
                    warnings=[str(prom_res)],
                )
            )
        else:
            metrics_ok = True
            active_series_total = prom_res["active_series_total"]
            active_series_by_service = prom_res["active_series_by_service"]
            metric_samples_obs = prom_res["metric_samples_observed"]
            metric_samples_by_svc = prom_res["metric_samples_by_service"]
            provenance.extend(prom_res["provenance"])
            warnings.extend(prom_res["warnings"])

        # Logs
        logs_ok = False
        log_records_obs: Decimal | None = None
        log_records_by_svc: dict[str, Decimal] = {}
        log_bytes_obs: Decimal | None = None
        log_bytes_by_svc: dict[str, Decimal] = {}
        if isinstance(loki_res, Exception):
            warnings.append(
                f"Loki volume unavailable: {getattr(loki_res, 'message', type(loki_res).__name__)}"
            )
            provenance.append(
                MeasurementProvenance(
                    signal="logs",
                    service_scope="all",
                    measurement_name="log_records_and_bytes",
                    value=None,
                    unit="records",
                    window_start=start,
                    window_end=end,
                    source_backend="loki",
                    method="unavailable",
                    provenance_category="unavailable",
                    completeness="unavailable",
                    confidence="low",
                    warnings=[str(loki_res)],
                )
            )
        else:
            logs_ok = True
            log_records_obs = loki_res["log_records_observed"]
            log_records_by_svc = loki_res["log_records_by_service"]
            log_bytes_obs = loki_res["log_bytes_observed"]
            log_bytes_by_svc = loki_res["log_bytes_by_service"]
            provenance.extend(loki_res["provenance"])
            warnings.extend(loki_res["warnings"])

        # Traces
        traces_ok = False
        accepted_spans_obs: Decimal | None = None
        exported_spans_obs: Decimal | None = None
        spans_by_svc: dict[str, Decimal] = {}
        trace_bytes_obs: Decimal | None = None
        trace_bytes_by_svc: dict[str, Decimal] = {}
        if isinstance(tempo_res, Exception):
            err_msg = getattr(tempo_res, "message", type(tempo_res).__name__)
            warnings.append(f"Trace volume unavailable: {err_msg}")
            provenance.append(
                MeasurementProvenance(
                    signal="traces",
                    service_scope="all",
                    measurement_name="spans_and_bytes",
                    value=None,
                    unit="spans",
                    window_start=start,
                    window_end=end,
                    source_backend="tempo",
                    method="unavailable",
                    provenance_category="unavailable",
                    completeness="unavailable",
                    confidence="low",
                    warnings=[str(tempo_res)],
                )
            )
        else:
            traces_ok = True
            accepted_spans_obs = tempo_res["accepted_spans_observed"]
            exported_spans_obs = tempo_res["exported_spans_observed"]
            spans_by_svc = tempo_res["spans_by_service"]
            trace_bytes_obs = tempo_res["trace_bytes_observed"]
            trace_bytes_by_svc = tempo_res["trace_bytes_by_service"]
            provenance.extend(tempo_res["provenance"])
            warnings.extend(tempo_res["warnings"])

        return VolumeEstimateBundle(
            window_start=start,
            window_end=end,
            observation_seconds=obs_seconds,
            provenance=provenance,
            metrics_available=metrics_ok,
            logs_available=logs_ok,
            traces_available=traces_ok,
            active_series_total=active_series_total,
            active_series_by_service=active_series_by_service,
            metric_samples_observed=metric_samples_obs,
            metric_samples_by_service=metric_samples_by_svc,
            log_records_observed=log_records_obs,
            log_records_by_service=log_records_by_svc,
            log_estimated_bytes_observed=log_bytes_obs,
            log_estimated_bytes_by_service=log_bytes_by_svc,
            accepted_spans_observed=accepted_spans_obs,
            exported_spans_observed=exported_spans_obs,
            spans_by_service=spans_by_svc,
            trace_estimated_bytes_observed=trace_bytes_obs,
            trace_estimated_bytes_by_service=trace_bytes_by_svc,
            warnings=list(dict.fromkeys(warnings)),
        )

    async def _collect_metrics(
        self,
        start: datetime,
        end: datetime,
        window_secs: int,
        ns_arg: str | None,
        obs_seconds: Decimal,
        pricing: PricingProfileSpec,
    ) -> dict[str, Any]:
        labels_filter = {"service_namespace": ns_arg} if ns_arg else {}
        sel = build_selector("", labels_filter) if labels_filter else '{__name__!=""}'
        series_list, truncated = await self._prometheus.get_series(
            sel, start=start, end=end, limit=2000
        )

        by_svc: dict[str, int] = defaultdict(int)
        for s in series_list:
            sname = s.get("service_name")
            if not is_valid_service_name(sname):
                continue
            sns = s.get("service_namespace", ns_arg or "default")
            by_svc[f"{sns}/{sname}"] += 1

        total_series = len(series_list)
        warnings: list[str] = []
        if truncated:
            warnings.append("Metric series inspection reached 2000-series cap.")

        # Query Collector accepted metric points increase if available; otherwise model from series
        samples_obs: Decimal | None = None
        sample_method = "derived_from_counters"
        try:
            q = (
                "sum(increase(otelcol_receiver_accepted_metric_points"
                f'{{job="otel-collector-internal"}}[{window_secs}s]))'
            )
            res = await self._prometheus.query_instant(q, eval_time=end)
            series = res.get("series", [])
            if series and series[0]["samples"][0]["value"] is not None:
                samples_obs = max(Decimal("0"), to_decimal(series[0]["samples"][0]["value"]))
        except Exception:
            samples_obs = None

        if samples_obs is None:
            sample_method = "configured_assumption"
            scrapes = obs_seconds / Decimal(str(pricing.metric_scrape_interval_seconds))
            samples_obs = Decimal(str(total_series)) * scrapes

        samples_by_svc: dict[str, Decimal] = {}
        attr_denom = sum(by_svc.values())
        if attr_denom > 0:
            for sid, cnt in by_svc.items():
                samples_by_svc[sid] = (samples_obs * Decimal(cnt)) / Decimal(attr_denom)

        prov = [
            MeasurementProvenance(
                signal="metrics",
                service_scope="all",
                measurement_name="active_metric_series",
                value=Decimal(total_series),
                unit="series",
                window_start=start,
                window_end=end,
                source_backend="prometheus",
                method="/api/v1/series",
                provenance_category="sample_based_estimate" if truncated else "directly_measured",
                sample_size=total_series,
                completeness="partial" if truncated else "complete",
                confidence="medium" if truncated else "high",
            ),
            MeasurementProvenance(
                signal="metrics",
                service_scope="all",
                measurement_name="ingested_metric_points",
                value=samples_obs,
                unit="points",
                window_start=start,
                window_end=end,
                source_backend="prometheus",
                method="increase(otelcol_receiver_accepted_metric_points)"
                if sample_method == "derived_from_counters"
                else "series_count * (window / scrape_interval)",
                provenance_category=sample_method,  # type: ignore[arg-type]
                completeness="complete" if sample_method == "derived_from_counters" else "partial",
                confidence="medium",
                assumptions=[
                    "Per-service sample share is allocated proportionally to observed series count."
                ],
            ),
        ]
        return {
            "active_series_total": total_series,
            "active_series_by_service": dict(by_svc),
            "metric_samples_observed": samples_obs,
            "metric_samples_by_service": samples_by_svc,
            "provenance": prov,
            "warnings": warnings,
        }

    async def _collect_logs(
        self,
        start: datetime,
        end: datetime,
        window_secs: int,
        ns_arg: str | None,
        pricing: PricingProfileSpec,
    ) -> dict[str, Any]:
        counts = await self._loki.count_logs(
            window_seconds=window_secs,
            service_namespace=ns_arg,
            group_by=["service_namespace", "service_name"],
            eval_time=end,
        )
        by_svc: dict[str, Decimal] = defaultdict(Decimal)
        total_records = Decimal("0")
        for item in counts:
            m = item.get("metric", {})
            sname = m.get("service_name")
            val = item.get("value")
            if is_valid_service_name(sname) and val is not None:
                sid = f"{m.get('service_namespace', ns_arg or 'default')}/{sname}"
                dval = max(Decimal("0"), to_decimal(val))
                by_svc[sid] += dval
                total_records += dval

        # Sample payload size to estimate bytes per log record (not vendor billing bytes)
        sample_res = await self._loki.query_logs(
            start=start, end=end, service_namespace=ns_arg, limit=200
        )
        records = sample_res.get("records", [])
        sample_bytes = int(sample_res.get("retrieved_payload_bytes", 0))
        if records:
            mean_msg_bytes = Decimal(sample_bytes) / Decimal(len(records))
        else:
            mean_msg_bytes = Decimal("120")

        bytes_per_record = mean_msg_bytes + Decimal(pricing.log_metadata_overhead_bytes)
        total_bytes = total_records * bytes_per_record
        bytes_by_svc = {sid: cnt * bytes_per_record for sid, cnt in by_svc.items()}

        warnings: list[str] = []
        if not records and total_records > Decimal("0"):
            warnings.append("No log sample lines returned; used 120-byte fallback message size.")

        prov = [
            MeasurementProvenance(
                signal="logs",
                service_scope="all",
                measurement_name="log_records_count",
                value=total_records,
                unit="records",
                window_start=start,
                window_end=end,
                source_backend="loki",
                method="sum by (service_namespace, service_name) (count_over_time(...))",
                provenance_category="derived_from_counters",
                completeness="complete",
                confidence="high",
            ),
            MeasurementProvenance(
                signal="logs",
                service_scope="all",
                measurement_name="estimated_log_ingestion_bytes",
                value=total_bytes,
                unit="bytes",
                window_start=start,
                window_end=end,
                source_backend="loki",
                method="log_records * (sampled_mean_utf8_bytes + metadata_overhead)",
                provenance_category="sample_based_estimate",
                sample_size=len(records),
                completeness="partial",
                confidence="medium" if records else "low",
                assumptions=[
                    f"Mean sampled UTF-8 message bytes={mean_msg_bytes:.1f}, "
                    f"configured metadata overhead={pricing.log_metadata_overhead_bytes} B/record.",
                    "Represents estimated uncompressed payload, not vendor billing bytes.",
                ],
            ),
        ]
        return {
            "log_records_observed": total_records,
            "log_records_by_service": dict(by_svc),
            "log_bytes_observed": total_bytes,
            "log_bytes_by_service": bytes_by_svc,
            "provenance": prov,
            "warnings": warnings,
        }

    async def _collect_traces(
        self,
        start: datetime,
        end: datetime,
        window_secs: int,
        ns_arg: str | None,
        pricing: PricingProfileSpec,
    ) -> dict[str, Any]:
        # Verify Tempo reachability & bounded search for per-service span share
        search = await self._tempo.search_traces(
            start=start, end=end, service_namespace=ns_arg, limit=50
        )
        traces_found = search.get("traces", [])

        # Query Collector accepted/exported spans from Prometheus
        accepted_spans: Decimal | None = None
        exported_spans: Decimal | None = None
        for key, metric in [
            ("accepted", "otelcol_receiver_accepted_spans"),
            ("exported", "otelcol_exporter_sent_spans"),
        ]:
            try:
                q = f'sum(increase({metric}{{job="otel-collector-internal"}}[{window_secs}s]))'
                res = await self._prometheus.query_instant(q, eval_time=end)
                series = res.get("series", [])
                if series and series[0]["samples"][0]["value"] is not None:
                    val = max(Decimal("0"), to_decimal(series[0]["samples"][0]["value"]))
                    if key == "accepted":
                        accepted_spans = val
                    else:
                        exported_spans = val
            except Exception:
                pass

        warnings: list[str] = []
        base_spans = accepted_spans if accepted_spans is not None else exported_spans
        prov_cat = "derived_from_counters"
        if base_spans is None:
            # Fallback to bounded Tempo search span counts (explicitly partial)
            prov_cat = "sample_based_estimate"
            span_sum = sum(int(t.get("span_count") or 1) for t in traces_found)
            base_spans = Decimal(span_sum)
            warnings.append(
                "Collector span counter unavailable; using bounded Tempo search span count."
            )

        # Allocate spans to services using Tempo root_service counts as proxy
        svc_weights: dict[str, int] = defaultdict(int)
        for tr in traces_found:
            rsvc = tr.get("root_service")
            if is_valid_service_name(rsvc):
                sid = f"{ns_arg or 'default'}/{str(rsvc).strip()}"
                svc_weights[sid] += int(tr.get("span_count") or 1)

        spans_by_svc: dict[str, Decimal] = {}
        weight_total = sum(svc_weights.values())
        if weight_total > 0 and base_spans > Decimal("0"):
            for sid, w in svc_weights.items():
                spans_by_svc[sid] = (base_spans * Decimal(w)) / Decimal(weight_total)

        bytes_per_span = Decimal(pricing.trace_bytes_per_span_estimate)
        total_bytes = base_spans * bytes_per_span
        bytes_by_svc = {sid: sp * bytes_per_span for sid, sp in spans_by_svc.items()}

        prov = [
            MeasurementProvenance(
                signal="traces",
                service_scope="all",
                measurement_name="accepted_spans",
                value=base_spans,
                unit="spans",
                window_start=start,
                window_end=end,
                source_backend="prometheus/tempo",
                method="increase(otelcol_receiver_accepted_spans)"
                if prov_cat == "derived_from_counters"
                else "bounded Tempo search span sum",
                provenance_category=prov_cat,  # type: ignore[arg-type]
                sample_size=len(traces_found),
                completeness="complete" if prov_cat == "derived_from_counters" else "partial",
                confidence="high" if prov_cat == "derived_from_counters" else "low",
                assumptions=[
                    "Per-service trace span share is proxied from bounded Tempo search span counts."
                ],
            ),
            MeasurementProvenance(
                signal="traces",
                service_scope="all",
                measurement_name="estimated_trace_ingestion_bytes",
                value=total_bytes,
                unit="bytes",
                window_start=start,
                window_end=end,
                source_backend="tempo",
                method="spans * configured_bytes_per_span_estimate",
                provenance_category="configured_assumption",
                completeness="partial",
                confidence="low",
                assumptions=[
                    f"Assumes {pricing.trace_bytes_per_span_estimate} B/span; "
                    "not raw OTLP protobuf or compressed Tempo block bytes."
                ],
            ),
        ]
        return {
            "accepted_spans_observed": accepted_spans,
            "exported_spans_observed": exported_spans,
            "spans_by_service": spans_by_svc,
            "trace_bytes_observed": total_bytes,
            "trace_bytes_by_service": bytes_by_svc,
            "provenance": prov,
            "warnings": warnings,
        }
