"""Verified backup restoration and failure-triggered/manual rollback (Command 13)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from app.policies.config_registry import ConfigRegistry


class RollbackExecutorProtocol(Protocol):
    """Protocol for activating and verifying restored Collector configuration."""

    def activate_and_verify_restored(
        self, *, restored_hash: str
    ) -> tuple[bool, dict[str, Any]]: ...


class RollbackManager:
    """Restores verified last-known-good or baseline Collector config without incident blocking."""

    def __init__(self, registry: ConfigRegistry) -> None:
        self._registry = registry

    def execute_rollback(
        self,
        *,
        backup_path: Path,
        expected_backup_hash: str,
        executor: RollbackExecutorProtocol,
    ) -> tuple[bool, str | None, dict[str, Any]]:
        """Restore verified backup atomically, activate, and verify telemetry.

        Returns (success, restored_hash, verification_details).
        """
        try:
            restored_hash = self._registry.restore_backup_file(backup_path, expected_backup_hash)
        except Exception as exc:
            return False, None, {"error": f"Backup integrity or restore failed: {exc}"}

        ok, details = executor.activate_and_verify_restored(restored_hash=restored_hash)
        if not ok:
            return (
                False,
                restored_hash,
                {
                    "error": "Post-rollback Collector verification failed.",
                    "details": details,
                },
            )
        return True, restored_hash, details
