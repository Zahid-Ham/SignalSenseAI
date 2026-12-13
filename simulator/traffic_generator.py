"""Deterministic workload planner and bounded open-loop async traffic generator."""

import asyncio
import hashlib
import json
import random
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from simulator.ground_truth import GroundTruthWriter, classify_outcome
from simulator.incident_injector import (
    inject_directives_into_payload,
    resolve_noise_mode,
    select_fault_directive,
)
from simulator.models import PlannedRequest, RequestMix, RequestRecord, ScenarioConfig


def generate_w3c_trace_context(run_id: str, sequence_number: int) -> tuple[str, str, str]:
    """Generate a unique valid W3C trace_id, span_id, and traceparent header."""
    digest = hashlib.sha256(f"{run_id}:{sequence_number}".encode()).hexdigest()
    trace_id = digest[:32]
    span_id = digest[32:48]
    if int(trace_id, 16) == 0:
        trace_id = "1" + trace_id[1:]
    if int(span_id, 16) == 0:
        span_id = "1" + span_id[1:]
    return trace_id, span_id, f"00-{trace_id}-{span_id}-01"


def _pick_endpoint(mix: RequestMix, draw: float) -> str:
    total = mix.checkout_weight + mix.user_lookup_weight + mix.order_create_weight
    threshold = draw * total
    if threshold < mix.checkout_weight:
        return "/api/v1/checkout"
    if threshold < mix.checkout_weight + mix.user_lookup_weight:
        return "/api/v1/users/{user_id}"
    return "/api/v1/orders"


def build_workload_plan(scenario: ScenarioConfig) -> tuple[list[PlannedRequest], str]:
    """Build a deterministic request plan and canonical SHA-256 fingerprint."""
    rng = random.Random(scenario.seed)
    plan: list[PlannedRequest] = []
    phase_start_offset = 0.0
    seq = 0

    for phase in scenario.phases:
        count = max(1, round(phase.duration_seconds * phase.target_rps))
        interval = phase.duration_seconds / count
        mix = phase.request_mix or scenario.request_mix
        noise_mode = resolve_noise_mode(phase)

        for idx in range(count):
            if len(plan) >= scenario.max_total_requests:
                break
            user_id = rng.choice(scenario.user_ids)
            item = rng.choice(scenario.order_items)
            endpoint_tpl = _pick_endpoint(mix, rng.random())
            fault_mode, latency_ms = select_fault_directive(phase, rng.random())
            corr_id = f"sim-{scenario.seed}-{seq:05d}"
            planned_offset = round(phase_start_offset + idx * interval, 4)

            if endpoint_tpl == "/api/v1/users/{user_id}":
                method = "GET"
                endpoint = f"/api/v1/users/{user_id}"
                payload = None
                effective_fault = "none"
                effective_latency = 0
                effective_noise = "none"
            else:
                method = "POST"
                endpoint = endpoint_tpl
                base_payload: dict[str, Any] = {
                    "user_id": user_id,
                    "items": [item.model_dump(mode="json")],
                    "currency": "USD",
                    "payment_method": "synthetic_card",
                }
                payload = inject_directives_into_payload(
                    base_payload,
                    fault_mode=fault_mode,
                    latency_ms=latency_ms,
                    noise_mode=noise_mode,
                )
                effective_fault = fault_mode
                effective_latency = latency_ms
                effective_noise = noise_mode

            plan.append(
                PlannedRequest(
                    sequence_number=seq,
                    phase_name=phase.name,
                    planned_offset_s=planned_offset,
                    method=method,
                    endpoint=endpoint,
                    payload=payload,
                    correlation_id=corr_id,
                    intended_fault_mode=effective_fault,
                    intended_latency_ms=effective_latency,
                    intended_noise_mode=effective_noise,
                )
            )
            seq += 1

        phase_start_offset += phase.duration_seconds
        if len(plan) >= scenario.max_total_requests:
            break

    serialised = json.dumps(
        [p.model_dump(mode="json") for p in plan], sort_keys=True, separators=(",", ":")
    )
    fingerprint = hashlib.sha256(serialised.encode("utf-8")).hexdigest()
    return plan, fingerprint


async def execute_workload_plan(
    *,
    run_id: str,
    scenario: ScenarioConfig,
    planned_requests: list[PlannedRequest],
    workload_plan_fingerprint: str,
    writer: GroundTruthWriter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    stop_event: asyncio.Event | None = None,
    progress_callback: Any | None = None,
) -> tuple[list[RequestRecord], int, bool]:
    """Execute a planned workload asynchronously with bounded concurrency and open-loop timing."""
    semaphore = asyncio.Semaphore(scenario.max_concurrency)
    max_pending = scenario.max_concurrency * 2
    records_by_seq: dict[int, RequestRecord] = {}
    in_flight: set[asyncio.Task[None]] = set()
    active_count = 0
    max_observed_concurrency = 0
    interrupted = False

    client_kwargs: dict[str, Any] = {
        "base_url": scenario.target_url,
        "timeout": scenario.request_timeout_seconds,
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    run_start_mono = time.monotonic()
    last_progress_mono = run_start_mono
    last_phase = ""

    async def _run_one(req: PlannedRequest, trace_id: str, traceparent: str) -> None:
        nonlocal active_count, max_observed_concurrency
        async with semaphore:
            active_count += 1
            if active_count > max_observed_concurrency:
                max_observed_concurrency = active_count
            start_mono = time.monotonic()
            start_utc = datetime.now(UTC)
            scheduling_delay_ms = round(
                max(0.0, (start_mono - run_start_mono - req.planned_offset_s) * 1000.0), 2
            )
            status_code: int | None = None
            app_outcome: str | None = None
            error_cat: str | None = None
            headers = {"X-Request-ID": req.correlation_id, "traceparent": traceparent}

            try:
                if req.method == "GET":
                    resp = await client.get(req.endpoint, headers=headers)
                else:
                    resp = await client.post(req.endpoint, json=req.payload, headers=headers)
                status_code = resp.status_code
                try:
                    body = resp.json()
                    if isinstance(body, dict):
                        app_outcome = str(body.get("status") or body.get("detail") or "ok")
                except ValueError:
                    app_outcome = None
            except httpx.TimeoutException:
                error_cat = "timeout"
            except httpx.RequestError as exc:
                error_cat = type(exc).__name__
            finally:
                active_count -= 1

            end_utc = datetime.now(UTC)
            duration_ms = round((time.monotonic() - start_mono) * 1000.0, 2)
            cat, is_tech, is_decl, is_to = classify_outcome(
                executed=True, status_code=status_code, error_category=error_cat
            )
            record = RequestRecord(
                run_id=run_id,
                scenario_name=scenario.name,
                scenario_version=scenario.version,
                seed=scenario.seed,
                workload_plan_fingerprint=workload_plan_fingerprint,
                sequence_number=req.sequence_number,
                phase_name=req.phase_name,
                correlation_id=req.correlation_id,
                planned_offset_s=req.planned_offset_s,
                actual_start_utc=start_utc,
                actual_end_utc=end_utc,
                method=req.method,
                endpoint=req.endpoint,
                intended_fault_mode=req.intended_fault_mode,
                intended_latency_ms=req.intended_latency_ms,
                intended_noise_mode=req.intended_noise_mode,
                executed=True,
                status_code=status_code,
                application_outcome=app_outcome,
                outcome_category=cat,
                duration_ms=duration_ms,
                scheduling_delay_ms=scheduling_delay_ms,
                is_technical_failure=is_tech,
                is_business_decline=is_decl,
                is_timeout=is_to,
                trace_id=trace_id,
                error_category=error_cat,
            )
            records_by_seq[req.sequence_number] = record
            if writer is not None:
                writer.append_record(record)

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            for req in planned_requests:
                if stop_event is not None and stop_event.is_set():
                    interrupted = True
                    break

                target_mono = run_start_mono + req.planned_offset_s
                wait_s = target_mono - time.monotonic()
                if wait_s > 0:
                    await asyncio.sleep(wait_s)

                if stop_event is not None and stop_event.is_set():
                    interrupted = True
                    break

                # Clean up finished tasks before saturation check
                done_tasks = {t for t in in_flight if t.done()}
                in_flight -= done_tasks

                if len(in_flight) >= max_pending:
                    cat, is_tech, is_decl, is_to = classify_outcome(
                        executed=False, status_code=None, error_category=None
                    )
                    skipped_rec = RequestRecord(
                        run_id=run_id,
                        scenario_name=scenario.name,
                        scenario_version=scenario.version,
                        seed=scenario.seed,
                        workload_plan_fingerprint=workload_plan_fingerprint,
                        sequence_number=req.sequence_number,
                        phase_name=req.phase_name,
                        correlation_id=req.correlation_id,
                        planned_offset_s=req.planned_offset_s,
                        method=req.method,
                        endpoint=req.endpoint,
                        intended_fault_mode=req.intended_fault_mode,
                        intended_latency_ms=req.intended_latency_ms,
                        intended_noise_mode=req.intended_noise_mode,
                        executed=False,
                        outcome_category=cat,
                        is_technical_failure=is_tech,
                        is_business_decline=is_decl,
                        is_timeout=is_to,
                        error_category="saturation_skipped",
                    )
                    records_by_seq[req.sequence_number] = skipped_rec
                    if writer is not None:
                        writer.append_record(skipped_rec)
                    continue

                trace_id, _, traceparent = generate_w3c_trace_context(run_id, req.sequence_number)
                task = asyncio.create_task(_run_one(req, trace_id, traceparent))
                in_flight.add(task)

                now_mono = time.monotonic()
                if progress_callback and (
                    req.phase_name != last_phase or now_mono - last_progress_mono >= 5.0
                ):
                    last_phase = req.phase_name
                    last_progress_mono = now_mono
                    elapsed = max(0.001, now_mono - run_start_mono)
                    done_recs = list(records_by_seq.values())
                    progress_callback(
                        scenario=scenario.name,
                        phase=req.phase_name,
                        elapsed_s=elapsed,
                        executed=sum(1 for r in done_recs if r.executed),
                        success=sum(1 for r in done_recs if r.outcome_category == "success"),
                        tech_failures=sum(1 for r in done_recs if r.is_technical_failure),
                        declines=sum(1 for r in done_recs if r.is_business_decline),
                    )
        except (asyncio.CancelledError, KeyboardInterrupt):
            interrupted = True
        finally:
            if in_flight:
                _, pending = await asyncio.wait(in_flight, timeout=3.0)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

    ordered_records = [records_by_seq[k] for k in sorted(records_by_seq.keys())]
    return ordered_records, max_observed_concurrency, interrupted
