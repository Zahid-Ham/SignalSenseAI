# API Reference

This document covers the foundational backend endpoints implemented in Command 4. Future domain endpoints (`/services`, `/telemetry/*`, `/costs`, `/recommendations`, `/policies`, `/incidents`, `/evaluations`, `/audit`) are not yet registered.

## Request Correlation Identifier (`X-Request-ID`)

- Clients may send `X-Request-ID` matching `^[A-Za-z0-9._-]{1,64}$`.
- Absent or invalid values are replaced with a 32-character UUID hex string.
- Every response (including error responses) returns `X-Request-ID` in response headers.

## Standard Error Envelope

All `4xx` and `5xx` responses use `ErrorResponse`:

```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "Not Found",
    "request_id": "generated-request-identifier",
    "details": null
  }
}
```

- `404`: `RESOURCE_NOT_FOUND`
- `409`: `CONFLICT`
- `422`: `VALIDATION_ERROR` (safe serialisable validation details list)
- `500`: `INTERNAL_SERVER_ERROR` (generic message; stack traces stay in server logs)
- `503`: `SERVICE_UNAVAILABLE` / `DATABASE_UNAVAILABLE`

## Implemented Endpoints

### 1. `GET /` — Root API Information
- **Response (`200 OK`, `RootInfoResponse`):**
  Observed local response:
  ```json
  {
    "name": "SignalSense AI",
    "version": "0.1.0",
    "api_prefix": "/api/v1",
    "docs_url": "/docs",
    "redoc_url": "/redoc",
    "openapi_url": "/openapi.json"
  }
  ```

### 2. `GET /api/v1/health` — Liveness Probe
- **Response (`200 OK`, `HealthResponse`):** Always returns `200` while the FastAPI process is serving requests, independent of database or external service availability.
  Observed local response:
  ```json
  {
    "status": "healthy",
    "service": "SignalSense AI API",
    "version": "0.1.0",
    "timestamp": "2026-12-10T07:46:21.182596Z"
  }
  ```

### 3. `GET /api/v1/health/ready` — Readiness Probe
- Executes a live SQLite `SELECT 1` connectivity check.
- **Responses:** `200 OK` (`status: "ready"`) when SQLite is reachable; `503 Service Unavailable` (`status: "not_ready"`) when SQLite is unavailable.
  Observed local response (`200 OK`):
  ```json
  {
    "status": "ready",
    "checks": {
      "application": { "status": "healthy", "detail": null },
      "database": { "status": "healthy", "detail": null }
    },
    "timestamp": "2026-12-10T07:46:21.314671Z"
  }
  ```

### 4. `GET /api/v1/health/dependencies` — Dependency Status
- Reports live SQLite connectivity alongside live health checks for `prometheus`, `loki`, `tempo`, `grafana`, and `otel_collector` (observed `200 OK`, all 6 `healthy` against the local Docker Compose stack).
- **Response (`200 OK`, `DependenciesResponse`)**

### 5. `GET /api/v1/version` — Application Version
- **Response (`200 OK`, `VersionResponse`):**
  Observed local response:
  ```json
  {
    "name": "SignalSense AI",
    "version": "0.1.0",
    "api_version": "v1"
  }
  ```

### 6. Command 8 — Observability Integration & Telemetry Inventory Endpoints (`200 OK` verified)

- `GET /api/v1/overview?window=15m&use_cache=true` — Unified operational overview (discovered services, gateway RPS/error rate/P95 latency, log volume, Collector stats). Observed `176.97 ms` cold (`use_cache=false`), `2.27 ms` cached (`use_cache=true`).
- `GET /api/v1/services?window=15m` — Multi-signal service inventory discovered from Prometheus, Loki, and Tempo.
- `GET /api/v1/services/{service_id:path}?window=15m` — Per-service telemetry availability, metrics, and log counts (e.g. `signalsense-demo/api-gateway`).
- `GET /api/v1/telemetry/metrics` — PromQL-safe metric query (instant or range).
- `GET /api/v1/telemetry/metrics/metadata` — Metric metadata discovery.
- `GET /api/v1/telemetry/metrics/series` — Metric series discovery.
- `GET /api/v1/telemetry/metrics/labels` — Metric label names and values discovery.
- `GET /api/v1/telemetry/logs` — LogQL-safe log query with service, severity, text, and `trace_id` filters.
- `GET /api/v1/telemetry/logs/summary` — Log volume summary by service and repetitive-noise count.
- `GET /api/v1/telemetry/traces` — TraceQL-safe trace search with service, duration, and error filters.
- `GET /api/v1/telemetry/traces/{trace_id}` — Full OTLP trace detail normalised into spans, services, and error flags.
- `GET /api/v1/telemetry/collector` — Collector `/health` check and operational metrics queried via Prometheus (`accepted_*`, `exported_*`, `refused_*`, `failed_*`, queue metrics).
- `GET /api/v1/telemetry/sources` — Live health and readiness summary across all 5 observability sources.

### 7. Command 9 — Multi-Signal Waste Analysis Endpoints (`201` / `200 OK` verified)

- `POST /api/v1/analysis/runs` — Execute bounded on-demand waste analysis across `metrics`, `logs`, and/or `traces` (`window`, `start`/`end`, `service_names`, `service_namespace`) and persist run + findings (`201 Created`; `409 Conflict` if concurrency cap reached; `422` on invalid scope).
- `GET /api/v1/analysis/runs` — Paginated analysis run history (`status`, `limit`, `offset`).
- `GET /api/v1/analysis/runs/{analysis_id}` — Persisted run metadata, `summary_metrics`, and attached `findings` (`404` if missing).
- `GET /api/v1/analysis/runs/{analysis_id}/findings` — Filtered, paginated findings for a specific run (`service_id`, `signal`, `category`, `confidence`, `diagnostic_risk`, `protection_status`).
- `GET /api/v1/analysis/findings` — Global filtered, paginated persisted findings across runs (supports `analysis_id`, `start`/`end`, and all finding filters).
- `GET /api/v1/analysis/findings/{finding_id}` — Single finding detail (`404` if missing).

### 8. Command 10 — Pricing, Cost Intelligence & What-If Simulation Endpoints (`201` / `200 OK` verified)

- `GET /api/v1/pricing` — Retrieve active illustrative pricing profile and immutable `snapshot_id`.
- `PUT /api/v1/pricing` — Update or create a pricing profile, creating a new immutable `PricingSnapshotRecord` (historical cost snapshots remain bound to their original snapshot).
- `GET /api/v1/pricing/profiles` & `GET /api/v1/pricing/profiles/{profile_id}` — List and inspect configured pricing profiles.
- `POST /api/v1/costs/estimates` — Compute and persist a cost snapshot (plus protection-aware savings estimate when `include_savings=true`).
- `GET /api/v1/costs`, `GET /api/v1/costs/breakdown`, `GET /api/v1/costs/services` — Retrieve latest cost snapshot, signal breakdown, and service-level attribution.
- `GET /api/v1/costs/estimates` & `GET /api/v1/costs/estimates/{estimate_id}` — Paginated cost snapshot history and detail.
- `GET /api/v1/costs/savings` — Retrieve latest persisted savings estimate (`conservative`, `base`, `optimistic`).
- `POST /api/v1/costs/simulate` — Run a read-only hypothetical what-if simulation (`healthy_trace_retention_fraction`, `eligible_log_reduction_fraction`, `candidate_metric_series_reduction_fraction`, optional retention/pricing overrides).

### 9. Command 11 — Incident Detection & Service Health Endpoints (`200 OK` verified)

- `POST /api/v1/incidents/evaluate` — Trigger a bounded single-flight incident evaluation across monitored services (`409` if already running).
- `GET /api/v1/incidents` — Paginated, filtered incident history (`service_id`, `severity`, `state`, `category`, `start`, `end`).
- `GET /api/v1/incidents/active` — Currently open (`pending`, `active`, `recovering`) incidents.
- `GET /api/v1/incidents/summary` — Global incident counts and health state summary.
- `GET /api/v1/incidents/governor-contract` — Typed read-only `GovernorHealthContract` for Command 14.
- `GET /api/v1/incidents/evaluations` — Paginated evaluation run history (`completed`, `partial`, `failed`).
- `GET /api/v1/incidents/{incident_id}`, `GET /api/v1/incidents/{incident_id}/timeline`, `GET /api/v1/incidents/{incident_id}/evidence` — Incident detail, state transition timeline, and bounded Loki/Tempo diagnostic evidence.
- `GET /api/v1/services/health` & `GET /api/v1/services/{service_id:path}/health` — Latest persisted per-service health states and metrics.

### 10. Command 12 — Explainable Optimisation Recommendation Endpoints (`200 OK` verified)

- `POST /api/v1/recommendations/generate` — Generate/deduplicate explainable recommendations from persisted waste, cost, and health intelligence (optionally triggering fresh evaluation).
- `GET /api/v1/recommendations` — Paginated, filtered recommendations (`service_id`, `signal`, `category`, `eligibility_status`, `review_status`, `risk_level`, `priority_tier`).
- `GET /api/v1/recommendations/summary` — Global recommendation counts by eligibility, review status, signal, and risk level.
- `GET /api/v1/recommendations/runs` & `GET /api/v1/recommendations/runs/{run_id}` — Recommendation generation run history and detail.
- `GET /api/v1/recommendations/{recommendation_id}` — Full recommendation detail including 12-question `ExplanationSections`, `ProposedActionSpec`, financial impact, and health context.
- `GET /api/v1/recommendations/{recommendation_id}/evidence` & `GET /api/v1/recommendations/{recommendation_id}/history` — Supporting waste/cost/health evidence and lifecycle transition audit trail.
- `GET /api/v1/recommendations/{recommendation_id}/policy-handoff` — Typed read-only `PolicyHandoffContract` for Command 13.
- `POST /api/v1/recommendations/{recommendation_id}/reevaluate` — Re-evaluate eligibility/health constraints against current service health.
- `POST /api/v1/recommendations/{recommendation_id}/review` & `POST /api/v1/recommendations/{recommendation_id}/dismiss` — Record human review (`approved_for_policy`, `deferred`, `rejected`) or dismissal with notes.

### 11. Command 13 — Policy Management & Audit Endpoints (`200 OK`/`201 Created` verified)

- `GET /api/v1/policies` & `POST /api/v1/policies` — List/filter policies or create an immutable draft from `recommendation_id` (`PolicyHandoffContract`) or allowlisted parameters.
- `GET /api/v1/policies/summary`, `GET /api/v1/policies/active`, & `GET /api/v1/policies/configuration/status` — Policy summary counts, active policy state, host config drift status, and Command 14 `GovernorPolicyContract`.
- `GET /api/v1/policies/{policy_id}`, `GET /api/v1/policies/{policy_id}/versions`, & `POST /api/v1/policies/{policy_id}/versions` — Policy detail, version list, and immutable new version creation.
- `POST /api/v1/policies/{policy_id}/validate`, `POST /api/v1/policies/{policy_id}/dry-run`, & `GET /api/v1/policies/{policy_id}/diff` — Layered semantic + official Collector validation, non-mutating dry-run, and unified/structured YAML diff.
- `POST /api/v1/policies/{policy_id}/approve` — Bind explicit human approval to exact policy version and candidate SHA-256 hash.
- `POST /api/v1/policies/{policy_id}/apply`, `GET /api/v1/policies/deployments/{deployment_id}`, `POST /api/v1/policies/deployments/{deployment_id}/reconcile`, & `POST /api/v1/policies/{policy_id}/rollback` — Preflight-checked restricted deployment (`pending_operator`), deployment status/reconciliation, and manual rollback.
- `GET /api/v1/policies/{policy_id}/history`, `GET /api/v1/policies/{policy_id}/deployments`, & `GET /api/v1/audit` — Policy lifecycle history, deployment history, and append-only audit log.

### 12. Command 14 — Incident-Aware Telemetry Budget Governor Endpoints (`200 OK` verified)

- `GET /api/v1/governor/status` — Operating mode, control mode, active/desired profiles, hysteresis state, trace-sampling assessment, and bounded-cardinality internal metrics.
- `GET /api/v1/governor/settings` & `PUT /api/v1/governor/settings` — Read or update hysteresis, cooldown, and control settings.
- `GET /api/v1/governor/budget` & `PUT /api/v1/governor/budget` — Read or update Decimal monthly/signal telemetry budgets and warning thresholds.
- `GET /api/v1/governor/profiles` & `POST /api/v1/governor/profiles/authorise` — List versioned profiles and bind standing operator authorisation to an immutable config hash.
- `GET /api/v1/governor/decisions`, `GET /api/v1/governor/transitions`, & `GET /api/v1/governor/transitions/{transition_id}` — Paginated explainable decisions and transition execution records.
- `POST /api/v1/governor/evaluate` — Run single-flight governor evaluation (`409` if already running).
- `POST /api/v1/governor/enable`, `POST /api/v1/governor/disable`, `POST /api/v1/governor/override`, & `POST /api/v1/governor/override/release` — Control governor mode (`advisory`, `automatic`, `disabled`) and time-bounded manual overrides.

### 13. Command 15 — Before-and-After Evaluation Endpoints (`200 OK`/`201 Created` verified)

- `GET /api/v1/evaluations` & `POST /api/v1/evaluations` — List/filter evaluations or create a pending evaluation definition (never mutates live infrastructure on POST).
- `GET /api/v1/evaluations/summary` — Latest completed evaluation summary, noise-log reduction, protected retention, achieved log savings, and trace-sampling status.
- `GET /api/v1/evaluations/{evaluation_id}`, `/comparison`, `/retention`, `/costs`, `/performance`, `/timeline`, `/report`, `/export?fmt=json|csv|markdown`, & `POST /{evaluation_id}/cancel` — Detailed evaluation views, exports, and cancellation.

### 14. Command 16 — Backend Prometheus Metrics & Grafana Dashboard Discovery (`200 OK` verified)

- `GET /metrics` — Prometheus text exposition format (`include_in_schema=False`) exporting bounded-cardinality `signalsense_*` intelligence gauges, `signalsense_api_requests_total`, and `signalsense_api_request_duration_seconds`.
- `GET /api/v1/dashboards` — Read-only discovery list returning `grafana_base_url` and metadata (`uid`, `title`, `category`, `description`, `file_name`, `relative_url`, `available`) for all six provisioned Grafana dashboards.

### OpenAPI Documentation
- Swagger UI: `GET /docs` (`200 OK`)
- ReDoc: `GET /redoc` (`200 OK`)
- OpenAPI 3.1 Schema: `GET /openapi.json` (`200 OK`)
