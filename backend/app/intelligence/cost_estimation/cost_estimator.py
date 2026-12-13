"""Unit-safe telemetry cost estimator coordinating signals, retention, and projections."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.intelligence.cost_estimation.cost_attribution import attribute_costs_by_service
from app.intelligence.cost_estimation.models import (
    CompletenessStatus,
    CostComponentEstimate,
    CostSnapshotDomain,
    VolumeEstimateBundle,
)
from app.intelligence.cost_estimation.pricing_engine import PricingProfileSpec
from app.intelligence.cost_estimation.units import (
    SECONDS_PER_DAY,
    bytes_to_decimal_gb,
    count_to_millions,
    project_quantity,
    round_money,
)


class CostEstimator:
    """Computes transparent, non-overlapping telemetry costs from VolumeEstimateBundle."""

    algorithm_version: str = "1.0.0"

    def estimate_costs(
        self,
        *,
        volumes: VolumeEstimateBundle,
        pricing: PricingProfileSpec,
        pricing_profile_id: str,
    ) -> CostSnapshotDomain:
        obs_secs = volumes.observation_seconds
        day_secs = SECONDS_PER_DAY
        month_secs = SECONDS_PER_DAY * Decimal(pricing.billing_month_days)
        components: list[CostComponentEstimate] = []
        warnings = list(volumes.warnings)

        # 1) Metrics costs
        if volumes.metrics_available:
            if pricing.metric_billing_model == "active_series":
                series_cnt = Decimal(volumes.active_series_total or 0)
                monthly_cost = round_money(
                    series_cnt * pricing.metric_price_per_active_series_month, 4
                )
                daily_cost = round_money(monthly_cost / Decimal(pricing.billing_month_days), 4)
                obs_cost = round_money((monthly_cost * obs_secs) / month_secs, 4)
                components.append(
                    CostComponentEstimate(
                        component_name="metrics_active_series",
                        signal="metrics",
                        quantity_observed=series_cnt,
                        quantity_monthly=series_cnt,
                        quantity_unit="active_series",
                        applied_rate=pricing.metric_price_per_active_series_month,
                        pricing_unit=f"{pricing.currency}/series-month",
                        formula="active_series * price_per_active_series_month",
                        observed_window_cost=obs_cost,
                        daily_cost=daily_cost,
                        monthly_cost=monthly_cost,
                        currency=pricing.currency,
                        provenance_category="directly_measured",
                        assumptions=[
                            "Assumes observed series remain active across the billing month."
                        ],
                        confidence="medium",
                    )
                )
            else:
                pts_obs = volumes.metric_samples_observed or Decimal("0")
                pts_day = project_quantity(
                    pts_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                pts_month = project_quantity(
                    pts_obs, observation_seconds=obs_secs, projection_seconds=month_secs
                )
                obs_cost = round_money(
                    count_to_millions(pts_obs) * pricing.metric_price_per_million_samples, 4
                )
                daily_cost = round_money(
                    count_to_millions(pts_day) * pricing.metric_price_per_million_samples, 4
                )
                monthly_cost = round_money(
                    count_to_millions(pts_month) * pricing.metric_price_per_million_samples, 4
                )
                components.append(
                    CostComponentEstimate(
                        component_name="metrics_sample_ingestion",
                        signal="metrics",
                        quantity_observed=pts_obs,
                        quantity_monthly=round_money(pts_month, 2),
                        quantity_unit="samples",
                        applied_rate=pricing.metric_price_per_million_samples,
                        pricing_unit=f"{pricing.currency}/1M_samples",
                        formula="(samples / 1_000_000) * price_per_million_samples",
                        observed_window_cost=obs_cost,
                        daily_cost=daily_cost,
                        monthly_cost=monthly_cost,
                        currency=pricing.currency,
                        provenance_category="derived_from_counters",
                        assumptions=["Steady-rate linear projection from observation window."],
                        confidence="medium",
                    )
                )

            if pricing.metric_storage_enabled:
                pts_obs = volumes.metric_samples_observed or Decimal("0")
                pts_day = project_quantity(
                    pts_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                daily_bytes = pts_day * Decimal(pricing.metric_bytes_per_sample_estimate)
                retained_gb = bytes_to_decimal_gb(
                    daily_bytes * Decimal(pricing.metric_retention_days)
                )
                storage_monthly = round_money(
                    retained_gb * pricing.metric_price_per_gb_month_storage, 4
                )
                components.append(
                    CostComponentEstimate(
                        component_name="metrics_retention_storage",
                        signal="metrics",
                        quantity_observed=round_money(bytes_to_decimal_gb(daily_bytes), 6),
                        quantity_monthly=round_money(retained_gb, 6),
                        quantity_unit="GB_month",
                        applied_rate=pricing.metric_price_per_gb_month_storage,
                        pricing_unit=f"{pricing.currency}/GB-month",
                        formula=(
                            "daily_samples * bytes_per_sample * retention_days / 1e9 "
                            "* price_per_gb_month"
                        ),
                        observed_window_cost=Decimal("0"),
                        daily_cost=round_money(
                            storage_monthly / Decimal(pricing.billing_month_days), 4
                        ),
                        monthly_cost=storage_monthly,
                        currency=pricing.currency,
                        provenance_category="configured_assumption",
                        assumptions=[
                            f"Steady-state {pricing.metric_retention_days}-day retention at "
                            f"{pricing.metric_bytes_per_sample_estimate} bytes/sample."
                        ],
                        confidence="low",
                    )
                )

        # 2) Logs costs
        if volumes.logs_available:
            log_bytes_obs = volumes.log_estimated_bytes_observed or Decimal("0")
            log_recs_obs = volumes.log_records_observed or Decimal("0")
            if pricing.log_billing_model == "per_gb_ingested":
                gb_obs = bytes_to_decimal_gb(log_bytes_obs)
                gb_day = project_quantity(
                    gb_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                gb_month = project_quantity(
                    gb_obs, observation_seconds=obs_secs, projection_seconds=month_secs
                )
                components.append(
                    CostComponentEstimate(
                        component_name="logs_ingestion",
                        signal="logs",
                        quantity_observed=round_money(gb_obs, 6),
                        quantity_monthly=round_money(gb_month, 6),
                        quantity_unit="GB",
                        applied_rate=pricing.log_price_per_gb_ingested,
                        pricing_unit=f"{pricing.currency}/GB",
                        formula="(estimated_log_bytes / 1e9) * price_per_gb_ingested",
                        observed_window_cost=round_money(
                            gb_obs * pricing.log_price_per_gb_ingested, 4
                        ),
                        daily_cost=round_money(gb_day * pricing.log_price_per_gb_ingested, 4),
                        monthly_cost=round_money(gb_month * pricing.log_price_per_gb_ingested, 4),
                        currency=pricing.currency,
                        provenance_category="sample_based_estimate",
                        assumptions=["Uses sampled UTF-8 payload + configured metadata overhead."],
                        confidence="medium",
                    )
                )
            else:
                recs_day = project_quantity(
                    log_recs_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                recs_month = project_quantity(
                    log_recs_obs, observation_seconds=obs_secs, projection_seconds=month_secs
                )
                components.append(
                    CostComponentEstimate(
                        component_name="logs_record_ingestion",
                        signal="logs",
                        quantity_observed=log_recs_obs,
                        quantity_monthly=round_money(recs_month, 2),
                        quantity_unit="records",
                        applied_rate=pricing.log_price_per_million_records,
                        pricing_unit=f"{pricing.currency}/1M_records",
                        formula="(log_records / 1_000_000) * price_per_million_records",
                        observed_window_cost=round_money(
                            count_to_millions(log_recs_obs) * pricing.log_price_per_million_records,
                            4,
                        ),
                        daily_cost=round_money(
                            count_to_millions(recs_day) * pricing.log_price_per_million_records, 4
                        ),
                        monthly_cost=round_money(
                            count_to_millions(recs_month) * pricing.log_price_per_million_records, 4
                        ),
                        currency=pricing.currency,
                        provenance_category="derived_from_counters",
                        assumptions=["Derived from Loki count_over_time aggregation."],
                        confidence="high",
                    )
                )

            if pricing.log_storage_enabled:
                gb_day = project_quantity(
                    bytes_to_decimal_gb(log_bytes_obs),
                    observation_seconds=obs_secs,
                    projection_seconds=day_secs,
                )
                retained_gb = (
                    gb_day
                    * Decimal(pricing.log_retention_days)
                    * pricing.log_storage_to_ingestion_ratio
                )
                storage_monthly = round_money(
                    retained_gb * pricing.log_price_per_gb_month_storage, 4
                )
                components.append(
                    CostComponentEstimate(
                        component_name="logs_retention_storage",
                        signal="logs",
                        quantity_observed=round_money(gb_day, 6),
                        quantity_monthly=round_money(retained_gb, 6),
                        quantity_unit="GB_month",
                        applied_rate=pricing.log_price_per_gb_month_storage,
                        pricing_unit=f"{pricing.currency}/GB-month",
                        formula=(
                            "daily_log_gb * retention_days * compression_ratio * price_per_gb_month"
                        ),
                        observed_window_cost=Decimal("0"),
                        daily_cost=round_money(
                            storage_monthly / Decimal(pricing.billing_month_days), 4
                        ),
                        monthly_cost=storage_monthly,
                        currency=pricing.currency,
                        provenance_category="configured_assumption",
                        assumptions=[
                            f"Steady-state {pricing.log_retention_days}-day retention with "
                            f"storage ratio {pricing.log_storage_to_ingestion_ratio}."
                        ],
                        confidence="low",
                    )
                )

        # 3) Traces costs
        if volumes.traces_available:
            tr_bytes_obs = volumes.trace_estimated_bytes_observed or Decimal("0")
            spans_obs = (
                volumes.accepted_spans_observed
                if volumes.accepted_spans_observed is not None
                else (volumes.exported_spans_observed or Decimal("0"))
            )
            if pricing.trace_billing_model == "per_gb_ingested":
                gb_obs = bytes_to_decimal_gb(tr_bytes_obs)
                gb_day = project_quantity(
                    gb_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                gb_month = project_quantity(
                    gb_obs, observation_seconds=obs_secs, projection_seconds=month_secs
                )
                components.append(
                    CostComponentEstimate(
                        component_name="traces_ingestion",
                        signal="traces",
                        quantity_observed=round_money(gb_obs, 6),
                        quantity_monthly=round_money(gb_month, 6),
                        quantity_unit="GB",
                        applied_rate=pricing.trace_price_per_gb_ingested,
                        pricing_unit=f"{pricing.currency}/GB",
                        formula="(spans * bytes_per_span_estimate / 1e9) * price_per_gb_ingested",
                        observed_window_cost=round_money(
                            gb_obs * pricing.trace_price_per_gb_ingested, 4
                        ),
                        daily_cost=round_money(gb_day * pricing.trace_price_per_gb_ingested, 4),
                        monthly_cost=round_money(gb_month * pricing.trace_price_per_gb_ingested, 4),
                        currency=pricing.currency,
                        provenance_category="configured_assumption",
                        assumptions=[
                            f"Uses {pricing.trace_bytes_per_span_estimate} B/span estimate."
                        ],
                        confidence="low",
                    )
                )
            else:
                spans_day = project_quantity(
                    spans_obs, observation_seconds=obs_secs, projection_seconds=day_secs
                )
                spans_month = project_quantity(
                    spans_obs, observation_seconds=obs_secs, projection_seconds=month_secs
                )
                components.append(
                    CostComponentEstimate(
                        component_name="traces_span_ingestion",
                        signal="traces",
                        quantity_observed=spans_obs,
                        quantity_monthly=round_money(spans_month, 2),
                        quantity_unit="spans",
                        applied_rate=pricing.trace_price_per_million_spans,
                        pricing_unit=f"{pricing.currency}/1M_spans",
                        formula="(spans / 1_000_000) * price_per_million_spans",
                        observed_window_cost=round_money(
                            count_to_millions(spans_obs) * pricing.trace_price_per_million_spans, 4
                        ),
                        daily_cost=round_money(
                            count_to_millions(spans_day) * pricing.trace_price_per_million_spans, 4
                        ),
                        monthly_cost=round_money(
                            count_to_millions(spans_month) * pricing.trace_price_per_million_spans,
                            4,
                        ),
                        currency=pricing.currency,
                        provenance_category="derived_from_counters",
                        assumptions=["Derived from Collector span counters."],
                        confidence="medium",
                    )
                )

            if pricing.trace_storage_enabled:
                gb_day = project_quantity(
                    bytes_to_decimal_gb(tr_bytes_obs),
                    observation_seconds=obs_secs,
                    projection_seconds=day_secs,
                )
                retained_gb = (
                    gb_day
                    * Decimal(pricing.trace_retention_days)
                    * pricing.trace_storage_to_ingestion_ratio
                )
                storage_monthly = round_money(
                    retained_gb * pricing.trace_price_per_gb_month_storage, 4
                )
                components.append(
                    CostComponentEstimate(
                        component_name="traces_retention_storage",
                        signal="traces",
                        quantity_observed=round_money(gb_day, 6),
                        quantity_monthly=round_money(retained_gb, 6),
                        quantity_unit="GB_month",
                        applied_rate=pricing.trace_price_per_gb_month_storage,
                        pricing_unit=f"{pricing.currency}/GB-month",
                        formula=(
                            "daily_trace_gb * retention_days * compression_ratio "
                            "* price_per_gb_month"
                        ),
                        observed_window_cost=Decimal("0"),
                        daily_cost=round_money(
                            storage_monthly / Decimal(pricing.billing_month_days), 4
                        ),
                        monthly_cost=storage_monthly,
                        currency=pricing.currency,
                        provenance_category="configured_assumption",
                        assumptions=[
                            f"Steady-state {pricing.trace_retention_days}-day retention with "
                            f"storage ratio {pricing.trace_storage_to_ingestion_ratio}."
                        ],
                        confidence="low",
                    )
                )

        # Completeness & totals
        avail_count = sum(
            [volumes.metrics_available, volumes.logs_available, volumes.traces_available]
        )
        if avail_count == 0:
            completeness: CompletenessStatus = "unavailable"
        elif avail_count < 3:
            completeness = "partial"
        else:
            completeness = "complete"

        obs_total = (
            round_money(
                sum((c.observed_window_cost or Decimal("0") for c in components), Decimal("0")), 4
            )
            if components
            else None
        )
        daily_total = (
            round_money(sum((c.daily_cost or Decimal("0") for c in components), Decimal("0")), 4)
            if components
            else None
        )
        monthly_total = (
            round_money(sum((c.monthly_cost or Decimal("0") for c in components), Decimal("0")), 4)
            if components
            else None
        )

        # Signal breakdown
        signal_breakdown: dict[str, dict[str, Any]] = {}
        for sig in ("metrics", "logs", "traces"):
            sig_comps = [c for c in components if c.signal == sig]
            if not sig_comps:
                signal_breakdown[sig] = {
                    "available": False,
                    "monthly_cost": None,
                    "share_pct": None,
                }
                continue
            m_sum = round_money(
                sum((c.monthly_cost or Decimal("0") for c in sig_comps), Decimal("0")), 4
            )
            d_sum = round_money(
                sum((c.daily_cost or Decimal("0") for c in sig_comps), Decimal("0")), 4
            )
            o_sum = round_money(
                sum((c.observed_window_cost or Decimal("0") for c in sig_comps), Decimal("0")), 4
            )
            share_pct = (
                float(round_money((m_sum * Decimal("100")) / monthly_total, 2))
                if monthly_total and monthly_total > Decimal("0")
                else None
            )
            signal_breakdown[sig] = {
                "available": True,
                "observed_window_cost": str(o_sum),
                "daily_cost": str(d_sum),
                "monthly_cost": str(m_sum),
                "share_pct_of_known_subtotal": share_pct,
            }

        service_attrs, unattributed = attribute_costs_by_service(
            volumes=volumes, components=components, pricing=pricing
        )

        return CostSnapshotDomain(
            window_start=volumes.window_start,
            window_end=volumes.window_end,
            observation_seconds=obs_secs,
            pricing_profile_id=pricing_profile_id,
            pricing_profile_name=pricing.profile_name,
            pricing_version=pricing.pricing_version,
            currency=pricing.currency,
            is_illustrative=pricing.is_illustrative,
            completeness=completeness,
            components=components,
            signal_breakdown=signal_breakdown,
            service_attributions=service_attrs,
            unattributed_monthly_cost=unattributed,
            observed_window_total_cost=obs_total,
            daily_total_cost=daily_total,
            monthly_total_cost=monthly_total,
            provenance=volumes.provenance,
            warnings=warnings,
            algorithm_version=self.algorithm_version,
        )
