# Known Limitations

1. **Local-Only Observability Security Configuration:**
   - Loki (`auth_enabled: false`), Collector OTLP (`insecure: true`), and Tempo OTLP (`insecure: true`) are configured strictly for isolated localhost development (`127.0.0.1`-bound ports) and are not production-ready security configurations.
   - Baseline Collector pipeline has no tail sampling or aggressive filtering; resource exhaustion or downstream exporter failures can still drop telemetry.

2. **Grafana Tempo Datasource Health Endpoint:**
   - In Grafana `11.6.0`, `GET /api/datasources/uid/signalsense-tempo/health` returns `404` (`plugin.notImplemented`), whereas querying Tempo through `/api/datasources/proxy/uid/signalsense-tempo/api/traces/...` succeeds with HTTP `200`.

3. **Antigravity Sandbox Docker Access:**
   - Inside Antigravity's restricted sandbox, `docker` CLI cannot read `C:\Users\user\.docker\config.json` or connect to `npipe:////./pipe/docker_engine`; Docker commands must run outside the sandbox or from a standard user terminal.

4. **SQLite MVP Concurrency & Scope:**
   - The backend uses synchronous SQLAlchemy sessions with SQLite (`data/database/signalsense.db`). No domain ORM models or tables are created yet.

5. **Unimplemented Modules (Command 16+):**
   - Final Grafana product dashboards, authentication/RBAC, and React frontend UI screens remain unimplemented until Command 16+.
   - `GET /api/v1/health/dependencies` performs live checks against SQLite, Prometheus, Loki, Tempo, Grafana, and the OpenTelemetry Collector.

6. **Upstream Dependency Deprecation Warnings:**
   - `opentelemetry-instrumentation-logging==0.67b1` emits a `DeprecationWarning` against `opentelemetry-api==1.46.1`.
   - `fastapi.testclient` emits a `StarletteDeprecationWarning` regarding `httpx` vs `httpx2`.
   - `eslint@9.39.5` is pinned in `frontend/` due to `eslint-plugin-react@7.37.5` peer dependency constraints; Playwright browser binaries remain deferred.

7. **Demo Microservice Scope & In-Memory State:**
   - Synthetic users and orders (`MAX_IN_MEMORY_ORDERS=1000`) are stored in memory and reset on container restart.
   - Fault and noise controls (`fault_mode`, `latency_ms`, `noise_mode`) are strictly for local demo testing (`127.0.0.1`-bound) and must not be exposed publicly.

8. **Simulator Scope & Limitations:**
   - The simulator targets only local demo ports (`8001`–`8004` on `127.0.0.1`/`localhost`) with redirects disabled and workstation caps (`max_concurrency <= 50`, `max_rps <= 50`, `max_duration_seconds <= 300`, `max_total_requests <= 3000`).

9. **Observability Integration & Waste Detection Edge Cases (Commands 8–9):**
   - `otelcol_exporter_send_failed_spans` is not emitted by OpenTelemetry Collector Contrib `0.159.0` until an export failure occurs; `CollectorClient` reports `None` with an explicit warning when absent.
   - Tempo `/api/search` may transiently report `<root span not yet received>` for in-flight or external-`traceparent` traces; `InventoryService` excludes this placeholder from canonical services with a warning.
   - Waste detection thresholds (`configs/thresholds.example.yaml`) are demonstration heuristics; log template analysis and trace repetition analysis operate on bounded samples (`max_log_records_retrieved=500`, `max_trace_search_results=50`, `max_full_traces_retrieved=25`) and do not represent full-population billing volume.
   - On-demand analysis runs are synchronous within the HTTP request lifecycle (guarded by `max_analysis_concurrency=2` and `analysis_timeout_seconds=25.0`); authentication and authorisation are required before any non-local deployment.

10. **Cost Intelligence & Illustrative Pricing Limitations (Command 10):**
   - The default pricing profile (`configs/pricing.example.yaml`) is strictly illustrative (provider-independent USD assumptions); self-hosted Docker containers do not incur commercial ingestion bills, and estimates are not cloud invoices.
   - Prometheus, Loki, and Tempo in this local stack do not expose vendor-billed compressed ingestion bytes; log and trace byte volumes are proxy estimates (`sampled UTF-8 bytes + 160 B overhead` and `512 B/span`).
   - Short-window (`15m`) daily and monthly projections assume steady-state rates and amplify bursty demonstration workloads.
   - When Tempo `search_traces` returns `<root span not yet received>`, trace costs are placed in `unattributed_monthly_cost` rather than fabricated per-service.

11. **Incident Detection & Scheduler Limitations (Command 11):**
   - `IncidentScheduler` assumes a single scheduler-owning backend process in the local MVP and is disabled by default (`INCIDENT_SCHEDULER_ENABLED=false`).
   - Detection thresholds (`configs/thresholds.example.yaml`) are local demonstration heuristics; short-duration bursty simulator runs (`10s`) evaluated over a `45s`–`120s` Prometheus window smooth instantaneous peak error rates across the observation window.

12. **Recommendation Engine Scope & Limitations (Command 12):**
   - Recommendations are strictly advisory and read-only; no Collector policy deployment, approval workflow, or automatic rollback is active until Command 13+.
   - Default freshness thresholds (`max_analysis_age_minutes=60`, `max_cost_age_minutes=60`, `max_health_age_minutes=10`) are configurable heuristics; stale or missing health inputs conservatively block eligibility (`blocked_unknown_health` / `blocked_stale_inputs`).

13. **Policy Deployment & Collector Activation Limitations (Commands 13–13.1):**
   - `otel/opentelemetry-collector-contrib:0.159.0` does not hot-reload `/etc/otelcol-contrib/config.yaml` on Windows bind mounts; `scripts/apply_policy.py` and `scripts/rollback_policy.py` recreate `otel-collector` (`1.66s`–`1.91s`), causing brief in-flight buffered telemetry loss during restart.
   - `infrastructure/otel-collector/config.yaml` (`0ef2a2cb...`) and `profiles/baseline.yaml` (`c178faa2...`) are semantically identical YAML differing only in header comments; `detect_configuration_drift()` recognises semantic baseline equivalence as `in_sync`.
   - In `tail_sampling`, preserving unknown/incomplete traces via `ottl_condition` (`attributes["fault.mode"] == nil`) retains `100%` of multi-span healthy traces (`68/68`) because child HTTP spans do not carry `fault.mode`; propagating a trace-level classification attribute to all spans (or leaving tail sampling conservative) is required to sample healthy distributed traces without weakening unknown-trace protection.

14. **Budget Governor Limitations (Command 14):**
   - Healthy-mode automatic optimisation currently uses the verified `repetitive_log_filter` profile (`100%` synthetic noise reduction); `healthy_trace_tail_sampling` remains deferred until trace-level unknown-classification protection can be enforced without retaining `100%` of multi-span healthy traces.
   - Automatic execution is disabled by default (`control_mode="disabled"`, `governor_scheduler_enabled=false`) and requires `RestrictedScriptTransitionExecutor` (recreating `otel-collector` in `~14–15s`). Local operator identity is not authenticated identity until RBAC is implemented.

15. **Evaluation Engine Scope & Limitations (Command 15):**
   - Healthy trace tail sampling remains deferred (`deferred_unsupported`), so achieved evaluation savings reflect only the deployed `repetitive_log_filter` policy; metric cardinality savings remain projected engineering opportunities.
   - Collector `otelcol_exporter_send_failed_*` counters are absent until an export failure occurs (`None` / `"unavailable"`), and `10s` bursty experiment windows amplify steady-state monthly USD extrapolations.
10. **Command 16/17 — Remaining non-blocking notes**:
   - Grafana rendered screenshot visual inspection remains pending (all 6 dashboards verified via Grafana HTTP API + live PromQL/LogQL validation with 0 errors).
   - Local hackathon trust boundary only (no multi-user authentication; do not expose backend mutation endpoints or Grafana admin credentials publicly).
