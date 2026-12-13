"""Telemetry measurement collector for baseline and optimised evaluation runs (Command 15)."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Literal

import httpx

from app.intelligence.evaluation.models import (
    TelemetryCaptureSnapshot,
    WorkloadCaptureMetadata,
)


class TelemetryMeasurementCollector:
    """Captures window-scoped Prometheus, Loki, Tempo, and Collector measurements."""

    def __init__(
        self,
        *,
        prometheus_url: str = "http://127.0.0.1:9090",
        loki_url: str = "http://127.0.0.1:3100",
        tempo_url: str = "http://127.0.0.1:3200",
    ) -> None:
        self._prom = prometheus_url.rstrip("/")
        self._loki = loki_url.rstrip("/")
        self._tempo = tempo_url.rstrip("/")

    def _prom_query(self, query: str) -> float | None:
        try:
            with httpx.Client(timeout=5.0) as client:
                r = client.get(f"{self._prom}/api/v1/query", params={"query": query})
                if r.status_code != 200:
                    return None
                res = (r.json().get("data") or {}).get("result") or []
                if not res:
                    return None
                return sum(float(item["value"][1]) for item in res)
        except Exception:
            return None

    def _loki_count_and_bytes(
        self, query: str, start: datetime, end: datetime
    ) -> tuple[int | None, int | None]:
        try:
            with httpx.Client(timeout=6.0) as client:
                r = client.get(
                    f"{self._loki}/loki/api/v1/query_range",
                    params={
                        "query": query,
                        "start": str(int(start.timestamp() * 1e9)),
                        "end": str(int(end.timestamp() * 1e9)),
                        "limit": "5000",
                    },
                )
                if r.status_code != 200:
                    return None, None
                streams = (r.json().get("data") or {}).get("result") or []
                cnt = 0
                raw_bytes = 0
                for s in streams:
                    for _, line in s.get("values") or []:
                        cnt += 1
                        raw_bytes += len(str(line).encode("utf-8")) + 160
                return cnt, raw_bytes
        except Exception:
            return None, None

    def _collector_docker_stats(self) -> tuple[float | None, float | None]:
        try:
            proc = subprocess.run(
                [
                    "docker",
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{.MemUsage}}|{{.CPUPerc}}",
                    "signalsense-otel-collector",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                shell=False,
                check=False,
            )
            if proc.returncode != 0 or "|" not in proc.stdout:
                return None, None
            mem_raw, cpu_raw = proc.stdout.strip().split("|", 1)
            mem_val = float(mem_raw.split("/")[0].strip().replace("MiB", "").replace("GiB", ""))
            if "GiB" in mem_raw.split("/")[0]:
                mem_val *= 1024.0
            cpu_val = float(cpu_raw.strip().rstrip("%"))
            return round(mem_val, 2), round(cpu_val, 2)
        except Exception:
            return None, None

    def capture(
        self,
        *,
        phase: Literal["baseline", "optimised"],
        config_hash: str,
        workload: WorkloadCaptureMetadata,
        window_start: datetime,
        window_end: datetime,
        ground_truth_dir: Path | None = None,
        policy_id: str | None = None,
        deployment_id: str | None = None,
    ) -> TelemetryCaptureSnapshot:
        win_sec = max(30, int((window_end - window_start).total_seconds()) + 5)
        warnings: list[str] = []

        # Metrics (window-scoped increase; handles counter resets safely)
        active_series_raw = self._prom_query('count({service_namespace="signalsense-demo"})')
        active_series = int(active_series_raw) if active_series_raw is not None else None
        req_inc = self._prom_query(
            f'sum(increase(demo_http_requests_total{{service_namespace="signalsense-demo"}}[{win_sec}s]))'
        )
        err_inc = self._prom_query(
            f'sum(increase(demo_http_technical_errors_total{{service_namespace="signalsense-demo"}}[{win_sec}s]))'
        )
        hist_inc = self._prom_query(
            f'sum(increase(demo_http_request_duration_ms_milliseconds_count{{service_namespace="signalsense-demo"}}[{win_sec}s]))'
        )
        hc_raw = self._prom_query(
            'count(demo_noise_high_cardinality_events_total{service_namespace="signalsense-demo"})'
        )
        hc_series = int(hc_raw) if hc_raw is not None else None

        # Logs
        total_logs, total_bytes = self._loki_count_and_bytes(
            '{service_namespace="signalsense-demo"}', window_start, window_end
        )
        noise_logs, _ = self._loki_count_and_bytes(
            '{service_namespace="signalsense-demo", service_name="payment-service"} '
            '|= "demo_noise_repetitive_log"',
            window_start,
            window_end,
        )
        prot_logs, _ = self._loki_count_and_bytes(
            '{service_namespace="signalsense-demo"} != "demo_noise_repetitive_log"',
            window_start,
            window_end,
        )
        ew_logs, _ = self._loki_count_and_bytes(
            '{service_namespace="signalsense-demo", detected_level=~"warn|error"}',
            window_start,
            window_end,
        )

        # Ground-truth trace count & Tempo availability
        expected_traces = None
        observed_traces = None
        total_spans = None
        if ground_truth_dir is not None and (ground_truth_dir / "requests.jsonl").exists():
            tids = [
                json.loads(line).get("trace_id")
                for line in (ground_truth_dir / "requests.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            tids = [t for t in tids if t]
            expected_traces = len(tids)
            obs = 0
            sp_cnt = 0
            with httpx.Client(timeout=4.0) as client:
                for tid in tids:
                    tr = client.get(f"{self._tempo}/api/traces/{tid}")
                    if tr.status_code == 200:
                        obs += 1
                        for b in tr.json().get("batches") or []:
                            for ss in b.get("scopeSpans") or []:
                                sp_cnt += len(ss.get("spans") or [])
            observed_traces = obs
            total_spans = sp_cnt

        # Collector resource & operational counters (None if unavailable, never fabricated 0)
        mem_mib, cpu_pct = self._collector_docker_stats()
        ref_spans = self._prom_query("sum(otelcol_receiver_refused_spans_total)")
        fail_spans = self._prom_query("sum(otelcol_exporter_send_failed_spans_total)")
        ref_logs = self._prom_query("sum(otelcol_receiver_refused_log_records_total)")
        fail_logs = self._prom_query("sum(otelcol_exporter_send_failed_log_records_total)")
        if fail_spans is None or fail_logs is None:
            warnings.append(
                "Collector exporter send_failed counters are absent in otelcol-contrib 0.159.0 "
                "until an export failure occurs (reported as unavailable, not 0)."
            )

        return TelemetryCaptureSnapshot(
            phase=phase,
            config_hash=config_hash,
            policy_id=policy_id,
            deployment_id=deployment_id,
            window_start=window_start,
            window_end=window_end,
            workload=workload,
            active_metric_series=active_series,
            http_requests_increase=round(req_inc, 2) if req_inc is not None else None,
            technical_errors_increase=round(err_inc, 2) if err_inc is not None else None,
            histogram_observations_increase=round(hist_inc, 2) if hist_inc is not None else None,
            high_cardinality_series=hc_series,
            total_log_records=total_logs,
            eligible_noise_logs=noise_logs,
            protected_logs=prot_logs,
            error_warn_logs=ew_logs,
            estimated_log_bytes=total_bytes,
            expected_traces=expected_traces,
            observed_traces=observed_traces,
            total_observed_spans=total_spans,
            collector_memory_mib=mem_mib,
            collector_cpu_pct=cpu_pct,
            refused_spans=ref_spans,
            failed_spans=fail_spans,
            refused_logs=ref_logs,
            failed_logs=fail_logs,
            provenance={
                "metrics": "prometheus_increase_over_window",
                "logs": "loki_query_range_plus_160b_metadata_proxy",
                "traces": "independent_simulator_ground_truth_vs_tempo",
                "collector_counters": "prometheus_otelcol_internal_or_unavailable",
            },
            warnings=warnings,
        )
