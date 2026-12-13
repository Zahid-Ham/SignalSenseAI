"""Safety limits, path resolution, and local-only target validation for the simulator."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIOS_DIR = Path(__file__).resolve().parent / "scenarios"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "ground-truth"

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
ALLOWED_LOCAL_PORTS = frozenset({8001, 8002, 8003, 8004})


@dataclass(frozen=True)
class SimulatorLimits:
    """Workstation-safe default and hard-ceiling limits for workload execution."""

    max_concurrency: int = 10
    hard_max_concurrency: int = 50
    max_rps: float = 10.0
    hard_max_rps: float = 50.0
    max_duration_seconds: float = 300.0
    max_total_requests: int = 3000
    max_latency_ms: int = 5000


DEFAULT_LIMITS = SimulatorLimits()


def validate_local_target_url(raw_url: str) -> str:
    """Ensure the target URL points strictly to an approved local demo service."""
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme != "http":
        raise ValueError(f"Only 'http://' local target URLs are permitted, got {raw_url!r}.")
    if parsed.hostname not in ALLOWED_LOCAL_HOSTS:
        raise ValueError(
            f"Target host {parsed.hostname!r} is not permitted; only localhost/127.0.0.1 allowed."
        )
    if parsed.port not in ALLOWED_LOCAL_PORTS:
        raise ValueError(
            f"Target port {parsed.port!r} is not in allowed ports {sorted(ALLOWED_LOCAL_PORTS)}."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Target URL must not contain credentials, query strings, or fragments.")
    return cleaned


def resolve_safe_output_dir(raw_dir: Path | str | None, *, allow_external: bool = False) -> Path:
    """Resolve the output directory safely inside the repository root unless explicitly allowed."""
    if raw_dir is None:
        return DEFAULT_OUTPUT_DIR
    candidate = Path(raw_dir)
    resolved = candidate.resolve() if candidate.is_absolute() else (REPO_ROOT / candidate).resolve()
    if not allow_external:
        try:
            resolved.relative_to(REPO_ROOT.resolve())
        except ValueError as exc:
            raise ValueError(
                f"Output directory {resolved} must reside inside repository root {REPO_ROOT}."
            ) from exc
    return resolved
