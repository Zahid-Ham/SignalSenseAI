# Evaluation Methodology (Experimental Foundations)

This document establishes the ground-truth and reproducibility foundations implemented in Command 7. (The automated before-and-after optimisation evaluation engine will be implemented in a future command.)

## 1. Planned Workloads vs. Application Outcomes vs. Retained Telemetry

SignalSense AI separates three distinct layers for every experiment:
1. **Planned Workload (`workload-plan.json`, `workload_plan_fingerprint`):** Deterministic request sequence, endpoints, synthetic users, and intended `fault_mode` / `latency_ms` / `noise_mode` derived solely from `ScenarioConfig` and `seed`.
2. **Independent Application Ground Truth (`requests.jsonl`, `summary.json`):** Recorded by the simulator independently of Prometheus, Loki, and Tempo—capturing exact `trace_id`, `correlation_id`, `executed` vs. `skipped`, `status_code`, `outcome_category`, `duration_ms`, and `scheduling_delay_ms`.
3. **Retained Observability Telemetry:** Metrics in Prometheus, logs in Loki, and traces in Tempo exported through the OpenTelemetry Collector.

## 2. Outcome Classification & Percentiles

- Business payment declines (`HTTP 402`), inactive-user rejections (`HTTP 403`), and unknown-user lookups (`HTTP 404`) are classified separately from technical failures (`HTTP 500`, `502`, `503`, `504`, network/timeout errors).
- Latency percentiles (`median`, `p95`, `p99`) use linear interpolation over executed request durations (`sample_count = executed_request_count`).

## 3. Command 9 Live Waste-Detection Verification

- Executed bounded live simulator scenarios (`normal_traffic`, `high_cardinality`, `log_overload`, `combined_incident`) and evaluated the 3-signal waste detection engine over the live 15-minute window:
  - **Metrics:** Detected `demo_noise_high_cardinality_events_total{synthetic_session_id}` (`118`–`125` series, `uniqueness_ratio=1.0`, projected reduction `117`–`124` series) while protecting `demo_http_request_duration_ms_milliseconds_bucket{le}` (`32` series).
  - **Logs:** Detected `explicit_demo_noise_log` (`demo_noise_repetitive_log`, `125`–`130` occurrences in 500 sampled records) on `api-gateway`, `order-service`, and `payment-service`.
  - **Traces:** Identified `24/25` (`96%`) repetitive healthy `POST /api/v1/checkout` traces (`31` spans each) as `eligible_for_review` while confirming ground-truth `technical_error` trace `ce2b28659deb5bd663214a834ed4f6ca` is classified and protected as `technical_error`, and `latency_spike` slow trace `0f94656c875026ee1212a8c31a64b757` (`977.4 ms`) is protected as `slow`.

## 4. Command 10 Financial & Savings Modelling Methodology

- **Observed vs. Estimated Quantities:** Prometheus active series and Loki `count_over_time` record counts are treated as directly measured/derived; log bytes (`mean_utf8_bytes + 160 B overhead`) and trace bytes (`spans * 512 B/span`) are explicitly labelled `sample_based_estimate` / `configured_assumption` (not vendor billing bytes).
- **Steady-Rate Projections & Retention:** `projected_quantity = observed_quantity * (projection_seconds / observation_seconds)`; steady-state storage = `daily_gb * retention_days * storage_to_ingestion_ratio * rate_per_gb_month`. Short-window projections carry explicit uncertainty warnings.
- **Potential vs. Achieved Savings:** All Command 10 savings and what-if simulations are hypothetical projections assuming safe implementation and zero reduction of protected telemetry; no actual optimisation policy has been applied.

## 5. Command 11 Incident Detection & Recovery Evaluation

- **Scenario-Level Verification:** Evaluated across bounded deterministic runs (`normal_traffic`, `flash_sale`, `payment_failure`, `latency_spike`, and sustained `normal_traffic` recovery):
  - Healthy traffic (`normal_traffic`, `flash_sale` at `1.25 rps`): `0` false-positive technical incidents; services progressed `initialising -> healthy`.
  - Incident scenarios (`payment_failure`, `latency_spike`): detected `technical_error_incident` on `order-service`/`payment-service` and `latency_degradation` on `api-gateway`/`order-service`/`payment-service` with deduplication verified on repeated evaluation.
  - Sustained recovery: after healthy workloads rolled past the 45s window, all 5 open incidents resolved and all 4 services returned to `healthy` with rolling baselines `ready`.

## 6. Command 12 Recommendation & Incident-Aware Transition Verification

- **Live Multi-Workload Verification:** Executed bounded simulator runs (`high_cardinality`, `log_overload`, `normal_traffic`, `payment_failure`, and 2 `normal_traffic` recovery runs) against the 9-container stack:
  - `POST /api/v1/recommendations/generate` generated `27` recommendations (`71.36 ms` engine duration): `5` `eligible_for_review`, `15` `blocked_protected` (`unacceptable` risk on protected operational signals/labels), and `7` `manual_review_only` (`18` metrics, `7` logs, `2` traces). Re-running generation deduplicated all `27` open recommendations cleanly.
  - **Incident-Aware Lifecycle:** For `signalsense-demo/payment-service` (`repetitive_noise_log_reduction`), eligibility transitioned `eligible_for_review` → `blocked_active_incident` (`"Blocked by active incident (service_state=incident, active_incidents=3)."`, preserving financial impact metadata) during `payment_failure`, then recovered back to `eligible_for_review` after sustained `normal_traffic` recovery (`3` history events, `policy_handoff_action="apply_collector_log_filter"`).

## 7. Command 13 Policy Validation, Dry-Run & Rollback Verification

- **Official Collector Validation (`otelcol-contrib:0.159.0`):** Verified `baseline` (`3863728d3f1d`), `repetitive_log_filter` (`950f784a9f49`), `healthy_trace_tail_sampling` (`26171da4228b`), and `combined_log_and_trace` (`a348570562a1`) all exit `0` under `otelcol-contrib validate`.
- **Live Non-Mutating Dry-Run:** Converted eligible recommendation `9ab86085-f9b0-4940-b409-3647727af835` (`payment-service` repetitive noise log) into draft policy `edad1f9d-4177-4ecc-a5eb-659ca342d725`, executed `POST /dry-run` (`1011.0 ms`) and `POST /validate` (`786.7 ms`, `official_collector_validated=true`), and confirmed `active_config_hash_before == active_config_hash_after` (`0ef2a2cb...`) with zero Collector restart.
- **Simulated Failure & Rollback (`test_policy_api.py`, `test_policies.py`):** Verified isolated apply, manual rollback, automatic failure-triggered rollback, and `rollback_failed` handling. Live runtime Collector mutation experiments (Sections 38–39) remain pending explicit operator authorisation.

## 8. Command 14 Live End-to-End Budget Governor Loop

- **Phases A–G (`cmd14_live_governor_loop.py`):** Executed autonomous transitions across `baseline` (`c178faa253a9`) → `healthy_optimised` (`950f784a9f49`, `noise_logs=0`, `protected_logs=111`) → `incident` (`payment_failure` `seed=1403`, restored `c178faa253a9` in `15.54s`, `transition_id=e7ff6ed6-b6b0-44bc-bcb3-707dab9f2e76`) → `recovery` (maintained `c178faa253a9`) → `healthy_optimised` (`950f784a9f49`, `transition_id=2b497608-80e1-4b3d-9657-ff479ef3f612`, `14.38s`) → `disabled` + restored `c178faa253a9`.
- **Trace Sampling Deferral:** `healthy_trace_tail_sampling` remains deferred (`trace_sampling_supported=False`) because `otelcol-contrib:0.159.0` `span:` OTTL conditions cannot distinguish missing `fault.mode` on child HTTP spans from an unknown trace without either dropping unknown traces or retaining `100%` of multi-span healthy traces.

## 9. Command 15 Before-and-After Evaluation Matrix & Repeated Runs

- **Methodology (`workload_comparability.py`, `comparison_engine.py`, `retention_analyzer.py`):** Verifies identical `scenario_name`, `seed`, and `workload_plan_fingerprint`, separates units across metrics/logs/traces, computes raw and per-request normalised reductions, preserves `None` as `"unavailable"`, and evaluates trace retention strictly against independent simulator ground-truth `requests.jsonl`.
- **3x Repeated Comparable `log_overload` Runs (`seeds=1511, 1512, 1513`):**
  - Run 1 (`1511`, `b82d36ae`): eligible noise logs `90.0 -> 0.0` (`100.0%`), protected logs `105.0 -> 105.0`, log payload bytes `-24.94%`, achieved log monthly savings `$2.4178` USD.
  - Run 2 (`1512`, `3ebfb43b`): eligible noise logs `110.0 -> 0.0` (`100.0%`), protected logs `120.0 -> 120.0`, log payload bytes `-25.36%`, achieved log monthly savings `$2.9448` USD.
  - Run 3 (`1513`, `3bd1a55e`): eligible noise logs `105.0 -> 0.0` (`100.0%`), protected logs `117.0 -> 117.0`, log payload bytes `-25.22%`, achieved log monthly savings `$2.8151` USD.
  - **Aggregate (`n=3`):** Mean `100.00%`, Median `100.00%`, Min `100.00%`, Max `100.00%` noise-log reduction; `0%` loss of protected logs.
- **Multi-Scenario Matrix:** `high_cardinality` (`529` series / `1585` active series, projected opportunity only), `latency_spike` (`slow` `9/9` = `100.0%`), `flash_sale` (`healthy` `50/50` = `100.0%`). Healthy trace tail sampling remains deferred (`deferred_unsupported`).
