"""Restricted host-side OpenTelemetry Collector configuration validator (Command 13)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.policies.config_registry import safe_resolve_within  # noqa: E402
from app.policies.policy_validator import SubprocessCollectorValidator  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate an OpenTelemetry Collector YAML config.")
    parser.add_argument(
        "--config",
        default="infrastructure/otel-collector/config.yaml",
        help="Path relative to repository root inside infrastructure/otel-collector/.",
    )
    args = parser.parse_args()

    collector_dir = (REPO_ROOT / "infrastructure" / "otel-collector").resolve()
    target = safe_resolve_within(REPO_ROOT, Path(args.config))
    safe_resolve_within(collector_dir, target)
    if not target.exists():
        print(f"ERROR: Configuration file not found: {target}", file=sys.stderr)
        return 2

    validator = SubprocessCollectorValidator()
    ok, output = validator.validate_yaml(target.read_text(encoding="utf-8"))
    print(f"config={target} valid={ok}")
    print(output)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
