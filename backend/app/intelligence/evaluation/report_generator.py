"""Machine-readable JSON/CSV and judge-facing Markdown evaluation report generator (Command 15)."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def export_evaluation_artifacts(
    *,
    evaluation_id: str,
    evaluation_data: dict[str, Any],
    evaluations_dir: Path,
    exports_dir: Path,
) -> dict[str, str]:
    """Write JSON, CSV, and Markdown report artifacts to data/evaluations/ and data/exports/."""
    evaluations_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)

    json_path = evaluations_dir / f"{evaluation_id}_report.json"
    csv_path = exports_dir / f"{evaluation_id}_comparison.csv"
    md_path = evaluations_dir / f"{evaluation_id}_report.md"

    json_path.write_text(json.dumps(evaluation_data, indent=2, default=str), encoding="utf-8")

    comp = evaluation_data.get("comparison") or {}
    signals = comp.get("signal_comparisons") or []
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "metric",
                "unit",
                "baseline",
                "optimised",
                "absolute_reduction",
                "reduction_pct",
                "status",
                "note",
            ]
        )
        for s in signals:
            writer.writerow(
                [
                    s.get("name"),
                    s.get("unit"),
                    s.get("baseline_value"),
                    s.get("optimised_value"),
                    s.get("absolute_reduction"),
                    s.get("reduction_pct"),
                    s.get("status"),
                    s.get("note"),
                ]
            )

    lines = [
        f"# SignalSense AI Evaluation Report — `{evaluation_data.get('name', evaluation_id)}`",
        "",
        f"- **Evaluation ID:** `{evaluation_id}`",
        f"- **Type:** `{evaluation_data.get('experiment_type')}`",
        f"- **Status:** `{evaluation_data.get('status')}`",
        f"- **Generated At (UTC):** `{datetime.now(UTC).isoformat()}`",
        "",
        "## Telemetry Comparison",
        "",
        "| Metric | Unit | Baseline | Optimised | Change (%) | Status |",
        "|---|---|---:|---:|---:|---|",
    ]
    for s in signals:
        lines.append(
            f"| {s.get('name')} | {s.get('unit')} | {s.get('baseline_value')} | "
            f"{s.get('optimised_value')} | {s.get('reduction_pct')}% | {s.get('status')} |"
        )
    lines.extend(["", "## Diagnostic Retention (Independent Ground Truth)", ""])
    lines.append("| Category | Expected | Observed | Missing | Retention (%) | Status |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for r in comp.get("retention_results") or []:
        lines.append(
            f"| {r.get('category')} | {r.get('expected_count')} | {r.get('observed_count')} | "
            f"{r.get('missing_count')} | {r.get('retention_pct')}% | {r.get('status')} |"
        )

    fin = comp.get("financial_comparison") or {}
    lines.extend(
        [
            "",
            "## Financial Impact (Illustrative Pricing Assumptions)",
            "",
            f"- Baseline Estimated Log Monthly Cost: "
            f"`${fin.get('baseline_estimated_log_monthly_usd')}` {fin.get('currency', 'USD')}",
            f"- Optimised Estimated Log Monthly Cost: "
            f"`${fin.get('optimised_estimated_log_monthly_usd')}` {fin.get('currency', 'USD')}",
            f"- Achieved Log Monthly Savings: "
            f"`${fin.get('achieved_log_monthly_savings_usd')}` "
            f"({fin.get('achieved_log_savings_pct')}%)",
            f"- Trace Optimisation Status: `{fin.get('trace_optimisation_status')}`",
            f"- Metric Optimisation Status: `{fin.get('metric_optimisation_status')}`",
        ]
    )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "json_report_path": str(json_path),
        "csv_export_path": str(csv_path),
        "markdown_report_path": str(md_path),
    }
