# Setup Guide

This guide documents the SignalSense AI development environment prerequisites, detected system versions, dependency setup commands, backend startup, Alembic migration workflow, and verification procedures.

## 1. Required System Tools & Detected Versions

| Tool | Recommended | Detected Local Version | Notes |
|---|---|---|---|
| Node.js | 22 or 24 LTS | `v24.19.0` | Compatible with Vite 8 and React 19 |
| npm | Bundled with Node.js | `11.17.0` | Lockfile generated (`frontend/package-lock.json`) |
| Python | 3.12+ (3.11+ supported) | `3.14.7` | Prebuilt wheels verified for all runtime/dev dependencies |
| pip | Bundled with Python | `26.2.1` | Installed inside `backend/.venv` |
| Git | Latest stable | `2.55.0.windows.4` | — |
| Docker | Latest stable | `29.8.1` (build `4a63305`) | Images/containers not pulled or started yet |
| Docker Compose | v2+ / v5+ | `v5.5.1` (`docker-compose`) | Verified via `docker-compose --version` |

## 2. Planned Local Development Ports

| Service | Planned Local Port | Host-Based URL | Future Docker Compose URL |
|---|---|---|---|
| Frontend (Vite dev server) | `5173` | `http://localhost:5173` | — |
| Backend API (FastAPI) | `8000` | `http://localhost:8000` | `http://backend:8000` |
| Grafana | `3000` | `http://localhost:3000` | `http://grafana:3000` |
| Prometheus | `9090` | `http://localhost:9090` | `http://prometheus:9090` |
| Grafana Loki | `3100` | `http://localhost:3100` | `http://loki:3100` |
| Grafana Tempo (HTTP API) | `3200` | `http://localhost:3200` | `http://tempo:3200` |
| OpenTelemetry OTLP gRPC | `4317` | `http://localhost:4317` | `http://otel-collector:4317` |
| OpenTelemetry OTLP HTTP | `4318` | `http://localhost:4318` | `http://otel-collector:4318` |

## 3. Environment Configuration & Database Path Resolution

- Root template: `.env.example`
- Frontend template: `frontend/.env.example` (`VITE_APP_NAME`, `VITE_API_BASE_URL`, `VITE_GRAFANA_URL`; never store secrets in `VITE_` variables).
- Backend template: `backend/.env.example`
- **Database path resolution:** `backend/app/core/config.py` anchors relative `DATABASE_URL` paths (default `sqlite:///data/database/signalsense.db`) to the repository root (`SignalSenseAI/`), resolving to `SignalSenseAI/data/database/signalsense.db` regardless of whether Uvicorn is launched from `SignalSenseAI/` or `SignalSenseAI/backend/`. Explicit absolute paths and `sqlite:///:memory:` are preserved.

## 4. Backend Setup, Startup & Migrations

### Create Virtual Environment & Install Dependencies

**Windows (PowerShell):**

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install --upgrade pip
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-dev.txt
```

**Linux / macOS:**

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install --upgrade pip
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt
```

### Start the Backend Server Locally

**Windows (PowerShell):**

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**Linux / macOS:**

```bash
cd backend
./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### API Documentation URLs (when server is running)

- Root info: `http://127.0.0.1:8000/`
- Liveness: `http://127.0.0.1:8000/api/v1/health`
- Readiness: `http://127.0.0.1:8000/api/v1/health/ready`
- Dependencies: `http://127.0.0.1:8000/api/v1/health/dependencies`
- Version: `http://127.0.0.1:8000/api/v1/version`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

### Alembic Migration Workflow

Alembic is configured via `backend/alembic.ini` and `backend/app/db/migrations/env.py`, reading `Settings.resolved_database_url` and `Base.metadata`. Future schema changes should follow:

```powershell
cd backend
.\.venv\Scripts\alembic.exe current
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_change"
.\.venv\Scripts\alembic.exe upgrade head
```

*(Linux/macOS: use `./.venv/bin/alembic`.)*

### Backend Verification & Testing Commands

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\pytest.exe -v
```

## 5. Frontend Setup & Toolchain Commands

```bash
cd frontend
npm ci
npm run dev
npm run build
npm run lint
npm run format:check
npm run test
npm run test:coverage
```

## 6. Local Observability Infrastructure (Docker Compose)

### Prerequisites & Troubleshooting
- Start **Docker Desktop** (Linux container engine) before running infrastructure commands.
- Note: Inside Antigravity's restricted sandbox, `docker` CLI cannot access `C:\Users\user\.docker\config.json` or the Docker named pipe; run Docker Compose commands in an unrestricted terminal or with Docker Desktop running.

### Startup & Shutdown Commands

**Windows (PowerShell):**

```powershell
.\scripts\start.ps1
.\scripts\stop.ps1
```

**Linux / macOS:**

```bash
./scripts/start.sh
./scripts/stop.sh
```

*(Both stop scripts preserve named volumes `prometheus_data`, `loki_data`, `tempo_data`, and `grafana_data`. Never run `docker compose down -v` unless you intentionally want to wipe observability data.)*

### Planned Local Observability URLs
- Grafana: `http://127.0.0.1:3000` (credentials configured via `.env`, anonymous access disabled)
- Prometheus: `http://127.0.0.1:9090`
- Loki: `http://127.0.0.1:3100`
- Tempo HTTP API: `http://127.0.0.1:3200`
- OpenTelemetry Collector Health: `http://127.0.0.1:13133/`
- OTLP gRPC / HTTP: `127.0.0.1:4317` / `http://127.0.0.1:4318`

## 7. Demo Microservices (Docker Compose `demo` Profile)

- **Start infrastructure only:** `.\scripts\start.ps1` (or `./scripts/start.sh`)
- **Start demo microservices (with infrastructure):** `.\scripts\start-demo.ps1` (or `./scripts/start-demo.sh`)
- **Check demo status:** `.\scripts\status-demo.ps1` (or `./scripts/status-demo.sh`)
- **Stop only demo microservices (preserves observability stack & volumes):** `.\scripts\stop-demo.ps1` (or `./scripts/stop-demo.sh`)
- **Stop complete stack (preserves persistent volumes):** `.\scripts\stop.ps1` (or `./scripts/stop.sh`)
- **Host URLs (localhost-bound):** API Gateway `http://127.0.0.1:8001`, Order Service `8002`, Payment Service `8003`, User Service `8004`.

## 8. Running the Deterministic Traffic Simulator

**Windows (PowerShell):**

```powershell
.\backend\.venv\Scripts\python.exe -m simulator list-scenarios
.\backend\.venv\Scripts\python.exe -m simulator plan --scenario normal_traffic --seed 42
.\backend\.venv\Scripts\python.exe -m simulator run --scenario normal_traffic --seed 42
```

**Linux / macOS:**

```bash
./backend/.venv/bin/python -m simulator list-scenarios
./backend/.venv/bin/python -m simulator plan --scenario normal_traffic --seed 42
./backend/.venv/bin/python -m simulator run --scenario normal_traffic --seed 42
```

## 9. Running the Main FastAPI Backend

**Windows (PowerShell):**

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

- OpenAPI Swagger UI: `http://127.0.0.1:8000/docs`
- Dependency health check: `http://127.0.0.1:8000/api/v1/health/dependencies`

## 10. Database Migrations & Running Waste Analysis (Command 9)

```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
```

Trigger a 3-signal waste detection run against the running backend:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/analysis/runs" -ContentType "application/json" -Body '{"signals":["metrics","logs","traces"],"window":"15m"}'
```

## 11. Pricing Configuration & Cost Intelligence (Command 10)

Default illustrative pricing is loaded from `configs/pricing.example.yaml` on first access.

Create a cost snapshot and run a what-if simulation:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/costs/estimates" -ContentType "application/json" -Body '{"window":"15m","include_savings":true}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/costs/simulate" -ContentType "application/json" -Body '{"healthy_trace_retention_fraction":"0.25","eligible_log_reduction_fraction":"0.70","candidate_metric_series_reduction_fraction":"0.75"}'
```

## 12. Incident Detection & Periodic Scheduler (Command 11)

- Periodic background evaluation is **disabled by default** (`INCIDENT_SCHEDULER_ENABLED=false`). Set `INCIDENT_SCHEDULER_ENABLED=true` in `backend/.env` when running a single-process backend to enable APScheduler periodic evaluation.
- Trigger manual evaluation and inspect incidents/health:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/incidents/evaluate" -ContentType "application/json" -Body '{"window_seconds":120}'
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/incidents/active"
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/services/health"
```

## 13. Explainable Optimisation Recommendations (Command 12)

- Recommendation generation is strictly read-only with respect to Collector and microservice configuration (it never applies policies automatically).
- Generate and inspect recommendations after running waste analysis, cost estimation, and incident evaluation:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/recommendations/generate" -ContentType "application/json" -Body '{"window":"15m","refresh_inputs":false}'
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/recommendations/summary"
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/recommendations?eligibility_status=eligible_for_review"
```

## 14. Policy Management, Dry-Run, Approval, Apply & Rollback (Command 13)

- Apply Alembic migrations (`cd backend; .\.venv\Scripts\python.exe -m alembic upgrade head`), then create, dry-run, validate, diff, approve, and stage a policy:

```powershell
$pol = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/policies" -ContentType "application/json" -Body '{"recommendation_id":"<rec_id>"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/policies/$($pol.id)/dry-run" -ContentType "application/json" -Body '{"run_official_collector":true}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/policies/$($pol.id)/validate" -ContentType "application/json" -Body '{"run_official_collector":true}'
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/policies/$($pol.id)/diff"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/policies/$($pol.id)/approve" -ContentType "application/json" -Body '{"approved_by":"local-operator","approval_reason":"Verified dry-run and diff"}'
$dep = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/policies/$($pol.id)/apply" -ContentType "application/json" -Body '{"requested_by":"local-operator"}'
```

- Execute the restricted host-side deployment or rollback script only when authorised:

```powershell
.\backend\.venv\Scripts\python.exe scripts/validate_config.py
.\backend\.venv\Scripts\python.exe scripts/apply_policy.py --deployment-id $($dep.id)
.\backend\.venv\Scripts\python.exe scripts/rollback_policy.py --deployment-id $($dep.id)
.\backend\.venv\Scripts\python.exe scripts/rollback_policy.py --to-baseline
```

## 15. Incident-Aware Telemetry Budget Governor (Command 14)

- Periodic governor scheduling is **disabled by default** (`GOVERNOR_SCHEDULER_ENABLED=false`, `control_mode="disabled"`).
- Enable advisory or authorised automatic mode, inspect status, disable, and restore baseline:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/governor/enable" -ContentType "application/json" -Body '{"mode":"advisory","actor":"local-operator","reason":"Advisory monitoring"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/governor/profiles/authorise" -ContentType "application/json" -Body '{"profile_id":"healthy","policy_id":"<policy_id>","authorised_by":"local-operator","reason":"Authorise healthy log filter"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/governor/enable" -ContentType "application/json" -Body '{"mode":"automatic","actor":"local-operator","reason":"Authorised automatic mode"}'
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/governor/status"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/governor/disable" -ContentType "application/json" -Body '{"disable_behavior":"restore_baseline","actor":"local-operator","reason":"End session"}'
.\backend\.venv\Scripts\python.exe scripts/rollback_policy.py --to-baseline
```
