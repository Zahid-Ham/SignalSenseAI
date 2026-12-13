# Testing Guide

This guide documents the SignalSense AI backend testing layout, isolation fixtures, and verification commands.

## 1. Test Structure

- `backend/tests/conftest.py`: Shared Pytest fixtures (`tmp_db_path`, `make_settings`, `test_settings`, `app_factory`, `app`, `client`, `db_session`).
- `backend/tests/unit/`: Isolated unit tests for configuration, SQLite/SQLAlchemy helpers, middleware, exception handlers, dependency-import smoke checks, observability integration clients (`test_integrations.py`), inventory/dashboard services (`test_inventory_and_services.py`), Command 9 waste detection analysers (`test_waste_analyzers.py`), Command 10 financial units/volume/cost/savings (`test_cost_intelligence.py`), Command 11 anomaly/baseline/state-machine/correlation (`test_incident_detection.py`), Command 12 protection/impact/risk/eligibility/explanation (`test_recommendations.py`), Command 13 policy lifecycle/generator/protections/approval/drift/rollback (`test_policies.py`), Command 14 governor precedence/hysteresis/cooldown/budget/drift (`test_governor.py`), and Command 15 comparability/reduction/retention/export (`test_evaluation.py`).
- `backend/tests/api/`: FastAPI endpoint, OpenAPI, Swagger/ReDoc, CORS, telemetry REST API (`test_telemetry_api.py`), waste analysis REST API (`test_analysis_api.py`), pricing/cost/simulation REST API (`test_cost_api.py`), incident/service-health REST API (`test_incident_api.py`), recommendation/policy-handoff REST API (`test_recommendation_api.py`), policy/audit REST API (`test_policy_api.py`), Budget Governor REST API + scheduler (`test_governor_api.py`), and Evaluation REST API (`test_evaluation_api.py`) tests via `TestClient` (93 total backend tests).
- `backend/tests/integration/`: Application lifespan startup/shutdown, multi-instance isolation, logging idempotency, and real file-backed SQLite integration tests.

## 2. Temporary Database Isolation

Tests never write to `data/database/signalsense.db`. Instead, `make_settings` and `test_settings` in `conftest.py` direct `database_url` to Pytest's `tmp_path` directory (`test_signalsense.db`), and `client` runs `with TestClient(app):` so lifespan startup and engine disposal execute cleanly around each test.

## 3. Running Tests & Coverage

**Windows (PowerShell):**

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m pytest -v --cov=app.main --cov=app.core --cov=app.db --cov=app.schemas.common --cov=app.api.dependencies --cov=app.api.v1.router --cov=app.api.v1.endpoints.health --cov-report=term-missing
```

**Linux / macOS:**

```bash
cd backend
./.venv/bin/python -m pytest -v
./.venv/bin/python -m pytest -v --cov=app.main --cov=app.core --cov=app.db --cov=app.schemas.common --cov=app.api.dependencies --cov=app.api.v1.router --cov=app.api.v1.endpoints.health --cov-report=term-missing
```

## 4. Linting & Formatting

```powershell
cd backend
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
```

## 5. Observability Infrastructure Validation & Smoke Testing

- **Static Compose Validation:** `docker compose -f docker-compose.yml config -q`
- **End-to-End OTLP Smoke Test (requires running Docker Desktop & Compose stack):**
  ```powershell
  .\backend\.venv\Scripts\python.exe .\tests\infrastructure\test_observability_smoke.py
  ```
  Emits one metric (`signalsense_infra_smoke_test`), one correlated log record, and one trace span under `service.name=signalsense-infra-smoke-test` via `127.0.0.1:4317`, then polls Prometheus, Loki, and Tempo HTTP APIs.

## 6. Demo Microservice Unit & API Tests

```powershell
.\backend\.venv\Scripts\ruff.exe check --config backend/pyproject.toml demo-services
.\backend\.venv\Scripts\python.exe -m pytest demo-services/tests/test_common_and_services.py -v
```

## 7. Simulator Unit & Runtime Verification

```powershell
.\backend\.venv\Scripts\ruff.exe check --config backend/pyproject.toml simulator
.\backend\.venv\Scripts\python.exe -m pytest simulator/tests -v
```
