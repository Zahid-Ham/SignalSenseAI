# SignalSense AI — Master Project Context

**Team:** Code Creators  
**Event:** Observability Hackathon 2026  
**Track:** The Cost of Noise: Smarter Signals, Lower Bills  
**Project:** SignalSense AI — Incident-Aware Telemetry Intelligence & Cost Optimisation  
**Tagline:** Collect Less Noise. Preserve More Intelligence.

## 1. Instructions for Antigravity

Read this file before every implementation task. Treat it as the project baseline, not an instruction to implement everything immediately. Implement only the scope of the current user command. Inspect existing files before editing; preserve working functionality. Do not introduce dependencies, frameworks, paid services or architectural changes without explaining the need and obtaining approval. Never fabricate telemetry, test results or savings. Clearly distinguish simulated data, illustrative examples, estimates and measured results. Do not expose secrets. Use environment variables and provide `.env.example` files. Report changed files, commands executed, test results, limitations and the next suggested step after each task. Do not claim tests passed unless executed successfully. Keep this document aligned with explicitly approved changes.

## 2. Problem and vision

Cloud-native applications generate metrics, logs and traces across many microservices. Over-instrumentation, high-cardinality labels, repetitive logs and indiscriminate tracing can increase ingestion, processing and storage costs while making diagnosis more difficult. SignalSense AI is an intelligence and policy-control layer on top of existing open-source observability infrastructure. It identifies waste, estimates costs, recommends safe optimisations, and adapts collection to system health under approved policies. It does not replace Grafana, Prometheus, Loki, Tempo or OpenTelemetry, and does not claim to repair application failures.

### Real-world use cases

- E-commerce flash sales: orders, payments, inventory and notifications generate large volumes of routine telemetry; reduce redundant logs and sample healthy traces.
- Payment failures: detect elevated error rates or latency and increase prospective diagnostic trace retention.
- Cardinality explosion: detect expensive metric dimensions such as user_id or order_id; recommend instrumentation changes or safe aggregation rather than blindly deleting labels.
- Enterprise log overload: identify repetitive low-value log patterns and propose narrowly scoped filtering while protecting important error, audit and security events.

## 3. Objectives and core capabilities

1. Telemetry waste detection across metrics, logs and traces.
2. Cost intelligence using configurable, transparent pricing assumptions.
3. Adaptive trace sampling that prioritises errors and slow requests.
4. Incident detection based on error rates, latency and service health.
5. Explainable policy recommendations, validation, approval, deployment and rollback.
6. Before/after evaluation with comparable workloads and critical-signal retention measurements.

Flagship USP: Incident-Aware Telemetry Budget Governor. Normal mode reduces low-value collection; incident mode increases diagnostic retention within an approved budget; recovery mode returns to normal after a configurable cooldown. Unified signal intelligence, explainability and visibility-preserving evaluation distinguish the project.

## 4. Technology stack

- Frontend: React with JavaScript (not TypeScript), Vite, React Router. Select styling and chart libraries during dependency setup. Use responsive CSS and reusable components.
- Backend: Python 3.11+ and FastAPI, Pydantic, HTTPX, SQLAlchemy, SQLite, NumPy, Pandas, Scikit-learn where justified, Pytest. Prefer a simple modular monolith for the MVP.
- Observability: OpenTelemetry SDK and Collector Contrib, Prometheus, Grafana Loki, Grafana Tempo, Grafana. Pin compatible image and dependency versions during setup; verify configuration against those versions.
- Deployment: Docker Compose for local infrastructure and reproducible demonstration. No Kubernetes requirement for MVP.
- Workload: instrumented Python demo services and a deterministic load generator.
- No paid API or LLM dependency. Statistical/rule-based detection is the baseline; ML is optional and must be evaluated against that baseline. No external LLM is needed to explain structured recommendations.

## 5. Architecture and data flow

```mermaid
flowchart LR
  A[Instrumented demo services] -->|OTLP| B[OpenTelemetry Collector]
  B -->|Metrics| C[Prometheus]
  B -->|Logs| D[Loki]
  B -->|Traces| E[Tempo]
  C --> F[FastAPI intelligence engine]
  D --> F
  E --> F
  F --> G[Recommendation and policy manager]
  G -->|Approved validated configuration| B
  F --> H[React workspace]
  F --> I[(SQLite application state)]
  C --> J[Grafana]
  D --> J
  E --> J
  F -->|Engine metrics| C
```

Use supported OTLP receivers/exporters and compatible backend endpoints. Prometheus can scrape Collector-exported metrics; choose a verified Loki ingestion path and Tempo OTLP ingestion. Keep signal-specific processing pipelines separate. Apply tail sampling only to traces; use supported filter/transform processors where appropriate and batch after sampling. Route all spans of a trace consistently to the tail-sampling decision point. The engine queries backends using supported APIs (PromQL, LogQL, TraceQL/search APIs as applicable). Grafana queries the observability backends directly; publish engine metrics for Grafana to display. React uses the FastAPI API, not direct database access. Correlate signals using service names, time windows and trace IDs where available. Do not use trace IDs as metric labels.

## 6. Backend modules and responsibilities

### 6.1 Configuration and infrastructure clients

Typed environment settings, structured logging, health/readiness endpoints, bounded request timeouts, retries with backoff, connection handling, explicit unavailable/stale data states. Implement independent Prometheus, Loki and Tempo adapters with mockable interfaces. Do not return invented values on backend failures.

### 6.2 Telemetry inventory and waste analyser

Discover services and signal volumes over explicit time windows. Metrics: analyse active series and label cardinality using bounded queries; rank suspicious metric/label pairs. Logs: normalise variable fields into patterns, calculate repetition and severity distributions using bounded samples. Traces: estimate healthy/error/slow distributions from available trace data and clearly identify sampling bias. Return evidence, confidence, affected services, time range and limitations. Avoid unbounded high-cardinality queries.

### 6.3 Cost estimator

Maintain configurable pricing units, currency, ingestion rates, storage assumptions, retention days and optional processing charges. Compute estimates only from compatible units. If byte counts are unavailable, use documented proxies and label estimates accordingly. Separate metric series/sample counts, log bytes and trace counts/bytes. Do not equate trace-count reduction with total telemetry cost savings. Record baseline assumptions and pricing version.

### 6.4 Incident detection

Use configurable thresholds, rolling baselines, minimum traffic, consecutive-window confirmation, hysteresis and cooldown. Track service error rate, latency percentiles and traffic. Use unsampled request metrics for incident detection wherever possible. Missing data is unknown, not healthy. Start with deterministic rules; optionally compare Isolation Forest or other lightweight anomaly detection after sufficient data exists. Maintain incident lifecycle and evidence. Do not claim retrospective recovery of discarded telemetry.

### 6.5 Recommendation engine

Produce structured recommendations with ID, category, affected service/signal, evidence, rationale, proposed action, estimated impact, confidence, risk, prerequisites and status. Examples: reduce healthy trace sampling, filter narrowly scoped repetitive success logs, change high-cardinality instrumentation. Avoid unsupported claims that dropping a metric label automatically merges existing series correctly. Recommend application-side fixes or verified aggregation when needed. Never automatically remove critical telemetry or change audit/security logging.

### 6.6 Policy control and budget governor

Support draft, validated, approved, applied, failed, superseded and rolled-back states. Use versioned policy profiles, schema validation, allowlisted operations, config diff, dry-run/validation, health checks, audit history and rollback. Initially run in recommendation-only mode. Use explicit approval for policy deployment; automatic incident switching is limited to previously approved profiles. Apply config through a controlled local deployment mechanism, not arbitrary shell commands or unrestricted Docker socket access from the API. Collector reload/restart behaviour depends on the selected version and deployment mechanism; verify it and account for interruption or in-flight trace loss. Preserve error/slow traces through explicit tail-sampling rules, subject to buffer limits and upstream availability. Budget constraints must never silently override protected-signal rules. Include manual override, cooldown and failure-safe behaviour. No destructive edits to historical telemetry.

### 6.7 Evaluation engine

Capture baseline and optimised runs with the same workload seed, duration and failure pattern. Compare per-signal volume, active series, log bytes, trace counts, estimated cost and diagnostic retention. Track generated and retained error trace IDs using independent workload ground truth. Record collector dropped/refused spans and processing overhead where available. Report uncertainty, missing measurements and test conditions. Calculate reduction = (baseline - optimised) / baseline * 100 only when baseline > 0. Error retention = retained unique error traces / generated unique error traces. An illustrative example: 100,000 traces, 99,000 healthy and 1,000 errors, retaining 10% of healthy and all errors yields 10,900 traces, an 89.1% trace-count reduction and theoretical 100% error retention. This is not a benchmark or total telemetry reduction.

### 6.8 Application persistence

SQLite stores service metadata/cache where useful, pricing configurations, recommendations, policy versions, approval/audit events, incident history, evaluation runs and user preferences. Use SQLAlchemy models and migrations. Do not duplicate raw telemetry into SQLite. Store UTC timestamps and stable identifiers. Authentication/RBAC is a later approved phase; local MVP should be bound to trusted interfaces, and policy mutation must not be exposed publicly without access controls.

## 7. Proposed API contract

Use `/api/v1` prefix for application APIs. Finalise schemas during implementation; do not create fake successful endpoints merely to fill this list.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | /health | Process health |
| GET | /ready | Dependency readiness |
| GET | /api/v1/overview | Summary with time range and data freshness |
| GET | /api/v1/services | Service inventory |
| GET | /api/v1/telemetry/metrics | Metric analysis |
| GET | /api/v1/telemetry/logs | Log analysis |
| GET | /api/v1/telemetry/traces | Trace analysis |
| GET | /api/v1/costs | Estimated costs and assumptions |
| GET/PUT | /api/v1/pricing | Pricing configuration |
| GET | /api/v1/recommendations | Recommendations and evidence |
| POST | /api/v1/analysis/runs | Start bounded analysis |
| GET | /api/v1/incidents | Incident history/status |
| GET/POST | /api/v1/policies | List/create policy drafts |
| POST | /api/v1/policies/{id}/validate | Validate draft |
| POST | /api/v1/policies/{id}/approve | Approve validated version |
| POST | /api/v1/policies/{id}/apply | Controlled deployment |
| POST | /api/v1/policies/{id}/rollback | Restore approved previous version |
| GET/POST | /api/v1/evaluations | Evaluation history/start run |
| GET | /api/v1/evaluations/{id} | Evaluation details |
| GET | /api/v1/audit | Policy audit history |

Use consistent error responses, pagination, filters, UTC time ranges and input validation. Use REST polling initially; WebSocket/SSE only if justified for live updates. Expose OpenAPI docs. Restrict CORS to configured frontend origins. Use background jobs with explicit lifecycle and avoid duplicate scheduler execution.

## 8. Frontend product scope

The React application is an optimisation workspace complementary to Grafana, not a replacement for Grafana. Planned screens: public landing page, overview dashboard, service inventory, metrics/cardinality explorer, log waste explorer, trace sampling explorer, cost intelligence, recommendations, policy management, incidents, before/after evaluations, settings and audit history. Grafana links or dashboards provide deeper signal exploration. Do not build all screens at once.

### Visual design workflow

For every screen or landing-page frame, the user first receives a visual reference image from ChatGPT. In the next turn the user receives a natural-language Antigravity implementation command referring to that image. Antigravity must use the supplied image as the visual reference, while building real accessible React components, not embedding the screenshot as the UI. Implement one approved frame at a time; preserve previously approved frames and shared design tokens. No UI generation before the user provides the relevant reference and command.

### MASTER UI DIRECTION (mandatory for every screen and visual reference)

Design and implement this UI as if it were created by a senior product designer and an experienced frontend engineering team — not generated from a generic AI/vibe-coding template.

Prioritize clarity, hierarchy, usability, accessibility, consistency and visual restraint. The interface should feel intentional, premium and thoughtfully designed, with strong typography, spacing, alignment, subtle interactions and a cohesive design system.

Avoid generic AI-generated patterns: no neon colors, excessive gradients, glassmorphism, dark-mode-by-default aesthetics, glowing effects, excessive rounded cards, floating blobs, unnecessary animations, emojis, oversized headings, excessive badges, decorative clutter or components that exist only to look impressive.

Use proper icons instead of emojis. Keep layouts clean and purposeful. Prefer whitespace, typography, imagery and subtle visual details over decoration. Every component should have a clear UX purpose.

Do not blindly follow common SaaS/vibe-coded patterns. Make deliberate design decisions appropriate to the product, audience and context. The final result should feel like a real, polished product designed by humans — distinctive, accessible, calm and production-ready.

### Product-specific implementation and acceptance criteria

- Apply this direction to both landing-page frames and the authenticated observability workspace, as well as all visual references generated before implementation. It supersedes conflicting aesthetic defaults elsewhere in this document.
- Default to a restrained light theme. An optional dark theme may be implemented only when approved; maintain accessible contrast in both themes. The pitch deck cream background is not a mandatory application colour.
- Establish shared design tokens for typography, spacing, colours, borders, radii, elevation, focus states and motion. Reuse these across screens rather than inventing a new visual language for each frame.
- Use a consistent icon library, meaningful labels and accessible names for icon-only controls. Avoid decorative icons that compete with information.
- Design for SREs and developers: prioritise readable dense tables, purposeful charts with units and legends, time ranges, service filters, incident context and clear policy actions. Reserve warning and error colours for meaningful states; never rely on colour alone.
- Target WCAG 2.2 AA accessibility: semantic HTML, keyboard navigation, visible focus, sufficient contrast, reduced-motion support and accessible chart summaries. Verify responsive layouts and avoid unintended horizontal overflow.
- Use actual backend API data; clearly label temporary mock data. Provide loading, empty, error and stale-data states. Do not show invented savings as live measurements.
- For every approved visual reference, implement real reusable React components, preserve the intended hierarchy and spacing, and report any necessary accessibility or responsive deviations. Do not embed the reference screenshot as the interface.
- Review each implemented screen against its approved reference and this direction before moving on. Check visual consistency, responsiveness, keyboard usability, functional controls and all relevant data states. Do not add decorative elements or unrelated features merely to fill space.

## 9. Demo workload and infrastructure

Build a small e-commerce-style workload with API gateway, order, payment and user/inventory services as appropriate. Instrument request metrics, structured logs and distributed traces with OpenTelemetry. Simulate normal traffic, flash-sale bursts, repeated success logs, controlled high-cardinality metrics and payment errors/latency. Keep intentionally noisy instrumentation isolated to the demo. Provide reproducible seeds, bounded request rates, start/stop controls and cleanup. Never generate load against external services. Provision Grafana data sources and dashboards through version-controlled configuration. Use Docker Compose health checks, named volumes, local networking and pinned versions. Avoid exposing backend stores publicly. Document host resource requirements and startup order.

## 10. Testing and quality gates

- Unit tests: cost arithmetic/units, cardinality detection, log normalisation, incident thresholds, sampling recommendations, policy state transitions and evaluation math.
- Adapter tests: mocked Prometheus/Loki/Tempo responses, timeout/error handling, missing data and pagination.
- Integration tests: instrumented service -> Collector -> backends; verify real metrics, logs and traces are queryable.
- Policy tests: invalid configuration rejection, approval enforcement, controlled apply, health verification, rollback, incident switching and cooldown.
- End-to-end evaluation: baseline and optimised workloads, injected failures, independent ground truth, critical retention and resource overhead.
- Frontend tests: API integration, error/loading states, navigation, responsive layout and accessible controls once UI is implemented.
- Never use live production data or credentials in fixtures. Distinguish tests that were executed from those merely written.

## 11. Development sequence

Phase 0: Place this context.md in project root. No application code yet.
Phase 1: Create the complete approved directory skeleton. Do not install dependencies or implement features in this phase.
Phase 2: Initialise React/Vite and Python environment, install compatible dependencies, lock versions, verify minimal toolchain. Coordinate scaffolding with existing directories to avoid overwrites.
Phase 3: Backend foundation, settings, database, health checks and tests.
Phase 4: Docker Compose observability infrastructure and verified backend adapters.
Phase 5: Instrumented demo services, traffic generator and baseline telemetry verification.
Phase 6: Waste analysis, cost estimator and recommendation engine with tests.
Phase 7: Incident detection, policy profiles, validation/approval, controlled deployment and rollback.
Phase 8: Evaluation engine and provisioned Grafana dashboards; measure results.
Phase 9: Frontend development using the approved image-first workflow, beginning with landing page frames, then application screens.
Phase 10: Frontend/backend integration, end-to-end tests, UX polish, documentation and demo rehearsal.

Each phase may be split into smaller commands. Backend-first is the current agreed sequence. Do not advance automatically. If a phase depends on an unfinished prerequisite, report it and propose a scoped fix.

## 12. Hackathon success criteria

A reproducible local demo must show real telemetry from instrumented services, detect at least one waste opportunity for each signal where feasible, generate evidence-backed recommendations, apply an approved policy safely, inject a payment incident, and compare baseline/optimised measurements in Grafana. Demonstrate actual critical-signal retention and disclose failures or limitations. Report estimated costs separately from measured ingestion and retention. No guaranteed percentage savings, perfect anomaly detection or universal error retention claims. A smaller working end-to-end prototype is preferable to many incomplete features.

## 13. Documentation and deliverables

Maintain README with prerequisites, setup, startup, test and demo instructions; architecture documentation; API documentation; sample environment files; reproducible workload scenarios; policy examples; Grafana provisioning; evaluation methodology and measured results. Keep secrets, virtual environments, node_modules, generated caches and local databases out of version control. Maintain a concise implementation log. Final demo narrative: generate noise -> observe baseline -> detect waste -> approve optimisation -> inject incident -> preserve diagnostics -> compare measured results.

## 14. Current status

Idea and pitch deck prepared. Application implementation and benchmark results are not yet verified. The immediate task is only to establish this master context. Wait for the next explicit command before generating directories or installing dependencies.
