"""Restricted host-side operator script for applying an approved Collector policy (Command 13)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.policies.config_registry import ConfigRegistry, sha256_file  # noqa: E402
from app.policies.deployment_verifier import verify_collector_and_backends  # noqa: E402
from app.policies.policy_validator import SubprocessCollectorValidator  # noqa: E402
from app.repositories.policy_repository import PolicyRepository  # noqa: E402
from app.services.audit_service import AuditService  # noqa: E402


def _activate_collector() -> tuple[bool, float, str]:
    start = time.monotonic()
    cmd = [
        "docker",
        "compose",
        "-f",
        str(REPO_ROOT / "docker-compose.yml"),
        "up",
        "-d",
        "--force-recreate",
        "--no-deps",
        "otel-collector",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, shell=False, check=False)
    dur = round(time.monotonic() - start, 3)
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode == 0, dur, out


def _run_smoke_test() -> tuple[bool, str]:
    py_exe = REPO_ROOT / "backend" / ".venv" / "Scripts" / "python.exe"
    smoke = REPO_ROOT / "tests" / "infrastructure" / "test_observability_smoke.py"
    proc = subprocess.run(
        [str(py_exe), str(smoke)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
        shell=False,
        check=False,
    )
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode == 0, out


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply an approved SignalSense policy deployment.")
    parser.add_argument("--deployment-id", required=True, help="Deployment UUID to execute.")
    parser.add_argument("--actor", default="local-operator", help="Operator identifier.")
    args = parser.parse_args()

    settings = get_settings()
    collector_dir = REPO_ROOT / "infrastructure" / "otel-collector"
    registry = ConfigRegistry(collector_dir=collector_dir)
    manifest_path = registry.requests_dir / f"{args.deployment_id}.json"
    if not manifest_path.exists():
        print(f"ERROR: Deployment manifest not found: {manifest_path}", file=sys.stderr)
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    staged_path = Path(manifest["staged_file_path"])
    backup_path = Path(manifest["backup_file_path"])
    expected_hash = manifest["candidate_config_hash"]
    backup_hash = manifest["backup_hash"]

    engine = create_db_engine(settings)
    session_factory = create_session_factory(engine)
    audit = AuditService(session_factory)

    try:
        with registry.exclusive_lock(owner=f"apply:{args.deployment_id}"):
            if not staged_path.exists() or sha256_file(staged_path) != expected_hash:
                raise RuntimeError("Staged candidate file missing or hash mismatch.")
            if not backup_path.exists() or sha256_file(backup_path) != backup_hash:
                raise RuntimeError("Backup file missing or integrity check failed.")

            ok_val, val_out = SubprocessCollectorValidator().validate_yaml(
                staged_path.read_text(encoding="utf-8")
            )
            if not ok_val:
                raise RuntimeError(f"Official Collector validation failed: {val_out}")

            applied_hash = registry.apply_staged_file(staged_path, expected_hash)
            ok_act, act_dur, act_out = _activate_collector()
            ok_be, be_details = (
                verify_collector_and_backends(
                    collector_health_url=settings.otel_collector_health_url,
                    prometheus_url=settings.prometheus_url,
                    loki_url=settings.loki_url,
                    tempo_url=settings.tempo_url,
                )
                if ok_act
                else (False, {"error": act_out})
            )
            ok_smoke, smoke_out = _run_smoke_test() if (ok_act and ok_be) else (False, "skipped")

            if ok_act and ok_be and ok_smoke:
                with session_factory() as session:
                    repo = PolicyRepository(session)
                    dep = repo.get_deployment(args.deployment_id)
                    if dep is not None:
                        now = datetime.now(UTC)
                        dep.status = "applied"
                        dep.runtime_verified = True
                        dep.completed_at = now
                        dep.verification_json = {
                            "activation_seconds": act_dur,
                            "backends": be_details,
                            "smoke_output": smoke_out[-400:],
                        }
                        repo.update_version_state(
                            policy_id=dep.policy_id,
                            version=dep.policy_version,
                            new_status="applied",
                            deployed_at=now,
                        )
                        repo.add_history_event(
                            policy_id=dep.policy_id,
                            policy_version=dep.policy_version,
                            event_type="deployment_applied",
                            previous_status="applying",
                            new_status="applied",
                            actor=args.actor,
                            reason="Restricted operator deployment & smoke verification passed.",
                            metadata={
                                "deployment_id": dep.id,
                                "applied_hash": applied_hash,
                            },
                        )
                        audit.record(
                            session,
                            event_type="deployment_applied",
                            actor=args.actor,
                            entity_type="deployment",
                            entity_id=dep.id,
                            policy_id=dep.policy_id,
                            policy_version=dep.policy_version,
                            deployment_id=dep.id,
                            outcome="success",
                            summary=f"Applied Collector config {applied_hash[:12]} in {act_dur}s.",
                            details=dep.verification_json,
                        )
                        session.commit()
                print(f"SUCCESS: Applied {applied_hash} (activation={act_dur}s)")
                return 0

            # Failure-triggered automatic rollback
            restored_hash = registry.restore_backup_file(backup_path, backup_hash)
            rb_act, rb_dur, _ = _activate_collector()
            rb_be, rb_be_details = verify_collector_and_backends() if rb_act else (False, {})
            rb_smoke, _ = _run_smoke_test() if (rb_act and rb_be) else (False, "skipped")
            rb_ok = rb_act and rb_be and rb_smoke
            final_status = "rolled_back" if rb_ok else "rollback_failed"

            with session_factory() as session:
                repo = PolicyRepository(session)
                dep = repo.get_deployment(args.deployment_id)
                if dep is not None:
                    now = datetime.now(UTC)
                    dep.status = final_status
                    dep.runtime_verified = False
                    dep.completed_at = now
                    dep.error_message = (
                        f"Activation/verification failed: {act_out} | {smoke_out[-200:]}"
                    )
                    repo.update_version_state(
                        policy_id=dep.policy_id,
                        version=dep.policy_version,
                        new_status=final_status,
                    )
                    repo.create_rollback(
                        policy_id=dep.policy_id,
                        policy_version=dep.policy_version,
                        deployment_id=dep.id,
                        trigger_type="automatic",
                        reason=dep.error_message,
                        status=final_status,
                        target_backup_hash=backup_hash,
                        restored_config_hash=restored_hash,
                        verification_json={
                            "backends": rb_be_details,
                            "rollback_seconds": rb_dur,
                        },
                        actor="auto-rollback",
                    )
                    audit.record(
                        session,
                        event_type=f"deployment_{final_status}",
                        actor="auto-rollback",
                        entity_type="deployment",
                        entity_id=dep.id,
                        policy_id=dep.policy_id,
                        policy_version=dep.policy_version,
                        deployment_id=dep.id,
                        outcome="success" if rb_ok else "failed",
                        summary=f"Automatic rollback {final_status} to {restored_hash[:12]}.",
                    )
                    session.commit()
            print(f"FAILED_AND_ROLLED_BACK: status={final_status} restored={restored_hash}")
            return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
