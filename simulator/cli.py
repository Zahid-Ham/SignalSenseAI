"""Command-line interface for the SignalSense AI deterministic traffic simulator."""

import argparse
import json
from collections.abc import Sequence

from pydantic import ValidationError

from simulator.scenario_loader import compute_config_fingerprint, list_scenario_names, load_scenario
from simulator.traffic_generator import build_workload_plan
from simulator.workload_runner import run_workload


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m simulator",
        description="SignalSense AI deterministic traffic simulator and incident injector.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-scenarios", help="List available workload scenarios.")

    for cmd_name in ("validate", "plan", "run"):
        p = sub.add_parser(cmd_name, help=f"{cmd_name.capitalize()} a workload scenario.")
        p.add_argument("--scenario", required=True, help="Scenario name or JSON file path.")
        p.add_argument("--seed", type=int, default=None, help="Override random seed.")
        p.add_argument("--rps", type=float, default=None, help="Override target requests/second.")
        p.add_argument("--duration", type=float, default=None, help="Override total duration (s).")
        p.add_argument(
            "--max-concurrency", type=int, default=None, help="Override max concurrent requests."
        )
        p.add_argument("--timeout", type=float, default=None, help="Override request timeout (s).")
        if cmd_name == "run":
            p.add_argument("--output-dir", default=None, help="Override output directory.")
            p.add_argument(
                "--dry-run",
                action="store_true",
                help="Validate and print plan summary without sending traffic.",
            )
            p.add_argument("--no-csv", action="store_true", help="Disable CSV export.")
    return parser


def _print_plan_summary(scenario_name: str, scenario, plan, plan_fp: str, cfg_fp: str) -> None:
    fault_count = sum(1 for r in plan if r.intended_fault_mode != "none")
    noise_count = sum(1 for r in plan if r.intended_noise_mode != "none")
    summary = {
        "scenario": scenario_name,
        "version": scenario.version,
        "seed": scenario.seed,
        "planned_duration_s": round(sum(p.duration_seconds for p in scenario.phases), 3),
        "planned_request_count": len(plan),
        "max_concurrency": scenario.max_concurrency,
        "planned_fault_count": fault_count,
        "planned_noise_count": noise_count,
        "config_fingerprint": cfg_fp,
        "workload_plan_fingerprint": plan_fp,
    }
    print(json.dumps(summary, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "list-scenarios":
        for name in list_scenario_names():
            print(name)
        return 0

    try:
        scenario = load_scenario(
            args.scenario,
            seed_override=args.seed,
            rps_override=args.rps,
            duration_override=args.duration,
            max_concurrency_override=args.max_concurrency,
            timeout_override=args.timeout,
        )
    except (FileNotFoundError, ValidationError, ValueError) as exc:
        print(f"Validation error: {exc}")
        return 2

    cfg_fp = compute_config_fingerprint(scenario)
    plan, plan_fp = build_workload_plan(scenario)

    if args.command in ("validate", "plan") or getattr(args, "dry_run", False):
        _print_plan_summary(scenario.name, scenario, plan, plan_fp, cfg_fp)
        return 0

    try:
        summary = run_workload(
            scenario,
            output_dir=args.output_dir,
            write_csv=not args.no_csv,
        )
    except KeyboardInterrupt:
        print("Workload interrupted by user.")
        return 130
    except Exception as exc:
        print(f"Runtime error: {exc}")
        return 1

    print(json.dumps(summary.model_dump(mode="json"), indent=2))
    return 0 if summary.completion_status == "completed" else 130
