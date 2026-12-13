"""Scenario discovery, loading, overrides, and canonical config fingerprinting."""

import hashlib
import json
from pathlib import Path
from typing import Any

from simulator.config import DEFAULT_LIMITS, SCENARIOS_DIR
from simulator.models import ScenarioConfig


def list_scenario_names(scenarios_dir: Path = SCENARIOS_DIR) -> list[str]:
    """Return sorted available scenario names from the scenarios directory."""
    if not scenarios_dir.exists():
        return []
    return sorted(p.stem for p in scenarios_dir.glob("*.json") if p.is_file())


def resolve_scenario_path(name_or_path: str, scenarios_dir: Path = SCENARIOS_DIR) -> Path:
    """Resolve a scenario name or JSON file path."""
    candidate = Path(name_or_path)
    if candidate.is_file():
        return candidate
    by_name = scenarios_dir / f"{name_or_path}.json"
    if by_name.is_file():
        return by_name
    raise FileNotFoundError(f"Scenario {name_or_path!r} not found in {scenarios_dir}.")


def compute_config_fingerprint(config: ScenarioConfig) -> str:
    """Compute a stable SHA-256 fingerprint of the normalised scenario configuration."""
    normalised = json.dumps(config.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def load_scenario(
    name_or_path: str,
    *,
    scenarios_dir: Path = SCENARIOS_DIR,
    seed_override: int | None = None,
    rps_override: float | None = None,
    duration_override: float | None = None,
    max_concurrency_override: int | None = None,
    timeout_override: float | None = None,
) -> ScenarioConfig:
    """Load, apply validated CLI overrides, and validate a scenario configuration."""
    path = resolve_scenario_path(name_or_path, scenarios_dir=scenarios_dir)
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))

    if seed_override is not None:
        raw["seed"] = seed_override
    if max_concurrency_override is not None:
        raw["max_concurrency"] = max_concurrency_override
    if timeout_override is not None:
        raw["request_timeout_seconds"] = timeout_override

    phases: list[dict[str, Any]] = raw.get("phases", [])
    if rps_override is not None:
        if rps_override <= 0 or rps_override > DEFAULT_LIMITS.hard_max_rps:
            raise ValueError(
                f"rps_override must be in (0, {DEFAULT_LIMITS.hard_max_rps}], got {rps_override}."
            )
        for p in phases:
            p["target_rps"] = rps_override

    if duration_override is not None:
        if duration_override <= 0 or duration_override > DEFAULT_LIMITS.max_duration_seconds:
            raise ValueError(
                f"duration_override must be in (0, {DEFAULT_LIMITS.max_duration_seconds}]."
            )
        total_orig = sum(float(p.get("duration_seconds", 0.0)) for p in phases)
        if total_orig > 0:
            scale = duration_override / total_orig
            for p in phases:
                p["duration_seconds"] = round(max(1.0, float(p["duration_seconds"]) * scale), 3)

    return ScenarioConfig(**raw)
