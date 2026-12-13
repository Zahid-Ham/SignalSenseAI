# Telemetry Policy Management & Safe Configuration Control

> **Scope Note (Command 13):** Telemetry policy conversion, layered validation, official Collector validation, non-mutating dry-run, hash-bound human approval, restricted host-side deployment, automatic/manual rollback, drift detection, and append-only audit history are implemented. Automatic incident-aware policy switching is reserved for Command 14.

## 1. Policy Lifecycle

- **Validated State Machine (`policy_state_machine.py`):**
  - `draft` → `validated` / `validation_failed` / `rejected` / `archived`
  - `validated` → `approved` / `validation_failed` / `rejected` / `archived`
  - `approved` → `applying` / `superseded` / `rejected` / `archived`
  - `applying` → `applied` / `deployment_failed` / `rollback_pending` / `rolled_back`
  - `applied` → `rollback_pending` / `rolled_back` / `superseded` / `archived`
  - `deployment_failed` → `rollback_pending` / `rolled_back` / `rollback_failed` / `approved` / `archived`
- **Immutability:** Approved, applying, applied, and superseded versions are immutable; configuration changes require creating a new policy version (`POST /api/v1/policies/{id}/versions`).

## 2. Supported vs. Unsupported Actions

- **Supported Collector Policies:**
  - `baseline_preservation`: Preserves baseline pipeline untouched.
  - `repetitive_log_filter`: `filter/signalsense_noise_logs` (`error_mode: ignore`) dropping 100% of positively identified synthetic INFO logs (`severity_number <= 9`, `attributes["noise_type"] == "repetitive_log"`, `attributes["outcome"] == "routine_ok"`, `IsMatch(body, "^demo_noise_repetitive_log\\b")`) for the target service.
  - `healthy_trace_tail_sampling` / `error_trace_preservation` / `slow_trace_preservation` / `combined_log_and_trace`: Whole-trace `tail_sampling` (`decision_wait: 10s`, `batch` placed after `tail_sampling`) preserving `ERROR` status, `fault.mode`, business-decline outcomes, slow traces (`>= 500 ms`), and non-target services, while probabilistically sampling only target healthy traces.
- **Unsupported / Non-Deployable via Collector:**
  - Metric cardinality recommendations requiring source-code changes (`remove_or_bound_high_cardinality_label`, `manual_instrumentation_review`), arbitrary metric label deletion, protected recommendations (`no_action_protected`), and Prometheus/Loki/Tempo retention changes.

## 3. Diagnostic Protection & Official Collector Validation

- **Metric Protection:** `metrics` pipeline (`demo_http_requests_total`, `demo_http_technical_errors_total`, histograms with `le`, `otelcol_*`) is never filtered or sampled.
- **Official Validation:** `SubprocessCollectorValidator` and `scripts/validate_config.py` execute `docker run --rm --read-only --network none -v <file>:/etc/otelcol-contrib/config.yaml:ro otel/opentelemetry-collector-contrib:0.159.0 validate --config=/etc/otelcol-contrib/config.yaml`.

## 4. Restricted Deployment, Activation, Rollback & Drift Detection

- **No Unrestricted Docker Access:** FastAPI never mounts the Docker socket and never executes `shell=True`. `POST /api/v1/policies/{id}/apply` validates preflight (hash-bound approval, no drift, fresh healthy telemetry, no active incidents, file lock free), stages the candidate under `infrastructure/otel-collector/generated/staged/`, creates a verified backup under `generated/backups/`, and returns `status: "pending_operator"` with:
  ```powershell
  .\backend\.venv\Scripts\python.exe scripts/apply_policy.py --deployment-id <deployment_id>
  ```
- **Activation & Restart Behaviour:** OpenTelemetry Collector Contrib `0.159.0` does not hot-reload `/etc/otelcol-contrib/config.yaml`; `scripts/apply_policy.py` recreates `otel-collector` via `docker compose up -d --force-recreate --no-deps otel-collector`, verifies Collector health, Prometheus targets, and OTLP smoke telemetry, and automatically rolls back if any check fails. Brief in-flight buffering loss may occur during container recreation.
- **Manual Rollback:** `POST /api/v1/policies/{id}/rollback` and `scripts/rollback_policy.py --deployment-id <id>` (or `--to-baseline`) restore diagnostic visibility and are **never blocked** by an active application incident.
- **Drift Detection (`config_registry.py`):** Compares SHA-256 of host `infrastructure/otel-collector/config.yaml` against expected active/baseline hash (`in_sync`, `drift_detected`, `verification_pending`, `runtime_unknown`).

## 5. Governor Integration & Standing Authorisations (Command 14)

- `GET /api/v1/policies/configuration/status` exposes `GovernorPolicyContract` for the Budget Governor.
- **Standing Authorisations (`POST /api/v1/governor/profiles/authorise`):** Binds operator authorisation to immutable profile IDs (`baseline`, `healthy`, `incident`, `recovery`, `unknown_health`), exact policy versions, and SHA-256 config hashes with explicit expiration.
- **Restricted Automatic Execution:** Automation is disabled by default (`control_mode="disabled"`, `governor_scheduler_enabled=false`). When enabled in `automatic` mode, `GovernorService` either delegates to a restricted host-side `RestrictedScriptTransitionExecutor` (invoking `scripts/apply_policy.py` / `scripts/rollback_policy.py` with allowlisted `--deployment-id` args) or leaves transitions in `pending_execution` when no execution worker is attached.

## 6. Verified Live Results (Command 13.1)

- **Log Filter:** `100.00%` reduction of matching synthetic noise logs (`100 -> 0`) with `114/114` protected logs, operational metrics, and traces preserved; rollback verified in `1.689s`.
- **Tail Sampling:** `slow` (`7/7`), `payment_decline` (`1/1`), and `unknown_probe` (`1/1`) preserved at `100.0%`; `preserve_unknown_classifications` (`attributes["fault.mode"] == nil`) also retains `68/68` multi-span healthy traces because child HTTP spans do not carry `fault.mode`.
- **Combined Policy:** Executed cleanly (`noise_logs=0`, `protected_logs=102`) and rolled back to exact baseline `0ef2a2cbcffcedc283e13ce639ad2aafb647f64bd6124912e6797f47796b0ba4`.
