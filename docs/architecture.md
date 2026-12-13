# Architecture

This document describes the foundational backend architecture implemented for SignalSense AI in Command 4.

> **Current Scope:** Only the FastAPI backend foundation (configuration, lifecycle, SQLite/SQLAlchemy, Alembic, structured logging, request-context middleware, exception handling, and health/system endpoints) is implemented. Telemetry integrations, intelligence engines, policy deployment, and background workers remain inactive placeholders for upcoming phases.

## 1. FastAPI Application Factory

`backend/app/main.py` exposes `create_app(settings: Settings | None = None) -> FastAPI` and a module-level `app = create_app()` for Uvicorn:

- Allows tests and tooling to construct independent `FastAPI` instances with isolated `Settings` and temporary SQLite databases without global mutable state.
- Registers `CORSMiddleware`, `RequestContextMiddleware`, centralised exception handlers, the root system router (`/`), and the versioned API router (`/api/v1`).
- Importing `app.main` does not start background workers, contact observability backends, or mutate the database.

## 2. Backend Module Responsibilities

| Module | Responsibility |
|---|---|
| `app/core/config.py` | Typed Pydantic Settings (`Settings`, `get_settings()`); validates ports, URLs, intervals, timeouts, CORS origins, and anchors relative paths to the repository root. |
| `app/core/lifecycle.py` | Async `lifespan` context manager: configures logging, initialises SQLAlchemy engine/session factory on `app.state`, checks DB connectivity, and disposes resources on shutdown. |
| `app/core/logging.py` | Standard-library logging with UTC timestamps, `ContextVar`-based `request_id` injection, text and JSON formatters, and idempotent handler registration. |
| `app/core/middleware.py` | `RequestContextMiddleware`: validates or generates `X-Request-ID`, isolates request context per coroutine, measures monotonic request duration, and logs request metadata. |
| `app/core/exceptions.py` | `AppError` hierarchy (`NotFoundError`, `ConflictError`, `ValidationAppError`, `ServiceUnavailableError`, `DatabaseUnavailableError`) and FastAPI exception handlers returning structured JSON errors. |
| `app/db/base.py` & `app/db/session.py` | SQLAlchemy 2.x `Base`, SQLite engine creation (`PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout`), session factory, `SELECT 1` connectivity check, and disposal. |
| `app/api/dependencies.py` | Request-scoped synchronous `get_db_session` (with rollback on error and guaranteed close), `get_db_engine`, and `get_app_settings`. |
| `app/schemas/common.py` | Pydantic schemas for error envelopes, root info, health, readiness, dependency status, and version responses. |
| `app/api/v1/router.py` & `endpoints/health.py` | Versioned `/api/v1` router and foundational health/system endpoints. |

## 3. Request Processing Flow

```mermaid
flowchart LR
  Client --> CORS[CORSMiddleware]
  CORS --> ReqCtx[RequestContextMiddleware]
  ReqCtx --> Router[FastAPI Router & Exception Handlers]
  Router --> Handler[Endpoint / Sync Threadpool]
  Handler --> DB[(SQLite via SQLAlchemy)]
```

1. `CORSMiddleware` enforces configured allowed origins and exposes `X-Request-ID`.
2. `RequestContextMiddleware` validates/generates `X-Request-ID`, stores it in `request.state.request_id` and `request_id_ctx`, and measures elapsed time with `time.perf_counter()`.
3. Synchronous endpoint handlers and `get_db_session` dependencies execute in FastAPI's worker threadpool so SQLite I/O does not block the async event loop.
4. Any `AppError`, `StarletteHTTPException`, `RequestValidationError`, or unhandled `Exception` is formatted into `ErrorResponse` with the active `request_id`.

## 4. Future Observability Integration Boundaries

- Observability URLs (`prometheus_url`, `loki_url`, `tempo_url`, `grafana_url`, `otel_exporter_otlp_endpoint`) are validated in `Settings` but remain inactive until Phase 4.
- `GET /api/v1/health/dependencies` reports live SQLite status while explicitly reporting observability backends as `not_checked` or `not_configured`.
- Future adapters in `app/integrations/` will isolate all PromQL, LogQL, TraceQL, Grafana, and Collector HTTP communication.

## 5. Docker Compose Observability Infrastructure (Configured)

```mermaid
flowchart LR
  Host[Host / Future Demo Services] -->|OTLP gRPC 4317 / HTTP 4318| OTel[otel-collector:0.159.0]
  OTel -->|Prometheus Exporter :8889| Prom[prometheus:v3.2.1]
  OTel -->|Internal Metrics :8888| Prom
  OTel -->|OTLP HTTP /otlp| Loki[loki:3.4.2]
  OTel -->|OTLP gRPC :4317| Tempo[tempo:2.7.2]
  Prom -->|PromQL| Graf[grafana:11.6.0]
  Loki -->|LogQL| Graf
  Tempo -->|TraceQL| Graf
```

- **Network:** Isolated bridge network `signalsense-net` (`signalsense-ai` project).
- **Persistent Named Volumes:** `prometheus_data`, `loki_data`, `tempo_data`, `grafana_data`.
- **Separation of Baseline vs. Future Policies:** `infrastructure/otel-collector/config.yaml` and `profiles/baseline.yaml` implement the unfiltered baseline pipeline; `profiles/healthy.yaml` and `profiles/incident.yaml` remain inactive until Phase 7.

## 6. Demo Microservice Architecture (Command 6)

```mermaid
flowchart LR
  Client -->|POST /api/v1/checkout| GW[api-gateway :8001]
  GW -->|POST /api/v1/users/validate| US[user-service :8004]
  GW -->|POST /api/v1/orders| OS[order-service :8002]
  OS -->|POST /api/v1/payments/process| PS[payment-service :8003]
  GW -->|OTLP gRPC| OTel[otel-collector:4317]
  US -->|OTLP gRPC| OTel
  OS -->|OTLP gRPC| OTel
  PS -->|OTLP gRPC| OTel
```

- All four services run as independent containers on `signalsense-net` under the Docker Compose `demo` profile, propagating W3C `traceparent` headers via `HTTPXClientInstrumentor`.
- Baseline SDK sampling uses `ParentBased(ALWAYS_ON)` so all generated spans are exported to the Collector for future before/after optimisation comparison.

## 7. Simulator & Independent Ground-Truth Data Flow (Command 7)

```mermaid
flowchart LR
  Sim[Simulator CLI / Runner] -->|HTTP + W3C traceparent| GW[api-gateway :8001]
  Sim -->|Independent JSONL / Summary / Manifest| GT[(data/ground-truth/<run-id>/)]
  GW --> US[user-service]
  GW --> OS[order-service]
  OS --> PS[payment-service]
```

- Every planned request receives a unique run-scoped W3C `traceparent` header before transmission, linking `requests.jsonl` directly to Tempo traces without relying on Tempo as the sole record of what occurred.

## 8. Observability Integration Layer & Unified Telemetry Inventory (Command 8)

```mermaid
flowchart LR
  API[FastAPI /api/v1/*] --> DS[DashboardService]
  API --> IS[InventoryService]
  API --> TS[TelemetryService]
  DS --> Cache[(BoundedTTLCache)]
  IS --> Cache
  TS --> Cache
  IS --> Prom[PrometheusClient]
  IS --> Loki[LokiClient]
  IS --> Tempo[TempoClient]
  TS --> Prom
  TS --> Loki
  TS --> Tempo
  TS --> Col[CollectorClient]
  DS --> Graf[GrafanaClient]
```

- All integration clients inherit from `BaseIntegrationClient` (`httpx.AsyncClient` connection pooling, separate connect/read timeouts, bounded retries on transient `429/502/503/504` and network/timeout errors, and `max_response_bytes` enforcement).
- Service inventory is discovered dynamically from Prometheus, Loki, and Tempo and cached in memory via `BoundedTTLCache`; raw telemetry is never duplicated into SQLite.
- Partial backend availability is surfaced explicitly (`partial_data: true` and structured warnings); HTTP `503` is returned on `/overview` and `/services` only when all core backends (Prometheus, Loki, Tempo) fail.

## 9. Multi-Signal Waste Detection & Persistence (Command 9)

- `WasteAnalyzer` (`backend/app/intelligence/waste_detection/waste_analyzer.py`) coordinates `CardinalityAnalyzer`, `LogPatternAnalyzer`, and `TraceWasteAnalyzer` concurrently under `analysis_timeout_seconds`.
- `AnalysisService` (`backend/app/services/analysis_service.py`) enforces bounded concurrency (`max_analysis_concurrency=2`), validates scope, and persists lightweight run metadata and explainable findings in SQLite (`analysis_runs` and `waste_findings` tables managed via Alembic migration `42708ed38576`). Raw Prometheus series, full Loki logs, and full Tempo traces are never stored in SQLite.

## 10. Financial Intelligence & Cost Attribution (Command 10)

- `CostService` (`backend/app/services/cost_service.py`) coordinates `VolumeEstimator`, `CostEstimator`, `attribute_costs_by_service`, and `SavingsEstimator`.
- Immutable pricing snapshots (`pricing_snapshots`) ensure historical `cost_snapshots` and `savings_estimates` (Alembic migration `9f7065f838e6`) remain reproducible even when the active pricing profile (`pricing_profiles`) is updated.
- `DashboardService` (`/api/v1/overview`) optionally surfaces the latest persisted `cost_summary` without triggering expensive calculations on every overview request.

## 11. Incident Detection, Scheduler & Health Persistence (Command 11)

- `IncidentService` (`backend/app/services/incident_service.py`) coordinates Prometheus health collection, rolling MAD baselines, anomaly classification, deterministic incident state transitions, multi-service correlation, and optional bounded Loki/Tempo diagnostic evidence.
- `IncidentWorker` (`backend/app/workers/incident_worker.py`) and `IncidentScheduler` (`backend/app/workers/scheduler.py`, APScheduler `AsyncIOScheduler`, disabled by default via `incident_scheduler_enabled=False`) provide single-flight periodic evaluation.
- Persistence uses `detection_evaluations`, `service_health_snapshots`, `incidents`, and `incident_timeline_events` (Alembic migration `5b46f50823c5`). `DashboardService` surfaces persisted `incident_summary` on `/api/v1/overview`.

## 12. Explainable Optimisation Recommendation Engine & Policy Handoff (Command 12)

- `RecommendationEngine` (`backend/app/intelligence/recommendations/recommendation_engine.py`) synthesises Command 9 waste findings, Command 10 cost/savings snapshots, centralised hard protection rules, and Command 11 `GovernorHealthContract` into fingerprinted (`sha256`), prioritised, and explainable recommendations.
- `RecommendationService` (`backend/app/services/recommendation_service.py`) manages generation, deduplication of open recommendations, single-item re-evaluation, human review/dismissal transitions, and `PolicyHandoffContract` generation for future Command 13 policy workflows without modifying any Collector configuration.
- Persistence uses `recommendation_runs`, `recommendations`, and `recommendation_history` (Alembic migration `f9a9b84c911f`). `DashboardService` surfaces optional `recommendation_summary` on `/api/v1/overview`.

## 13. Telemetry Policy Management & Safe Configuration Control (Command 13)

- `backend/app/policies/` implements typed policy models (`models.py`), validated lifecycle state transitions (`policy_state_machine.py`), recommendation conversion (`policy_manager.py`), atomic config registry/locking/drift detection (`config_registry.py`), deterministic YAML generation (`config_generator.py`), diagnostic protection & 12-layer validation (`protection_validator.py`, `policy_validator.py`), unified diffs (`config_diff.py`), hash-bound approvals (`approval_manager.py`), preflight/rollback (`deployment_manager.py`, `rollback_manager.py`), and post-deployment verification (`deployment_verifier.py`).
- `PolicyService` and `AuditService` persist immutable policy versions, validations, approvals, config snapshots, deployments, rollbacks, history events, and append-only audit records (`Alembic migration 5833543b2fc6`).
- FastAPI never executes arbitrary Docker commands; host-side operator scripts (`scripts/validate_config.py`, `scripts/apply_policy.py`, `scripts/rollback_policy.py`) perform restricted Collector validation, atomic config replacement, container recreation, and verified rollback. `DashboardService` surfaces `policy_summary` on `/api/v1/overview`.

## 14. Incident-Aware Telemetry Budget Governor (Command 14)

- `backend/app/intelligence/budget_governor/` (`config.py`, `budget_manager.py`, `health_state_manager.py`, `incident_mode_controller.py`, `governor.py`, `metrics.py`) and `backend/app/intelligence/adaptive_sampling/` (`sampling_profiles.py`, `sampling_engine.py`) implement the deterministic control loop.
- `GovernorService` (`backend/app/services/governor_service.py`) and `GovernorScheduler` (`backend/app/workers/governor_worker.py`, disabled by default via `governor_scheduler_enabled=False`) coordinate single-flight evaluation, standing profile authorisations, manual overrides, budget exceptions, and restricted profile transitions.
- Persistence uses `governor_state`, `governor_budgets`, `governor_profile_authorisations`, `governor_decisions`, `governor_transitions`, `governor_manual_overrides`, and `governor_budget_exceptions` (`Alembic migration f79c350ab5ad`). `DashboardService` surfaces `governor_summary` on `/api/v1/overview`.

## 15. Before-and-After Evaluation Engine (Command 15)

- `backend/app/intelligence/evaluation/` (`models.py`, `workload_comparability.py`, `baseline_capture.py`, `retention_analyzer.py`, `comparison_engine.py`, `report_generator.py`) implements reproducible baseline/optimised capture, ground-truth retention analysis, unit-safe comparisons, and JSON/CSV/Markdown report exports.
- `EvaluationService` (`backend/app/services/evaluation_service.py`) and `EvaluationRepository` persist evaluations in `evaluations` (`Alembic migration 6de2cefb282a`), export artifacts to `data/evaluations/` and `data/exports/`, and surface `evaluation_summary` on `/api/v1/overview`. Host-side execution is invoked via `scripts/run_evaluation.py`.
