"""Restricted host-side operator script for rolling back Collector configuration (Command 13)."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.policies.config_registry import ConfigRegistry  # noqa: E402
from app.policies.deployment_verifier import verify_collector_and_backends  # noqa: E402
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
    parser = argparse.ArgumentParser(description="Roll back SignalSense Collector configuration.")
    parser.add_argument("--deployment-id", help="Deployment UUID whose backup should be restored.")
    parser.add_argument("--to-baseline", action="store_true", help="Restore trusted baseline.yaml.")
    parser.add_argument("--reason", default="Manual operator rollback", help="Rollback reason.")
    parser.add_argument("--actor", default="local-operator", help="Operator identifier.")
    args = parser.parse_args()

    if not args.deployment_id and not args.to_baseline:
        parser.error("Specify either --deployment-id or --to-baseline.")

    settings = get_settings()
    registry = ConfigRegistry(collector_dir=REPO_ROOT / "infrastructure" / "otel-collector")
    engine = create_db_engine(settings)
    session_factory = create_session_factory(engine)
    audit = AuditService(session_factory)

    try:
        with registry.exclusive_lock(owner=f"rollback:{args.deployment_id or 'baseline'}"):
            dep = None
            if args.to_baseline:
                backup_path = registry.baseline_config_path
                expected_hash = registry.get_baseline_hash()
            else:
                with session_factory() as session:
                    dep = PolicyRepository(session).get_deployment(args.deployment_id)
                if dep is None or not dep.backup_file_path:
                    print("ERROR: Deployment or backup path not found.", file=sys.stderr)
                    return 2
                backup_path = Path(dep.backup_file_path)
                expected_hash = dep.previous_active_hash or dep.baseline_config_hash

            restored_hash = registry.restore_backup_file(backup_path, expected_hash)
            ok_act, rb_dur, act_out = _activate_collector()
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
            rb_ok = ok_act and ok_be and ok_smoke
            status_str = "rolled_back" if rb_ok else "rollback_failed"

            if dep is not None:
                with session_factory() as session:
                    repo = PolicyRepository(session)
                    db_dep = repo.get_deployment(dep.id)
                    if db_dep is not None:
                        db_dep.status = status_str
                        db_dep.completed_at = datetime.now(UTC)
                        repo.update_version_state(
                            policy_id=db_dep.policy_id,
                            version=db_dep.policy_version,
                            new_status=status_str,
                        )
                        repo.create_rollback(
                            policy_id=db_dep.policy_id,
                            policy_version=db_dep.policy_version,
                            deployment_id=db_dep.id,
                            trigger_type="manual",
                            reason=args.reason,
                            status=status_str,
                            target_backup_hash=expected_hash,
                            restored_config_hash=restored_hash,
                            verification_json={
                                "rollback_seconds": rb_dur,
                                "backends": be_details,
                                "smoke": smoke_out[-200:],
                            },
                            actor=args.actor,
                        )
                        audit.record(
                            session,
                            event_type="manual_rollback",
                            actor=args.actor,
                            entity_type="deployment",
                            entity_id=db_dep.id,
                            policy_id=db_dep.policy_id,
                            policy_version=db_dep.policy_version,
                            deployment_id=db_dep.id,
                            outcome="success" if rb_ok else "failed",
                            summary=(
                                f"Manual rollback {status_str} to "
                                f"{restored_hash[:12]} in {rb_dur}s."
                            ),
                        )
                        session.commit()
            print(f"ROLLBACK status={status_str} restored_hash={restored_hash} duration={rb_dur}s")
            return 0 if rb_ok else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
