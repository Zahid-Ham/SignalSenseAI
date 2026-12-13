"""Protection-aware telemetry savings estimation and what-if simulation engine."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.intelligence.cost_estimation.models import (
    CostSnapshotDomain,
    SavingsScenarioValues,
    SignalSavingsItem,
)
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.units import require_fraction, round_money


class SavingsEstimator:
    """Translates eligible Command 9 waste findings into conservative financial projections."""

    calculation_version: str = "1.0.0"

    def estimate_savings(
        self,
        *,
        cost_snapshot: CostSnapshotDomain,
        pricing: PricingProfileSpec,
        findings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Compute non-overlapping, protection-enforced savings from persisted findings."""
        sig_baselines: dict[str, Decimal] = {}
        for sig, info in cost_snapshot.signal_breakdown.items():
            if info.get("available") and info.get("monthly_cost") is not None:
                sig_baselines[sig] = Decimal(str(info["monthly_cost"]))

        # Strictly filter to eligible_for_review findings; protected/unknown never enter savings
        eligible = [f for f in findings if f.get("protection_status") == "eligible_for_review"]
        protected = [f for f in findings if f.get("protection_status") != "eligible_for_review"]

        items: list[SignalSavingsItem] = []

        # 1) Metrics savings: deduplicate overlapping candidate labels on the same (service, metric)
        if "metrics" in sig_baselines:
            m_baseline = sig_baselines["metrics"]
            metric_findings = [f for f in eligible if f.get("signal_type") == "metrics"]
            # Group by (service_id, metric_name) -> take max projected reduction (non-additive)
            best_by_metric: dict[tuple[str, str], tuple[int, str]] = {}
            for f in metric_findings:
                meas = f.get("observed_measurements") or {}
                evid = f.get("supporting_evidence") or {}
                mname = str(evid.get("metric_name") or f.get("target_identifier") or "")
                red = int(meas.get("potential_series_reduction") or 0)
                if red <= 0:
                    continue
                key = (str(f["service_id"]), mname)
                cur = best_by_metric.get(key)
                if cur is None or red > cur[0]:
                    best_by_metric[key] = (red, str(f.get("id") or f.get("finding_key") or ""))

            # Sum non-overlapping metric reductions per service, capped by service baseline
            svc_attrs = {s.service_id: s for s in cost_snapshot.service_attributions}
            by_svc_red: dict[str, list[tuple[int, str]]] = defaultdict(list)
            for (sid, _), val in best_by_metric.items():
                by_svc_red[sid].append(val)

            for sid, entries in sorted(by_svc_red.items()):
                total_red = sum(v[0] for v in entries)
                fids = [v[1] for v in entries]
                svc_base = (
                    svc_attrs[sid].metrics_monthly_cost
                    if sid in svc_attrs and svc_attrs[sid].metrics_monthly_cost is not None
                    else m_baseline
                )
                if pricing.metric_billing_model == "active_series":
                    raw_opt = Decimal(total_red) * pricing.metric_price_per_active_series_month
                else:
                    raw_opt = svc_base * Decimal("0.25")
                opt_sav = min(svc_base, round_money(raw_opt, 4))
                base_sav = round_money(opt_sav * Decimal("0.75"), 4)
                cons_sav = round_money(opt_sav * Decimal("0.50"), 4)
                items.append(
                    SignalSavingsItem(
                        signal="metrics",
                        service_id=sid,
                        related_finding_ids=fids,
                        baseline_monthly_cost=svc_base,
                        scenarios=SavingsScenarioValues(
                            conservative_monthly_savings=cons_sav,
                            base_monthly_savings=base_sav,
                            optimistic_monthly_savings=opt_sav,
                            conservative_projected_cost=round_money(svc_base - cons_sav, 4),
                            base_projected_cost=round_money(svc_base - base_sav, 4),
                            optimistic_projected_cost=round_money(svc_base - opt_sav, 4),
                            assumptions={
                                "conservative": "50% of non-overlapping projected series reduction",
                                "base": "75% of non-overlapping projected series reduction",
                                "optimistic": "100% of non-overlapping projected series reduction",
                            },
                        ),
                        currency=cost_snapshot.currency,
                        diagnostic_risk="medium",
                        confidence="medium",
                        overlap_notes=[
                            "Multiple candidate labels on the same metric use max reduction "
                            "to prevent double-counting."
                        ],
                        limitations=[
                            "Assumes label removal does not break downstream PromQL aggregations."
                        ],
                    )
                )

        # 2) Logs savings: group by service, cap removable share at observed sample share <= 0.9
        if "logs" in sig_baselines:
            l_baseline = sig_baselines["logs"]
            svc_attrs = {s.service_id: s for s in cost_snapshot.service_attributions}
            log_by_svc: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for f in eligible:
                if f.get("signal_type") == "logs":
                    log_by_svc[str(f["service_id"])].append(f)

            for sid, flist in sorted(log_by_svc.items()):
                svc_base = (
                    svc_attrs[sid].logs_monthly_cost
                    if sid in svc_attrs and svc_attrs[sid].logs_monthly_cost is not None
                    else l_baseline
                )
                share_sum = sum(
                    Decimal(
                        str(
                            (f.get("observed_measurements") or {}).get("share_of_inspected_logs")
                            or 0
                        )
                    )
                    for f in flist
                )
                capped_share = min(Decimal("0.90"), share_sum)
                opt_sav = min(svc_base, round_money(svc_base * capped_share, 4))
                base_sav = round_money(opt_sav * Decimal("0.70"), 4)
                cons_sav = round_money(opt_sav * Decimal("0.40"), 4)
                items.append(
                    SignalSavingsItem(
                        signal="logs",
                        service_id=sid,
                        related_finding_ids=[
                            str(f.get("id") or f.get("finding_key") or "") for f in flist
                        ],
                        baseline_monthly_cost=svc_base,
                        scenarios=SavingsScenarioValues(
                            conservative_monthly_savings=cons_sav,
                            base_monthly_savings=base_sav,
                            optimistic_monthly_savings=opt_sav,
                            conservative_projected_cost=round_money(svc_base - cons_sav, 4),
                            base_projected_cost=round_money(svc_base - base_sav, 4),
                            optimistic_projected_cost=round_money(svc_base - opt_sav, 4),
                            assumptions={
                                "conservative": "40% reduction of eligible repetitive log share",
                                "base": "70% reduction of eligible repetitive log share",
                                "optimistic": (
                                    "100% suppression of eligible repetitive logs (capped at 90%)"
                                ),
                            },
                        ),
                        currency=cost_snapshot.currency,
                        diagnostic_risk="low",
                        confidence="medium",
                        limitations=[
                            "Based on bounded Loki sample share; protected logs excluded."
                        ],
                    )
                )

        # 3) Traces savings: only eligible healthy trace groups
        eligible_trace_baseline = Decimal("0")
        if "traces" in sig_baselines:
            t_baseline = sig_baselines["traces"]
            tr_findings = [f for f in eligible if f.get("signal_type") == "traces"]
            if tr_findings:
                healthy_share = min(
                    Decimal("0.90"),
                    sum(
                        Decimal(
                            str(
                                (f.get("observed_measurements") or {}).get(
                                    "share_of_inspected_traces"
                                )
                                or 0
                            )
                        )
                        for f in tr_findings
                    ),
                )
                eligible_trace_baseline = t_baseline * healthy_share
                # Conservative: keep 50% healthy; Base: keep 25%; Optimistic: keep 10%
                cons_sav = min(
                    t_baseline, round_money(eligible_trace_baseline * Decimal("0.50"), 4)
                )
                base_sav = min(
                    t_baseline, round_money(eligible_trace_baseline * Decimal("0.75"), 4)
                )
                opt_sav = min(t_baseline, round_money(eligible_trace_baseline * Decimal("0.90"), 4))
                items.append(
                    SignalSavingsItem(
                        signal="traces",
                        service_id="all",
                        related_finding_ids=[
                            str(f.get("id") or f.get("finding_key") or "") for f in tr_findings
                        ],
                        baseline_monthly_cost=t_baseline,
                        scenarios=SavingsScenarioValues(
                            conservative_monthly_savings=cons_sav,
                            base_monthly_savings=base_sav,
                            optimistic_monthly_savings=opt_sav,
                            conservative_projected_cost=round_money(t_baseline - cons_sav, 4),
                            base_projected_cost=round_money(t_baseline - base_sav, 4),
                            optimistic_projected_cost=round_money(t_baseline - opt_sav, 4),
                            assumptions={
                                "conservative": "50% retention of eligible healthy trace groups",
                                "base": "25% retention of eligible healthy trace groups",
                                "optimistic": "10% retention of eligible healthy trace groups",
                            },
                        ),
                        currency=cost_snapshot.currency,
                        diagnostic_risk="low",
                        confidence="medium",
                        limitations=[
                            "Protected slow, error, incomplete, and decline traces remain at 100%."
                        ],
                    )
                )

        baseline_total = cost_snapshot.monthly_total_cost or Decimal("0")
        cons_total = min(
            baseline_total,
            round_money(
                sum((i.scenarios.conservative_monthly_savings for i in items), Decimal("0")), 4
            ),
        )
        base_total = min(
            baseline_total,
            round_money(sum((i.scenarios.base_monthly_savings for i in items), Decimal("0")), 4),
        )
        opt_total = min(
            baseline_total,
            round_money(
                sum((i.scenarios.optimistic_monthly_savings for i in items), Decimal("0")), 4
            ),
        )

        return {
            "baseline_monthly_cost": baseline_total,
            "currency": cost_snapshot.currency,
            "conservative_monthly_savings": cons_total,
            "base_monthly_savings": base_total,
            "optimistic_monthly_savings": opt_total,
            "protected_findings_excluded": len(protected),
            "eligible_findings_used": len(eligible),
            "eligible_trace_baseline": eligible_trace_baseline,
            "items": items,
        }

    def simulate_what_if(
        self,
        *,
        cost_snapshot: CostSnapshotDomain,
        pricing: PricingProfileSpec,
        findings: list[dict[str, Any]],
        healthy_trace_retention_fraction: Decimal = Decimal("0.25"),
        eligible_log_reduction_fraction: Decimal = Decimal("0.70"),
        candidate_metric_series_reduction_fraction: Decimal = Decimal("0.75"),
    ) -> dict[str, Any]:
        """Run a read-only hypothetical what-if simulation without altering telemetry."""
        tr_ret = require_fraction(
            healthy_trace_retention_fraction, field_name="healthy_trace_retention_fraction"
        )
        log_red = require_fraction(
            eligible_log_reduction_fraction, field_name="eligible_log_reduction_fraction"
        )
        met_red = require_fraction(
            candidate_metric_series_reduction_fraction,
            field_name="candidate_metric_series_reduction_fraction",
        )

        savings_res = self.estimate_savings(
            cost_snapshot=cost_snapshot, pricing=pricing, findings=findings
        )
        opt_by_sig: dict[str, Decimal] = defaultdict(Decimal)
        for item in savings_res["items"]:
            opt_by_sig[item.signal] += item.scenarios.optimistic_monthly_savings

        m_sav = round_money(opt_by_sig["metrics"] * met_red, 4)
        l_sav = round_money(opt_by_sig["logs"] * log_red, 4)
        elig_tr_base = savings_res.get("eligible_trace_baseline", Decimal("0"))
        t_sav = (
            round_money(elig_tr_base * (Decimal("1") - tr_ret), 4)
            if elig_tr_base > Decimal("0")
            else Decimal("0")
        )

        baseline = cost_snapshot.monthly_total_cost or Decimal("0")
        total_sav = min(baseline, round_money(m_sav + l_sav + t_sav, 4))
        projected = round_money(max(Decimal("0"), baseline - total_sav), 4)
        pct = (
            float(round_money((total_sav * Decimal("100")) / baseline, 2))
            if baseline > Decimal("0")
            else 0.0
        )

        return {
            "baseline_monthly_cost": baseline,
            "projected_monthly_cost": projected,
            "potential_monthly_savings": total_sav,
            "savings_percentage": pct,
            "currency": cost_snapshot.currency,
            "signal_savings": {
                "metrics": m_sav,
                "logs": l_sav,
                "traces": t_sav,
            },
            "protected_findings_excluded": savings_res["protected_findings_excluded"],
            "assumptions": {
                "healthy_trace_retention_fraction": str(tr_ret),
                "eligible_log_reduction_fraction": str(log_red),
                "candidate_metric_series_reduction_fraction": str(met_red),
                "protected_telemetry_retained": "100% (cannot be overridden)",
            },
            "warnings": cost_snapshot.warnings,
            "limitations": [
                "Hypothetical simulation only; no Collector or retention policy was modified.",
                "Short-window projections assume observed rates remain constant.",
            ],
        }
