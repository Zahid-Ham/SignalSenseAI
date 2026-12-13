"""Independent ground-truth recording, outcome classification, and experiment summaries."""

import csv
import json
import statistics
from datetime import datetime
from pathlib import Path

from simulator.models import (
    ExperimentManifest,
    ExperimentSummary,
    OutcomeCategory,
    PhaseSummary,
    PlannedRequest,
    RequestRecord,
    ScenarioConfig,
)


def classify_outcome(
    *,
    executed: bool,
    status_code: int | None,
    error_category: str | None,
) -> tuple[OutcomeCategory, bool, bool, bool]:
    """Classify outcome into (category, is_technical_failure, is_business_decline, is_timeout)."""
    if not executed:
        return "skipped", False, False, False
    if error_category == "timeout" or status_code == 504:
        return "timeout", True, False, True
    if error_category is not None:
        return "network_error", True, False, False
    if status_code == 402:
        return "business_decline", False, True, False
    if status_code in (403, 422):
        return "validation_or_business_reject", False, False, False
    if status_code == 404:
        return "not_found", False, False, False
    if status_code == 502:
        return "downstream_error", True, False, False
    if status_code is not None and status_code >= 500:
        return "technical_error", True, False, False
    if status_code is not None and 200 <= status_code < 300:
        return "success", False, False, False
    return "technical_error", True, False, False


def linear_percentile(sorted_values: list[float], pct: float) -> float | None:
    """Compute percentile via linear interpolation on pre-sorted values."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    val = sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo])
    return round(val, 2)


def compute_summary(
    *,
    run_id: str,
    scenario: ScenarioConfig,
    workload_plan_fingerprint: str,
    config_fingerprint: str,
    started_at_utc: datetime,
    ended_at_utc: datetime,
    planned_requests: list[PlannedRequest],
    records: list[RequestRecord],
    max_observed_concurrency: int,
    output_dir: Path,
    completion_status: str,
) -> ExperimentSummary:
    """Compute experiment-level and per-phase ground-truth statistics."""
    planned_duration_s = round(sum(p.duration_seconds for p in scenario.phases), 3)
    actual_duration_s = max(0.001, round((ended_at_utc - started_at_utc).total_seconds(), 3))

    executed_records = [r for r in records if r.executed]
    completed_records = [r for r in executed_records if r.status_code is not None]
    skipped_count = sum(1 for r in records if not r.executed)
    success_count = sum(1 for r in records if r.outcome_category == "success")
    decline_count = sum(1 for r in records if r.outcome_category == "business_decline")
    client_err_count = sum(
        1 for r in records if r.outcome_category in {"validation_or_business_reject", "not_found"}
    )
    tech_fail_count = sum(1 for r in records if r.is_technical_failure)
    timeout_count = sum(1 for r in records if r.is_timeout)
    net_err_count = sum(1 for r in records if r.outcome_category == "network_error")
    planned_fault_count = sum(1 for p in planned_requests if p.intended_fault_mode != "none")
    trace_cov = sum(1 for r in executed_records if r.trace_id)

    durations = sorted(r.duration_ms for r in executed_records if r.duration_ms is not None)
    mean_ms = round(statistics.fmean(durations), 2) if durations else None
    median_ms = round(statistics.median(durations), 2) if durations else None
    p95_ms = linear_percentile(durations, 95.0)
    p99_ms = linear_percentile(durations, 99.0)
    max_ms = round(durations[-1], 2) if durations else None

    phase_stats: list[PhaseSummary] = []
    for phase in scenario.phases:
        p_planned = [p for p in planned_requests if p.phase_name == phase.name]
        p_recs = [r for r in records if r.phase_name == phase.name]
        p_exec = [r for r in p_recs if r.executed]
        p_durs = sorted(r.duration_ms for r in p_exec if r.duration_ms is not None)
        phase_stats.append(
            PhaseSummary(
                phase_name=phase.name,
                planned_requests=len(p_planned),
                executed_requests=len(p_exec),
                skipped_requests=sum(1 for r in p_recs if not r.executed),
                success_count=sum(1 for r in p_recs if r.outcome_category == "success"),
                business_decline_count=sum(1 for r in p_recs if r.is_business_decline),
                technical_failure_count=sum(1 for r in p_recs if r.is_technical_failure),
                timeout_count=sum(1 for r in p_recs if r.is_timeout),
                mean_duration_ms=round(statistics.fmean(p_durs), 2) if p_durs else None,
                p95_duration_ms=linear_percentile(p_durs, 95.0),
            )
        )

    endpoint_stats: dict[str, int] = {}
    for r in records:
        endpoint_stats[r.endpoint] = endpoint_stats.get(r.endpoint, 0) + 1

    return ExperimentSummary(
        run_id=run_id,
        scenario_name=scenario.name,
        scenario_version=scenario.version,
        seed=scenario.seed,
        workload_plan_fingerprint=workload_plan_fingerprint,
        config_fingerprint=config_fingerprint,
        started_at_utc=started_at_utc,
        ended_at_utc=ended_at_utc,
        planned_duration_s=planned_duration_s,
        actual_duration_s=actual_duration_s,
        planned_request_count=len(planned_requests),
        executed_request_count=len(executed_records),
        completed_request_count=len(completed_records),
        skipped_request_count=skipped_count,
        successful_request_count=success_count,
        business_decline_count=decline_count,
        client_error_count=client_err_count,
        technical_failure_count=tech_fail_count,
        timeout_count=timeout_count,
        network_error_count=net_err_count,
        planned_fault_count=planned_fault_count,
        observed_technical_failure_count=tech_fail_count,
        achieved_rps=round(len(executed_records) / actual_duration_s, 3),
        max_observed_concurrency=max_observed_concurrency,
        mean_duration_ms=mean_ms,
        median_duration_ms=median_ms,
        p95_duration_ms=p95_ms,
        p99_duration_ms=p99_ms,
        max_duration_ms=max_ms,
        trace_id_coverage_count=trace_cov,
        phase_stats=phase_stats,
        endpoint_stats=endpoint_stats,
        output_dir=str(output_dir),
        completion_status=completion_status,  # type: ignore[arg-type]
    )


class GroundTruthWriter:
    """Writes non-overwriting experiment ground-truth files incrementally."""

    def __init__(self, base_output_dir: Path, run_id: str) -> None:
        self.run_dir = base_output_dir / run_id
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self._jsonl_path = self.run_dir / "requests.jsonl"
        self._jsonl_file = self._jsonl_path.open("w", encoding="utf-8", newline="\n")

    def write_initial_artifacts(
        self,
        *,
        scenario: ScenarioConfig,
        planned_requests: list[PlannedRequest],
        manifest: ExperimentManifest,
    ) -> None:
        (self.run_dir / "scenario.json").write_text(
            json.dumps(scenario.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )
        (self.run_dir / "workload-plan.json").write_text(
            json.dumps([p.model_dump(mode="json") for p in planned_requests], indent=2) + "\n",
            encoding="utf-8",
        )
        self.write_manifest(manifest)

    def write_manifest(self, manifest: ExperimentManifest) -> None:
        (self.run_dir / "manifest.json").write_text(
            json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )

    def append_record(self, record: RequestRecord) -> None:
        self._jsonl_file.write(json.dumps(record.model_dump(mode="json")) + "\n")
        self._jsonl_file.flush()

    def write_summary_and_csv(
        self,
        summary: ExperimentSummary,
        records: list[RequestRecord],
        *,
        write_csv: bool = True,
    ) -> None:
        (self.run_dir / "summary.json").write_text(
            json.dumps(summary.model_dump(mode="json"), indent=2) + "\n",
            encoding="utf-8",
        )
        if write_csv and records:
            csv_path = self.run_dir / "requests.csv"
            fieldnames = list(RequestRecord.model_fields.keys())
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                for rec in records:
                    writer.writerow(rec.model_dump(mode="json"))

    def close(self) -> None:
        if not self._jsonl_file.closed:
            self._jsonl_file.close()
