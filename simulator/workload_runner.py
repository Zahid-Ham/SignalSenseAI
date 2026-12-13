"""Workload runner coordinating scenario validation, preflight, execution, and cleanup."""

import asyncio
import hashlib
import subprocess
import uuid
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

import httpx

from simulator.config import REPO_ROOT, resolve_safe_output_dir
from simulator.ground_truth import GroundTruthWriter, compute_summary
from simulator.models import ExperimentManifest, ExperimentSummary, ScenarioConfig
from simulator.scenario_loader import compute_config_fingerprint
from simulator.traffic_generator import build_workload_plan, execute_workload_plan


def _get_git_metadata() -> tuple[str | None, bool | None]:
    try:
        commit = (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=REPO_ROOT,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
            or None
        )
        dirty_out = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        return commit, bool(dirty_out.strip())
    except Exception:
        return None, None


def _get_collector_baseline_fingerprint() -> str | None:
    cfg = REPO_ROOT / "infrastructure" / "otel-collector" / "config.yaml"
    if cfg.is_file():
        return hashlib.sha256(cfg.read_bytes()).hexdigest()
    return None


def _get_dependency_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for pkg in ("httpx", "pydantic"):
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = "unknown"
    return versions


def check_target_health(target_url: str, timeout_s: float = 3.0) -> None:
    """Verify the local API Gateway health endpoint before running a workload."""
    with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
        resp = client.get(f"{target_url}/health")
        if resp.status_code != 200:
            raise RuntimeError(
                f"Target health check failed at {target_url}/health (status={resp.status_code})."
            )


def _default_progress_printer(
    *,
    scenario: str,
    phase: str,
    elapsed_s: float,
    executed: int,
    success: int,
    tech_failures: int,
    declines: int,
) -> None:
    rps = round(executed / elapsed_s, 2) if elapsed_s > 0 else 0.0
    print(
        f"[sim] scenario={scenario} phase={phase} elapsed={elapsed_s:.1f}s "
        f"executed={executed} ok={success} tech_err={tech_failures} "
        f"declines={declines} achieved_rps={rps:.2f}"
    )


def run_workload(
    scenario: ScenarioConfig,
    *,
    output_dir: Path | str | None = None,
    allow_external_output: bool = False,
    write_csv: bool = True,
    skip_preflight: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ExperimentSummary:
    """Execute a validated scenario end-to-end and persist ground-truth artifacts."""
    resolved_out = resolve_safe_output_dir(output_dir, allow_external=allow_external_output)
    if not skip_preflight:
        check_target_health(scenario.target_url)

    planned_requests, plan_fingerprint = build_workload_plan(scenario)
    config_fingerprint = compute_config_fingerprint(scenario)

    started_at = datetime.now(UTC)
    run_id = f"{started_at.strftime('%Y%m%dT%H%M%SZ')}_{scenario.name}_{uuid.uuid4().hex[:8]}"
    git_commit, git_dirty = _get_git_metadata()

    manifest = ExperimentManifest(
        run_id=run_id,
        scenario_snapshot=scenario.model_dump(mode="json"),
        config_fingerprint=config_fingerprint,
        workload_plan_fingerprint=plan_fingerprint,
        seed=scenario.seed,
        dependency_versions=_get_dependency_versions(),
        observability_versions={
            "otel-collector-contrib": "0.159.0",
            "prometheus": "v3.2.1",
            "loki": "3.4.2",
            "tempo": "2.7.2",
            "grafana": "11.6.0",
        },
        collector_baseline_fingerprint=_get_collector_baseline_fingerprint(),
        git_commit=git_commit,
        git_dirty=git_dirty,
        started_at_utc=started_at,
        run_status="running",
    )

    writer = GroundTruthWriter(resolved_out, run_id)
    writer.write_initial_artifacts(
        scenario=scenario, planned_requests=planned_requests, manifest=manifest
    )

    records = []
    max_conc = 0
    interrupted = False
    failed = False
    try:
        records, max_conc, interrupted = asyncio.run(
            execute_workload_plan(
                run_id=run_id,
                scenario=scenario,
                planned_requests=planned_requests,
                workload_plan_fingerprint=plan_fingerprint,
                writer=writer,
                transport=transport,
                progress_callback=_default_progress_printer,
            )
        )
    except KeyboardInterrupt:
        interrupted = True
    except Exception as exc:
        failed = True
        manifest.deviations.append(f"Execution failed: {type(exc).__name__}")
        raise
    finally:
        ended_at = datetime.now(UTC)
        status = "failed" if failed else ("interrupted" if interrupted else "completed")
        summary = compute_summary(
            run_id=run_id,
            scenario=scenario,
            workload_plan_fingerprint=plan_fingerprint,
            config_fingerprint=config_fingerprint,
            started_at_utc=started_at,
            ended_at_utc=ended_at,
            planned_requests=planned_requests,
            records=records,
            max_observed_concurrency=max_conc,
            output_dir=writer.run_dir,
            completion_status=status,
        )
        manifest.ended_at_utc = ended_at
        manifest.run_status = status  # type: ignore[assignment]
        writer.write_manifest(manifest)
        writer.write_summary_and_csv(summary, records, write_csv=write_csv)
        writer.close()

    return summary
