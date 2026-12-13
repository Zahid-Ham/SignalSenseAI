# SignalSense AI

**Collect Less Noise. Preserve More Intelligence.**

SignalSense AI is an incident-aware telemetry intelligence and policy-control layer built on top of open-source observability infrastructure. It analyses metrics, logs and traces to identify telemetry waste, estimates observability costs using transparent pricing assumptions, recommends safe optimisations, and adapts collection to system health under approved policies.

## Technology Stack

- **Frontend:** React.js (JavaScript), Vite, React Router, TanStack Query, Axios, Recharts, Lucide React, React Hook Form, Zod
- **Backend:** Python 3.11+ (verified locally on 3.14.7), FastAPI, Pydantic, HTTPX, SQLAlchemy, Alembic, SQLite, NumPy, Pandas, Scikit-learn, APScheduler, PyYAML, Prometheus Client, OpenTelemetry, Pytest, Ruff
- **Observability:** OpenTelemetry SDK & Collector Contrib, Prometheus, Grafana Loki, Grafana Tempo, Grafana
- **Infrastructure & Workload:** Docker Compose, instrumented Python demo services, deterministic traffic & incident simulator

## Project Status

**Backend Foundation Complete (Pre-Feature Phase):**
- Project directory scaffolding and frontend/backend dependency environments are set up.
- The FastAPI backend foundation is implemented and verified (46 passing tests, 96% foundational coverage).
- Docker Compose observability infrastructure (`otel-collector:0.159.0`, `prometheus:v3.2.1`, `loki:3.4.2`, `tempo:2.7.2`, `grafana:11.6.0`) is deployed and verified end-to-end across metrics, logs, and traces.
- Four instrumented FastAPI demo microservices (`api-gateway`, `order-service`, `payment-service`, `user-service`) are implemented under the Docker Compose `demo` profile and verified end-to-end across Prometheus, Loki, Tempo, and Grafana.
- A deterministic Python traffic simulator and controlled incident injector (`simulator/`) with 7 validated scenarios and independent ground-truth recording (`data/ground-truth/<run-id>/`) is implemented and verified against the running 9-container stack.
- Backend observability integration clients, multi-signal waste detection, cost intelligence, incident detection, explainable recommendation, telemetry policy management, the Incident-Aware Telemetry Budget Governor, and the Before-and-After Evaluation Engine are implemented and verified (`93` backend tests, `8` demo-service tests, `16` simulator tests). Final Grafana product dashboards and React frontend UI screens remain for subsequent commands.

See [context.md](./context.md) for the master architectural baseline, [docs/setup-guide.md](./docs/setup-guide.md) for setup and startup commands, [docs/api-reference.md](./docs/api-reference.md) for implemented endpoints (telemetry inventory, waste detection, pricing, cost intelligence, what-if simulations, incident/service-health, recommendations, policy/audit, budget governor, and evaluation APIs), [docs/policy-management.md](./docs/policy-management.md) for the policy lifecycle and restricted deployment architecture, and [docs/evaluation-methodology.md](./docs/evaluation-methodology.md) for measured before-and-after results.
