"""Trusted baseline configuration registry, atomic file I/O, locking, and drift detection."""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml

from app.policies.models import DriftStatus


def sha256_bytes(data: bytes) -> str:
    """Compute SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Compute SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    return sha256_bytes(path.read_bytes())


def safe_resolve_within(base_dir: Path, relative_or_child: Path) -> Path:
    """Resolve a path strictly inside base_dir, rejecting traversal and symlink escapes."""
    base_resolved = base_dir.resolve()
    candidate = (
        relative_or_child
        if relative_or_child.is_absolute()
        else (base_resolved / relative_or_child)
    )
    if candidate.is_symlink():
        raise ValueError(f"Symlink path is not allowed: {candidate}")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(
            f"Path traversal rejected: {resolved} escapes base directory {base_resolved}"
        ) from exc
    return resolved


def atomic_write_text(target_path: Path, content: str) -> str:
    """Atomically write UTF-8 text to target_path and return its SHA-256 hash."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.is_symlink():
        raise ValueError(f"Refusing to write through symlink: {target_path}")
    fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_",
        suffix=target_path.suffix or ".yaml",
        dir=str(target_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return sha256_file(target_path)


class ConfigRegistry:
    """Manages trusted Collector baseline, active config, staged candidates, backups, and locks."""

    def __init__(
        self,
        *,
        collector_dir: Path,
        lock_dir: Path | None = None,
    ) -> None:
        self.collector_dir = collector_dir.resolve()
        self.active_config_path = safe_resolve_within(self.collector_dir, Path("config.yaml"))
        self.baseline_config_path = safe_resolve_within(
            self.collector_dir, Path("profiles/baseline.yaml")
        )
        self.generated_dir = safe_resolve_within(self.collector_dir, Path("generated"))
        self.staged_dir = safe_resolve_within(self.generated_dir, Path("staged"))
        self.backups_dir = safe_resolve_within(self.generated_dir, Path("backups"))
        self.requests_dir = safe_resolve_within(self.generated_dir, Path("requests"))
        self.lock_dir = (lock_dir or (self.generated_dir / "locks")).resolve()
        self.lock_file_path = self.lock_dir / "collector_deployment.lock"

    def ensure_directories(self) -> None:
        for d in (self.staged_dir, self.backups_dir, self.requests_dir, self.lock_dir):
            d.mkdir(parents=True, exist_ok=True)

    def read_baseline_text(self) -> str:
        if not self.baseline_config_path.exists():
            raise FileNotFoundError(
                f"Trusted baseline configuration missing: {self.baseline_config_path}"
            )
        return self.baseline_config_path.read_text(encoding="utf-8")

    def get_baseline_hash(self) -> str:
        return sha256_file(self.baseline_config_path)

    def read_active_text(self) -> str:
        if not self.active_config_path.exists():
            raise FileNotFoundError(
                f"Active Collector configuration missing: {self.active_config_path}"
            )
        return self.active_config_path.read_text(encoding="utf-8")

    def get_active_hash(self) -> str | None:
        if not self.active_config_path.exists():
            return None
        return sha256_file(self.active_config_path)

    def stage_candidate(self, filename: str, content: str) -> tuple[Path, str]:
        self.ensure_directories()
        target = safe_resolve_within(self.staged_dir, Path(filename))
        digest = atomic_write_text(target, content)
        return target, digest

    def create_backup(self, tag: str) -> tuple[Path, str]:
        self.ensure_directories()
        active_bytes = self.active_config_path.read_bytes()
        digest = sha256_bytes(active_bytes)
        safe_tag = "".join(c for c in tag if c.isalnum() or c in ("-", "_"))[:48]
        backup_path = safe_resolve_within(self.backups_dir, Path(f"{safe_tag}_{digest[:12]}.yaml"))
        atomic_write_text(backup_path, active_bytes.decode("utf-8"))
        if sha256_file(backup_path) != digest:
            raise RuntimeError("Backup integrity verification failed after write.")
        return backup_path, digest

    def write_deployment_request(self, deployment_id: str, payload: str) -> Path:
        self.ensure_directories()
        safe_id = "".join(c for c in deployment_id if c.isalnum() or c in ("-", "_"))
        req_path = safe_resolve_within(self.requests_dir, Path(f"{safe_id}.json"))
        atomic_write_text(req_path, payload)
        return req_path

    def apply_staged_file(self, staged_path: Path, expected_hash: str) -> str:
        safe_staged = safe_resolve_within(self.staged_dir, staged_path)
        actual_staged_hash = sha256_file(safe_staged)
        if actual_staged_hash != expected_hash:
            raise ValueError(
                f"Staged config hash mismatch: expected {expected_hash}, got {actual_staged_hash}"
            )
        return atomic_write_text(self.active_config_path, safe_staged.read_text(encoding="utf-8"))

    def restore_backup_file(self, backup_path: Path, expected_hash: str) -> str:
        safe_backup = safe_resolve_within(self.collector_dir, backup_path)
        actual_hash = sha256_file(safe_backup)
        if actual_hash != expected_hash:
            raise ValueError(
                f"Backup integrity mismatch: expected {expected_hash}, got {actual_hash}"
            )
        return atomic_write_text(self.active_config_path, safe_backup.read_text(encoding="utf-8"))

    def is_locked(self) -> bool:
        return self.lock_file_path.exists()

    @contextmanager
    def exclusive_lock(self, owner: str, timeout_seconds: float = 2.0) -> Iterator[None]:
        """Cross-process exclusive lock file using O_CREAT | O_EXCL."""
        self.ensure_directories()
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while True:
            try:
                fd = os.open(
                    str(self.lock_file_path),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(f"owner={owner}\npid={os.getpid()}\n")
                acquired = True
                break
            except FileExistsError as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Collector deployment lock is currently held by another operation."
                    ) from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            if acquired and self.lock_file_path.exists():
                self.lock_file_path.unlink(missing_ok=True)


def detect_configuration_drift(
    *,
    registry: ConfigRegistry,
    expected_active_hash: str | None,
    runtime_verified: bool,
) -> tuple[DriftStatus, str | None, str]:
    """Compare expected hash against active host config file and runtime verification state."""
    actual_hash = registry.get_active_hash()
    if actual_hash is None:
        return "runtime_unknown", None, "Active Collector config.yaml does not exist."
    baseline_hash = registry.get_baseline_hash()
    target_expected = expected_active_hash or baseline_hash
    if actual_hash != target_expected:
        if target_expected == baseline_hash:
            try:
                if yaml.safe_load(registry.read_active_text()) == yaml.safe_load(
                    registry.read_baseline_text()
                ):
                    return (
                        "in_sync",
                        actual_hash,
                        "Host configuration is semantically identical to baseline "
                        "(comment/whitespace difference only).",
                    )
            except Exception:
                pass
        return (
            "drift_detected",
            actual_hash,
            f"Active config hash {actual_hash[:12]} differs from expected {target_expected[:12]}.",
        )
    if not runtime_verified and expected_active_hash is not None:
        return (
            "verification_pending",
            actual_hash,
            "Host file matches expected hash, awaiting runtime Collector verification.",
        )
    return "in_sync", actual_hash, "Host configuration matches expected hash."
