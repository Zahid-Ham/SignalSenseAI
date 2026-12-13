# Observability Guide

This guide documents the SignalSense AI local observability stack configured in `docker-compose.yml` and `infrastructure/`.

## 1. Selected Container Images (Pinned)

| Service | Image | Purpose |
|---|---|---|
| `otel-collector` | `otel/opentelemetry-collector-contrib:0.159.0` | Baseline OTLP receiver, batching, memory limiter, and signal routing |
| `prometheus` | `prom/prometheus:v3.2.1` | Metrics storage, PromQL querying, and Collector scraping |
| `loki` | `grafana/loki:3.4.2` | Single-binary log aggregation with TSDB v13 schema and native OTLP ingestion |
| `tempo` | `grafana/tempo:2.7.2` | Single-binary distributed trace backend with OTLP gRPC/HTTP ingestion |
| `grafana` | `grafana/grafana:11.6.0` | Unified visualisation UI with provisioned Prometheus, Loki, and Tempo datasources |

## 2. OTLP Collector Pipeline (`infrastructure/otel-collector/config.yaml`)

- **Receivers:** `otlp` gRPC (`0.0.0.0:4317`) and HTTP (`0.0.0.0:4318`), published on `127.0.0.1` only.
- **Processors:** `memory_limiter` (`limit_mib: 384`, `spike_limit_mib: 96`) followed by `batch` (`send_batch_size: 512`, `timeout: 2s`). No aggressive filtering, attribute stripping, or tail sampling is enabled in the baseline pipeline (note: resource exhaustion or exporter failures can still cause telemetry loss).
- **Exporters:**
  - `prometheus` (`0.0.0.0:8889`, `resource_to_telemetry_conversion.enabled: true`)
  - `otlphttp/loki` (`http://loki:3100/otlp`, `tls.insecure: true`; Collector appends `/v1/logs` automatically)
  - `otlp/tempo` (`tempo:4317`, `tls.insecure: true`)
- **Extensions & Internal Telemetry:** `health_check` on `0.0.0.0:13133`; internal Prometheus metrics reader on `0.0.0.0:8888`.
- **Profiles:** `profiles/baseline.yaml` mirrors the active baseline; `profiles/healthy.yaml` and `profiles/incident.yaml` remain inactive placeholders.

## 3. Storage & Cardinality Guardrails

- **Prometheus (`infrastructure/prometheus/prometheus.yml`):** `scrape_interval: 5s`, `7d` retention, scraping `localhost:9090`, `otel-collector:8889`, and `otel-collector:8888`.
- **Loki (`infrastructure/loki/loki-config.yaml`):** `auth_enabled: false` (local-only), `store: tsdb`, `schema: v13`, `allow_structured_metadata: true`, `retention_period: 168h`. Only low-cardinality resource attributes (`service.name`, `service.namespace`, `deployment.environment`) are promoted to indexed labels; log attributes are kept as structured metadata.
- **Tempo (`infrastructure/tempo/tempo-config.yaml`):** Explicit `0.0.0.0:4317` / `0.0.0.0:4318` OTLP bindings (required in Tempo 2.7+), local WAL/blocks storage, `168h` block retention.
- **Grafana (`infrastructure/grafana/`):** Anonymous access disabled; provisions `signalsense-prometheus` (default), `signalsense-loki`, and `signalsense-tempo` with trace/log correlation fields, plus `system-overview.json` infrastructure health dashboard.

## 4. Health Endpoints & Smoke Test

- Prometheus: `http://127.0.0.1:9090/-/healthy` and `/-/ready`
- Loki: `http://127.0.0.1:3100/ready`
- Tempo: `http://127.0.0.1:3200/ready`
- Grafana: `http://127.0.0.1:3000/api/health`
- Collector: `http://127.0.0.1:13133/`
- End-to-end smoke test script: `tests/infrastructure/test_observability_smoke.py` (emits OTLP metric, log, and trace via `signalsense-infra-smoke-test` and polls Prometheus, Loki, and Tempo HTTP APIs).

## 5. Observed Collector Operational Metric Names (`0.159.0`)

Verified via Prometheus (`job="otel-collector-internal"`):
- **Accepted:** `otelcol_receiver_accepted_spans`, `otelcol_receiver_accepted_metric_points`, `otelcol_receiver_accepted_log_records`
- **Exported:** `otelcol_exporter_sent_spans`, `otelcol_exporter_sent_metric_points`, `otelcol_exporter_sent_log_records`
- **Refused / Failed:** `otelcol_receiver_refused_spans`, `otelcol_receiver_refused_metric_points`, `otelcol_receiver_refused_log_records`, `otelcol_receiver_failed_spans`, `otelcol_receiver_failed_metric_points`, `otelcol_receiver_failed_log_records`
- **Queue & Memory Limiter:** `otelcol_exporter_queue_size`, `otelcol_exporter_queue_capacity`, `otelcol_exporter_in_flight_requests`, `otelcol_processor_memory_limiter_accepted_spans`, `otelcol_processor_memory_limiter_accepted_metric_points`, `otelcol_processor_memory_limiter_accepted_log_records`

## 6. Demo Microservice Telemetry & Queries (Command 6)

- **Resource attributes:** `service.namespace="signalsense-demo"`, `service.version="0.1.0"`, `deployment.environment="local-demo"`, `service.name` in `{api-gateway, order-service, payment-service, user-service}`.
- **Observed Prometheus metric names:** `demo_http_requests_total`, `demo_http_request_duration_ms_milliseconds_{bucket,count,sum}`, `demo_http_technical_errors_total`, `demo_orders_attempted_total`, `demo_orders_completed_total`, `demo_orders_failed_total`, `demo_payments_attempted_total`, `demo_payments_completed_total`, `demo_payments_declined_total`, `demo_payments_technical_failures_total`, `demo_payment_duration_ms_milliseconds_{bucket,count,sum}`, `demo_user_validations_total`, plus bounded high-cardinality demonstration metric `demo_noise_high_cardinality_events_total` (label `synthetic_session_id`).
- **Representative PromQL:**
  - `sum by (service_name) (demo_http_requests_total)`
  - `count(demo_noise_high_cardinality_events_total)`
- **Representative LogQL:**
  - `{service_namespace="signalsense-demo"} |= "demo_noise_repetitive_log"`
  - `{service_name="payment-service"} |= "payment_declined"`
- **Trace & log correlation:** All checkout spans across `api-gateway`, `user-service`, `order-service`, and `payment-service` share one `trace_id` in Tempo (e.g. `8bee7d5988f82f105c25641d2e4bacd1`, 31 spans), and Loki records include `trace_id` and `span_id` structured metadata.

## 7. Simulator Workload Verification Queries (Command 7)

- **Prometheus:** `sum by (service_name) (demo_http_requests_total)` and `count(demo_noise_high_cardinality_events_total)`
- **Loki:** `{service_namespace="signalsense-demo"} |= "demo_noise_repetitive_log"`
- **Tempo:** Query `/api/traces/<trace_id>` using any `trace_id` recorded in `data/ground-truth/<run-id>/requests.jsonl` (verified 31-span 4-service traces for `normal_traffic`, `payment_failure`, and `latency_spike`).

## 8. Backend Read-Only Integration (Command 8)

- The FastAPI backend (`backend/app/integrations/`) queries Prometheus (`127.0.0.1:9090`), Loki (`127.0.0.1:3100`), Tempo (`127.0.0.1:3200`), Grafana (`127.0.0.1:3000`), and Collector health (`127.0.0.1:13133`) over pooled `httpx.AsyncClient` connections.
- Collector operational metrics are read from Prometheus (`job="otel-collector-internal"`) rather than exposing Collector port `8888` to the host.

## 9. Collector Policy Validation & Pipeline Ordering (Command 13)

- **Official Config Validation:** `docker run --rm --read-only --network none -v <file>:/etc/otelcol-contrib/config.yaml:ro otel/opentelemetry-collector-contrib:0.159.0 validate --config=/etc/otelcol-contrib/config.yaml` (wrapped by `scripts/validate_config.py`).
- **Pipeline Ordering:** `filter/signalsense_noise_logs` (logs) and `tail_sampling` (traces) execute after `memory_limiter` and strictly **before** `batch`; `metrics` pipeline remains `[memory_limiter, batch] -> [prometheus]` untouched.
- **Activation & Restart:** `otelcol-contrib:0.159.0` requires container recreation (`docker compose up -d --force-recreate --no-deps otel-collector`) when `infrastructure/otel-collector/config.yaml` is replaced on Windows bind mounts; brief in-flight buffering interruption is expected during restart.

## 10. Budget Governor Operational Metrics (Command 14)

- `GovernorMetricsCollector` (`backend/app/intelligence/budget_governor/metrics.py`) tracks bounded-cardinality counters and timings (`evaluations_total`, `last_evaluation_duration_ms`, `current_mode`, `transition_requests_total`, `transitions_succeeded_total`, `transitions_failed_total`, `last_deployment_duration_seconds`, `last_incident_to_restoration_seconds`, `blocked_unsafe_transitions_total`, `budget_exceptions_total`, `worker_healthy`, and `by_mode_evaluations`) without unbounded policy/request ID labels.

## Command 16 — Backend Prometheus Metrics & Grafana Dashboards

- **Backend Prometheus exporter (`backend/app/observability/engine_metrics.py`)**: Exposes `GET /metrics` with isolated `CollectorRegistry` and strictly bounded labels (`signal`, `classification`, `category`, `tier`, `severity`, `service`, `role`, `status`, `method`, `status_class`). Reads persisted SQLite intelligence read-only (no analysis triggers or counter mutation on repeated scrapes), distinguishes unavailable snapshots from zero, and explicitly exports `signalsense_evaluation_trace_sampling_supported 0.0`.
- **Prometheus host scrape**: `infrastructure/prometheus/prometheus.yml` scrapes `signalsense-backend` at `host.docker.internal:8000/metrics` (`extra_hosts: ["host.docker.internal:host-gateway"]` in `docker-compose.yml`).
- **Six provisioned Grafana 11.6.0 dashboards** (`infrastructure/grafana/dashboards/`, `schemaVersion: 39`, `editable: false`, datasource UIDs `signalsense-prometheus`, `signalsense-loki`, `signalsense-tempo`):
  1. `system-overview.json` (`uid: signalsense-infra-overview`) — Collector throughput (no `_total` suffix on Collector `0.159.0` counters), refused/failed rates, exporter queue size vs capacity, RSS memory, CPU, Prometheus TSDB head series, scrape targets, and backend API request rate/latency.
  2. `telemetry-overview.json` (`uid: signalsense-telemetry-overview`) — Service request rate, technical error ratio, latency percentiles, business outcomes, Loki log rate & warning/error logs, and Tempo trace search drill-down (`$namespace`, `$service` variables).
  3. `cost-intelligence.json` (`uid: signalsense-cost-intelligence`) — Illustrative estimated monthly cost, signal breakdown, conservative/base/optimistic projected savings opportunities, budget limit, utilisation %, overrun, and incident budget exception state.
  4. `cardinality-analysis.json` (`uid: signalsense-cardinality-analysis`) — Waste analysis runs/duration/freshness, findings by signal and classification (`optimisation_candidate` vs `protected`), active series by service, high-cardinality noise event rate, `noise_marker` log rate, and recommendation counts.
  5. `incident-monitoring.json` (`uid: signalsense-incident-monitoring`) — Governor control/operating modes, desired vs verified active profiles, active incidents by severity, service health state timeline, governor mode/exception timeline, transition counts, and live error/latency signals.
  6. `optimisation-results.json` (`uid: signalsense-optimisation-results`) — Latest completed evaluation metrics (distinct from live telemetry): eligible noise-log reduction %, protected log retention %, log byte reduction %, achieved monthly log savings, before-vs-after bar charts, persisted evaluation counts, and explicit trace tail-sampling deferral status.
