# SignalSense AI — Instrumented Demo Microservices

Four independent, OpenTelemetry-instrumented FastAPI microservices simulating an e-commerce checkout flow (`api-gateway` -> `user-service` -> `order-service` -> `payment-service`).

- **Ports (localhost-bound):** `8001` (`api-gateway`), `8002` (`order-service`), `8003` (`payment-service`), `8004` (`user-service`).
- **Fault controls (local-only, bounded):** `fault_mode` (`none`, `technical_error`, `payment_decline`, `slow`, `timeout_simulation`), `latency_ms` (capped at `5000`), `noise_mode` (`none`, `high_cardinality`, `repetitive_logs`, `all`).
- **Synthetic data only:** Deterministic users (`user-101`..`user-104`), in-memory bounded order store (`MAX_IN_MEMORY_ORDERS=1000`, resets on restart), and synthetic payments.
