# SignalSense AI — Deterministic Traffic Simulator & Incident Injector

Lightweight, reproducible Python workload generator targeting the local API Gateway (`http://127.0.0.1:8001`).

## Architecture
- `config.py`: Local-only target URL validation (`127.0.0.1`/`localhost`, ports `8001`–`8004`), safe output path anchoring, and workstation safety limits (`max_concurrency <= 10` default / `50` hard cap, `max_rps <= 10` default / `50` hard cap, `max_duration_seconds <= 300`, `max_total_requests <= 3000`, `max_latency_ms <= 5000`).
- `models.py` & `scenario_loader.py`: Validated Pydantic scenario schemas, CLI overrides, and canonical SHA-256 `config_fingerprint`.
- `incident_injector.py`: Translates phase fault/noise settings into allowlisted request directives (`fault_mode`, `latency_ms`, `noise_mode`).
- `traffic_generator.py`: Seeded `random.Random(seed)` workload planner (`workload_plan_fingerprint`), per-run W3C `traceparent` generator, and bounded open-loop `httpx.AsyncClient` scheduler (`follow_redirects=False`).
- `ground_truth.py`: Independent JSONL (`requests.jsonl`), summary (`summary.json`), CSV (`requests.csv`), and manifest (`manifest.json`) writer under `data/ground-truth/<run-id>/`.
- `workload_runner.py` & `cli.py`: Preflight health check, execution lifecycle, and `Ctrl+C` graceful cancellation.

## Scenarios
- `normal_traffic`, `flash_sale`, `payment_failure`, `latency_spike`, `high_cardinality`, `log_overload`, `combined_incident`.

## CLI Usage (Windows PowerShell)

```powershell
.\backend\.venv\Scripts\python.exe -m simulator list-scenarios
.\backend\.venv\Scripts\python.exe -m simulator validate --scenario normal_traffic
.\backend\.venv\Scripts\python.exe -m simulator plan --scenario normal_traffic --seed 42
.\backend\.venv\Scripts\python.exe -m simulator run --scenario normal_traffic --seed 42 --dry-run
.\backend\.venv\Scripts\python.exe -m simulator run --scenario payment_failure --seed 42
```

## Cancellation & Recovery
Press `Ctrl+C` during `run` to stop scheduling new requests, allow up to 3s for in-flight requests, flush `requests.jsonl`, and mark `summary.json` / `manifest.json` as `interrupted`. Forced process termination (`SIGKILL`) may leave `manifest.json` in `running` state; re-run with a new run ID (existing run directories are never overwritten).
