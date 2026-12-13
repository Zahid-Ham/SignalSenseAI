# SignalSense AI — Frontend Integration Contract (`docs/frontend-integration.md`)

**Source of truth:** Verified live OpenAPI 3.1.0 schema exported to [`docs/openapi.json`](openapi.json) (**100 paths, 108 operations**).  
**Base URL (local dev):** `http://127.0.0.1:8000` (API prefix: `/api/v1`).  
**CORS allowed default origin:** `http://localhost:5173`.  
**Correlation ID header:** Every response includes `X-Request-ID`.

> **Data provenance rule for UI:** Never display unavailable values as `0`, never conflate **illustrative USD estimates** or **projected savings** with **measured achieved savings**, and clearly badge `trace_sampling` as **deferred / non-deployable** and metric cardinality optimisation as **projected (not deployed)**.

---

## Global States & Error Handling

- **Loading state:** Use skeleton placeholders on initial query; keep previous data visible during background refetch (`placeholderData: keepPreviousData` in TanStack Query).
- **Empty state:** Render explicit guidance (e.g., *"No waste analysis runs yet — trigger an analysis or run the demo workload."*) rather than blank charts or zeroed KPIs.
- **Unavailable / stale state:** When a dependency is unavailable (`503` or `source_availability[src] !== "available"`) or `freshness_seconds` exceeds threshold, show a clear amber warning badge distinguishing **unavailable/stale** from measured zero.
- **Structured errors:** All `4xx`/`5xx` JSON errors include correlation context; surface safe error detail messages and never retry `400`/`404`/`409`/`422`.
- **Timestamps:** All timestamps are ISO-8601 UTC. Convert to local timezone only for display.
- **Credentials:** Do **not** embed Grafana admin passwords or backend secrets in frontend env vars or source code.

---

## Key Status Enums

- **Service health (`health_state`):** `unknown`, `initialising`, `healthy`, `recovering`, `degraded`, `incident`
- **Governor `control_mode`:** `disabled`, `advisory`, `automatic`, `manual_override`
- **Governor `operating_mode`:** `baseline`, `healthy_optimised`, `degraded`, `incident`, `recovering`, `unknown`, `manual_override`, `faulted`
- **Governor profiles:** `baseline`, `healthy`, `incident`, `recovery`, `unknown_health`
- **Finding protection (`protection_status`):** `protected`, `optimisation_candidate` (plus `unknown` treated conservatively as protected)
- **Evaluation `status`:** `pending`, `running`, `completed`, `completed_with_limitations`, `failed`, `cancelled`
- **Supported deployable policy capability:** Repetitive synthetic log filtering (`noise_marker`). **Deferred / unsupported:** healthy trace tail sampling, metric label removal.

---

## Screen-by-Screen API Contract

### 1. Workspace Overview (`/dashboard`)
- **Endpoints:** `GET /api/v1/overview?window=15m`, `GET /api/v1/health/dependencies`, `GET /api/v1/governor/status`, `GET /api/v1/evaluations/summary`
- **Refresh:** `10s–15s`
- **Notes:** Displays active service counts, gateway throughput, Collector stats, dependency health badges, current governor posture (`control_mode`, `operating_mode`, `verified_active_profile`), and latest completed evaluation highlight.

### 2. Service Inventory (`/services`)
- **Endpoints:** `GET /api/v1/services?window=15m`, `GET /api/v1/services/{service_id}`, `GET /api/v1/services/health`, `GET /api/v1/services/{service_id}/health`
- **Refresh:** `15s`
- **Notes:** Canonical inventory excludes placeholder Tempo identities (e.g., `<root span not yet received>`). Show request rate, technical error rate, business decline rate (separate from technical errors), p50/p95/p99 latency, and `health_state`.

### 3. Metrics & Cardinality Explorer (`/metrics`)
- **Endpoints:** `GET /api/v1/telemetry/metrics?window=15m`, `GET /api/v1/telemetry/metrics/labels`, `GET /api/v1/telemetry/metrics/metadata`, `GET /api/v1/telemetry/metrics/series`, `GET /api/v1/telemetry/collector`, `GET /api/v1/telemetry/sources`
- **Refresh:** `15s`
- **Notes:** Query parameter `window` accepts `5m`, `15m`, `1h`, `6h`, `24h` (or explicit `start`/`end` UTC). Missing Collector counters (`otelcol_exporter_send_failed_*`) return unavailable rather than `0`.

### 4. Logs & Waste Explorer (`/logs`)
- **Endpoints:** `GET /api/v1/telemetry/logs?window=15m&limit=20`, `GET /api/v1/telemetry/logs/summary`, `GET /api/v1/analysis/runs`, `POST /api/v1/analysis/runs`, `GET /api/v1/analysis/runs/{analysis_id}`, `GET /api/v1/analysis/runs/{analysis_id}/findings`, `GET /api/v1/analysis/findings`, `GET /api/v1/analysis/findings/{finding_id}`
- **Mutation:** `POST /api/v1/analysis/runs` (read-only telemetry analysis; safe to confirm with single button click).
- **Refresh:** `15s` for logs; manual/on-completion for analysis runs.

### 5. Trace Explorer (`/traces`)
- **Endpoints:** `GET /api/v1/telemetry/traces?window=15m&limit=10`, `GET /api/v1/telemetry/traces/{trace_id}`
- **Refresh:** `15s` or manual search.
- **Notes:** Supports linking `trace_id` from logs directly to `/traces/{trace_id}`.

### 6. Cost Intelligence (`/costs`)
- **Endpoints:** `GET /api/v1/costs`, `GET /api/v1/costs/breakdown`, `GET /api/v1/costs/services`, `GET /api/v1/costs/savings`, `GET /api/v1/costs/estimates`, `POST /api/v1/costs/estimates`, `GET /api/v1/costs/estimates/{estimate_id}`, `POST /api/v1/costs/simulate`
- **Refresh:** On demand / `60s`.
- **Notes:** Always label pricing figures as **illustrative USD estimates** and `conservative`/`base`/`optimistic` savings as **projected opportunities** (distinct from measured achieved log savings).

### 7. Recommendations (`/recommendations`)
- **Endpoints:** `GET /api/v1/recommendations`, `GET /api/v1/recommendations/summary`, `POST /api/v1/recommendations/generate`, `GET /api/v1/recommendations/runs`, `GET /api/v1/recommendations/runs/{run_id}`, `GET /api/v1/recommendations/{recommendation_id}`, `GET /api/v1/recommendations/{recommendation_id}/evidence`, `POST /api/v1/recommendations/{recommendation_id}/dismiss`
- **Mutation confirmation:** Confirm before dismissing a recommendation (require dismissal reason).
- **Notes:** Respect `eligibility_status` (`eligible`, deferred during `recovering`/incident, blocked for protected signals) and `freshness`.

### 8. Policy Management (`/policies`)
- **Endpoints:** `GET /api/v1/policies`, `POST /api/v1/policies`, `GET /api/v1/policies/summary`, `GET /api/v1/policies/active`, `GET /api/v1/policies/configuration/status`, `GET /api/v1/policies/{policy_id}`, `GET /api/v1/policies/{policy_id}/versions`, `POST /api/v1/policies/{policy_id}/versions`, `POST /api/v1/policies/{policy_id}/validate`, `POST /api/v1/policies/{policy_id}/dry-run`, `GET /api/v1/policies/{policy_id}/diff`, `POST /api/v1/policies/{policy_id}/approve`, `POST /api/v1/policies/{policy_id}/apply`, `GET /api/v1/policies/deployments/{deployment_id}`, `POST /api/v1/policies/deployments/{deployment_id}/reconcile`, `POST /api/v1/policies/{policy_id}/rollback`, `GET /api/v1/policies/{policy_id}/history`, `GET /api/v1/policies/{policy_id}/deployments`
- **Confirmation requirements:** **Explicit modal confirmation** showing unified YAML diff and candidate SHA-256 hash before `approve`, `apply`, and `rollback`.
- **Lifecycle rule:** Never render `pending_operator` deployments as completed.

### 9. Incident Monitoring (`/incidents`)
- **Endpoints:** `GET /api/v1/incidents`, `GET /api/v1/incidents/active`, `GET /api/v1/incidents/summary`, `GET /api/v1/incidents/evaluations`, `GET /api/v1/incidents/governor-contract`, `POST /api/v1/incidents/evaluate`, `GET /api/v1/incidents/{incident_id}`, `GET /api/v1/incidents/{incident_id}/evidence`
- **Refresh:** `10s`.

### 10. Governor Controls (`/governor` or section in `/policies`/`/incidents`)
- **Endpoints:** `GET /api/v1/governor/status`, `GET /api/v1/governor/settings`, `PUT /api/v1/governor/settings`, `GET /api/v1/governor/budget`, `PUT /api/v1/governor/budget`, `GET /api/v1/governor/profiles`, `POST /api/v1/governor/profiles/authorise`, `GET /api/v1/governor/decisions`, `GET /api/v1/governor/transitions`, `GET /api/v1/governor/transitions/{transition_id}`, `POST /api/v1/governor/evaluate`, `POST /api/v1/governor/enable`, `POST /api/v1/governor/disable`, `POST /api/v1/governor/override`, `POST /api/v1/governor/override/release`
- **Confirmation requirements:** Require explicit confirmation for `enable` (especially `automatic`), `profiles/authorise`, and `override`.
- **Refresh:** `10s`.

### 11. Before-and-After Evaluations (`/evaluations`)
- **Endpoints:** `GET /api/v1/evaluations`, `POST /api/v1/evaluations`, `GET /api/v1/evaluations/summary`, `GET /api/v1/evaluations/{evaluation_id}`, `GET /api/v1/evaluations/{evaluation_id}/comparison`, `GET /api/v1/evaluations/{evaluation_id}/retention`, `GET /api/v1/evaluations/{evaluation_id}/costs`, `GET /api/v1/evaluations/{evaluation_id}/performance`, `GET /api/v1/evaluations/{evaluation_id}/timeline`, `GET /api/v1/evaluations/{evaluation_id}/report`, `GET /api/v1/evaluations/{evaluation_id}/export?fmt=json|csv|markdown`, `POST /api/v1/evaluations/{evaluation_id}/cancel`
- **Notes:** Show `comparable`, `seed`, `workload_plan_hash`, and `limitations` alongside every chart.

### 12. Settings & Audit History (`/settings`, `/audit`)
- **Endpoints:** `GET /api/v1/version`, `GET /api/v1/health`, `GET /api/v1/health/ready`, `GET /api/v1/health/dependencies`, `GET /api/v1/audit?limit=10` (plus pricing profile & governor settings/budget endpoints above).

### 13. Grafana Dashboard Navigation
- **Endpoint:** `GET /api/v1/dashboards`
- **Sample verified response:**
  ```json
  {
    "grafana_base_url": "http://127.0.0.1:3000",
    "total": 6,
    "dashboards": [
      {
        "uid": "signalsense-infra-overview",
        "title": "SignalSense Infrastructure Health",
        "category": "Infrastructure",
        "file_name": "system-overview.json",
        "relative_url": "/d/signalsense-infra-overview",
        "available": true
      }
    ]
  }
  ```
- **Note:** Construct deep links using `${grafana_base_url}${relative_url}` and open in a new tab; never embed Grafana admin credentials.
