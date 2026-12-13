# Demo Guide — Reproducible Incident & Recovery Demonstration

1. Ensure the 9-container stack is running (`.\scripts\start-demo.ps1`).
2. Start the FastAPI backend (`cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`).
3. Run a healthy baseline and evaluate:
   ```powershell
   .\backend\.venv\Scripts\python.exe -m simulator run --scenario normal_traffic --duration 10 --seed 301
   ```
4. Inject a payment failure or latency spike and evaluate (`POST /api/v1/incidents/evaluate`), then inspect `GET /api/v1/incidents/active` and `GET /api/v1/services/health`.
5. Run healthy `normal_traffic` again and evaluate after the observation window rolls over to observe `recovering` → `resolved` lifecycle transitions in `GET /api/v1/incidents/{incident_id}/timeline`.
6. Generate recommendations (`POST /api/v1/recommendations/generate`), re-evaluate an eligible recommendation during an active incident (`POST /api/v1/recommendations/{id}/reevaluate`) to observe `eligible_for_review` → `blocked_active_incident`, and re-evaluate after recovery to observe restoration to `eligible_for_review`.
7. Create a policy draft from the eligible synthetic noise-log recommendation (`POST /api/v1/policies`), run `POST /api/v1/policies/{id}/dry-run` and `GET /api/v1/policies/{id}/diff`, approve (`POST /api/v1/policies/{id}/approve`), and stage (`POST /api/v1/policies/{id}/apply`) for restricted operator execution via `scripts/apply_policy.py` and rollback via `scripts/rollback_policy.py`.
8. Authorise standing `healthy` and `incident` profiles (`POST /api/v1/governor/profiles/authorise`), enable the Budget Governor (`POST /api/v1/governor/enable`), and evaluate across healthy → `payment_failure` incident → `normal_traffic` recovery → reoptimisation (`POST /api/v1/governor/evaluate`), then disable and restore baseline.
9. Run a reproducible CLI evaluation (`.\backend\.venv\Scripts\python.exe scripts/run_evaluation.py --scenario log_overload --seed 1501`) and inspect persisted comparisons and exports via `GET /api/v1/evaluations` and `GET /api/v1/evaluations/{id}/export?fmt=markdown`.
