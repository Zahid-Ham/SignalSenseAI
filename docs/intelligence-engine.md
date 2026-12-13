# Intelligence Engine — Multi-Signal Telemetry Waste Detection (Command 9)

The SignalSense AI waste detection engine (`backend/app/intelligence/waste_detection/`) performs deterministic, explainable, read-only analysis across Prometheus metrics, Loki logs, and Tempo traces without modifying telemetry collection or applying sampling policies.

## 1. Architecture & Components

- **`CardinalityAnalyzer` (`cardinality_analyzer.py`):** Queries bounded Prometheus series (`/api/v1/series`), computes per-label distinct value counts, `uniqueness_ratio = distinct_label_values / series_containing_label`, coverage ratio, read-only dimension-reduction projection (`projected_series_count_without_label`), and optional equivalent preceding-window series growth.
- **`LogPatternAnalyzer` (`log_pattern_analyzer.py`) & `log_normalizer.py`:** Uses LogQL `count_over_time` aggregations for exact backend totals by service/severity and bounded `query_range` samples for linear-time template normalisation (replacing UUIDs, timestamps, 32/16-char trace/span IDs, `sim-/req-/ord-/pay-/sess-` IDs, IPv4, and `seq=N/M` while preserving HTTP status codes, error codes, exception types, and business outcomes).
- **`TraceWasteAnalyzer` (`trace_waste_analyzer.py`) & `trace_fingerprint.py`:** Searches Tempo (`/api/search`), retrieves bounded full OTLP traces (`/api/traces/{trace_id}`), computes order-independent structural fingerprints, handles external caller `traceparent` entry `SPAN_KIND_SERVER` roots accurately, and classifies traces into `healthy`, `technical_error`, `slow`, `business_decline`, `incomplete`, or `unknown`.
- **`WasteAnalyzer` (`waste_analyzer.py`):** Coordinates all three analysers concurrently under a configurable timeout (`analysis_timeout_seconds=25.0`), handles partial source availability (`status="partial"` vs `"failed"`), and deduplicates findings with protection taking precedence.

## 2. Diagnostic Protection Rules

Protection always takes precedence over waste severity or repetition count:
- **Protected Metric Dimensions:** `service_name`, `service_namespace`, `deployment_environment`, `job`, `instance`, `le` (histogram bucket boundaries), `method`/`http_method`, `route`/`http_route`, `status_code`, `outcome`, `error_type`.
- **Protected Log Categories:** `WARN`/`WARNING`/`ERROR`/`FATAL`/`CRITICAL`/`UNKNOWN` severities, exception metadata, and diagnostic/audit/security/failure keywords (`error`, `exception`, `auth`, `security`, `audit`, `declined`, `failed`, `timeout`, `incident`).
- **Protected Traces:** Technical failures (`STATUS_CODE_ERROR` / HTTP 5xx), slow traces exceeding operation/fallback thresholds (`500 ms` default, `250 ms` for user lookup), business declines (`HTTP 402`/`422`), incomplete traces, and unknown-duration traces.

## 3. Confidence, Severity & Diagnostic Risk

- **Evidence Confidence (`low`, `medium`, `high`):** Derived deterministically from `sample_size`, `min_sample_size`, `measurement_completeness` (`complete`, `sampled`, `partial`, `insufficient`), and threshold ratio — never presented as a calibrated probability.
- **Waste Severity (`low`, `medium`, `high`):** Derived from the ratio of the observed measurement to its configured heuristic threshold.
- **Diagnostic Risk (`low`, `medium`, `high`):** Reflects potential observability harm if the target telemetry were reduced or dropped.

## 4. Measurement Limitations

- All thresholds (`configs/thresholds.example.yaml`, `WasteDetectionThresholds`) are configurable demonstration heuristics, not universal production standards.
- Series counts, sampled UTF-8 log payload bytes, and inspected healthy trace counts are never equated to compressed storage bytes or monthly billing cost.

## 5. Telemetry Cost Intelligence & Savings Estimation (Command 10)

- **Financial Units (`units.py`):** Uses `decimal.Decimal` (`ROUND_HALF_UP` at reporting boundaries), distinguishing decimal GB (`1,000,000,000` bytes) from binary GiB (`1,073,741,824` bytes).
- **Pricing Profiles (`pricing_engine.py`, `configs/pricing.example.yaml`):** Provider-independent illustrative profiles (`illustrative-observability-standard`, USD, non-overlapping ingestion + optional steady-state retention storage). Every cost snapshot references an immutable `PricingSnapshotRecord`.
- **Volume & Provenance (`volume_estimator.py`):** Collects Prometheus series/sample counters (`otelcol_receiver_accepted_metric_points`), Loki `count_over_time` + sampled UTF-8 payload bytes + metadata overhead (`160` B/record), and Collector span counters (`otelcol_receiver_accepted_spans`) + `512` B/span estimate, tagging every quantity with explicit provenance (`directly_measured`, `derived_from_counters`, `sample_based_estimate`, `configured_assumption`, `unavailable`).
- **Cost & Service Attribution (`cost_estimator.py`, `cost_attribution.py`):** Computes observed-window, daily, and monthly projections; attributes costs to canonical services without double-counting distributed traces; places unattributable trace costs in `unattributed_monthly_cost`.
- **Savings & What-If Simulation (`savings_estimator.py`):** Consumes Command 9 findings, strictly excludes `protected` / non-eligible findings, deduplicates overlapping candidate labels on the same metric using max reduction, produces `conservative`/`base`/`optimistic` scenarios, and runs read-only hypothetical simulations without modifying Collector or retention configuration.

## 6. Incident Detection & Anomaly Intelligence (Command 11)

- **Sampling-Independent Health Metrics (`health_metrics.py`):** Queries Prometheus counters (`demo_http_requests_total`, `demo_http_technical_errors_total`, `demo_payments_declined_total`) and classic millisecond histograms (`demo_http_request_duration_ms_milliseconds_bucket` with `le` preserved in `histogram_quantile`), keeping missing/low-volume data distinct from `0.0`.
- **Rolling Baselines & Cold Start (`baseline_detector.py`):** Uses Median and scaled MAD (`1.4826 * MAD`, bounded below by configured floors) over historical non-incident observations; explicitly exposes `initialising`, `insufficient_data`, `ready`, and `stale` states.
- **Thresholds & Statistical Anomalies (`threshold_detector.py`, `anomaly_detector.py`):** Evaluates warning/critical error rates (`5%`/`15%`), P95 latency (`500 ms`/`1000 ms`), and relative baseline deviations (`2.0x` latency), while separating healthy traffic spikes (`request_rate` changes with healthy errors and latency) from technical incidents.
- **Lifecycle, Hysteresis & Correlation (`incident_classifier.py`, `incident_state_machine.py`, `recovery_detector.py`, `incident_correlator.py`):** Deduplicates active incidents by `sha256(service_id|category)`, validates `pending -> active -> recovering -> resolved` transitions, requires sustained recovery (`error_rate <= 2%`, `p95 <= 350 ms`, `min_consecutive_healthy=2`, `recovery_hold_seconds=30`), conservatively correlates concurrent multi-service failures, and exposes `GovernorHealthContract` for Command 14.

## 7. Explainable Optimisation Recommendation Engine (Command 12)

- **Hard Diagnostic Protection (`protection_rules.py`):** Centralised `evaluate_hard_protection()` protects core operational metrics (`demo_http_requests_total`, `demo_http_technical_errors_total`, histograms, `otelcol_*`), protected labels (`le`, etc.), protected log severities/keywords, and protected trace categories (`technical_error`, `business_decline`, `slow`, `incomplete`). Protected findings are marked `blocked_protected` with `unacceptable` risk and `no_action_protected`.
- **Impact & Risk Separation (`impact_estimator.py`, `risk_assessor.py`):** `ImpactEstimator` reuses Command 10 `SavingsEstimator` (`available: False` when protected or cost snapshot unavailable). `RiskAssessor` assigns `low`, `medium`, `high`, `unacceptable`, or `unknown` strictly from diagnostic impact and safety—never from financial savings.
- **Health-Aware Eligibility (`eligibility_evaluator.py`):** Evaluates input freshness (`max_analysis_age_minutes=60`, `max_cost_age_minutes=60`, `max_health_age_minutes=10`), hard protection, unknown/stale health blocking (`blocked_unknown_health`), active incident blocking (`blocked_active_incident`), and degraded/recovering deferral (`deferred_degraded`, `deferred_recovering`), while preserving financial impact metadata across state transitions.
- **Prioritisation, Explanations & Actions (`priority_ranker.py`, `explanation_engine.py`, `action_builder.py`):** Ranks eligible/lower-risk items ahead of deferred/blocked items before financial score; builds deterministic 12-question `ExplanationSections`; produces allowlisted `ProposedActionSpec` distinguishing source-code instrumentation changes from Collector policy candidates (`PolicyHandoffContract`).

## 8. Policy Conversion & Diagnostic Protection Validation (Command 13)

- **Handoff Enforcement (`policy_manager.py`):** Rejects protected, stale, unknown-risk, and source-code-only (`remove_or_bound_high_cardinality_label`, `manual_instrumentation_review`) recommendations; converts only allowlisted Collector actions (`apply_collector_log_filter`, `apply_collector_tail_sampling_policy`) into immutable `draft` policies.
- **Semantic Protection (`protection_validator.py`):** Independently verifies operational metrics are untouched, log filters positively scope only synthetic INFO heartbeats (`severity_number <= 9`, `noise_type == "repetitive_log"`, `outcome == "routine_ok"`, `^demo_noise_repetitive_log\b`), and `tail_sampling` preserves `ERROR` status, `fault.mode`, business declines, slow traces (`>= 500 ms`), and non-target services before `batch`.

## 9. Incident-Aware Telemetry Budget Governor (Command 14)

- **Decision Precedence (`governor.py`):** Enforces deterministic priority: (1) configuration integrity & deployment safety (drift/lock/backoff), (2) mandatory diagnostic protection, (3) active incidents & degraded health, (4) unknown or stale health, (5) sustained recovery stabilisation, (6) explicit operator controls (`disabled`, `advisory`, `manual_override`), and (7) budget & optimisation objectives (`healthy_optimised`).
- **Health & Hysteresis (`health_state_manager.py`, `incident_mode_controller.py`):** Aggregates `GovernorHealthContract` conservatively across services; requires `min_consecutive_healthy_evaluations=2`, `min_healthy_observation_seconds=60`, `recovery_stabilisation_seconds=30`, and `optimisation_cooldown_seconds=60` before visibility reduction, while urgent diagnostic restoration bypasses optimisation cooldown.
- **Budget & Adaptive Sampling (`budget_manager.py`, `sampling_engine.py`):** Uses `Decimal` budget comparisons (`monthly_budget_usd`, `warning_threshold_pct`), records `budget_exception_active` rather than sacrificing diagnostic visibility during incidents, and keeps `healthy_trace_tail_sampling` deferred (`trace_sampling_supported=False`) due to `otelcol-contrib:0.159.0` span-level `fault.mode == nil` retention of multi-span healthy traces; uses the verified `repetitive_log_filter` profile instead.

## 10. Before-and-After Evaluation Engine (Command 15)

- **Comparability & Measurement (`workload_comparability.py`, `baseline_capture.py`):** Validates scenario/seed/plan-hash match and captures window-scoped Prometheus, Loki, Tempo, Collector Docker stats, and ground-truth metrics while distinguishing unavailable counters (`None`) from `0.0`.
- **Retention & Comparison (`retention_analyzer.py`, `comparison_engine.py`, `report_generator.py`):** Evaluates ground-truth trace retention (`healthy`, `technical_error`, `slow`, `business_decline`, `unknown_probe`), computes unit-safe raw and per-request normalised reductions, isolates achieved log-filter financial savings from undeployed metric/trace projections, and exports JSON/CSV/Markdown reports to `data/evaluations/` and `data/exports/`.
