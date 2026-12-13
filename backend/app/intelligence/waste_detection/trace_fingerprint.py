"""Deterministic structural trace fingerprinting and completeness verification."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any

_DYNAMIC_SEG_RE = re.compile(r"/(?:user|ord|pay|sess|req|sim|tx)-[A-Za-z0-9_-]+|/[0-9a-fA-F]{8,}")


def normalise_span_name(name: str) -> str:
    """Normalise dynamic path segments in span names while preserving route/operation."""
    cleaned = name.strip()
    if not cleaned:
        return "<unnamed>"
    return _DYNAMIC_SEG_RE.sub("/{id}", cleaned)


def inspect_trace_structure(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute structural fingerprint, completeness, and root/service topology from spans."""
    if not spans:
        return {
            "fingerprint": "empty",
            "is_complete": False,
            "incomplete_reasons": ["Trace contains zero spans."],
            "root_service": "unknown",
            "root_operation": "unknown",
            "services": [],
            "span_count": 0,
        }

    span_by_id: dict[str, dict[str, Any]] = {}
    for sp in spans:
        sid = str(sp.get("span_id") or "")
        if sid:
            span_by_id[sid] = sp

    roots = [sp for sp in spans if not sp.get("parent_span_id")]
    missing_parent_spans = [
        sp
        for sp in spans
        if sp.get("parent_span_id") and str(sp.get("parent_span_id")) not in span_by_id
    ]

    # An entry SPAN_KIND_SERVER span may carry an external caller's parent_span_id
    # (e.g. from W3C traceparent injected by an uninstrumented client/simulator).
    external_server_roots = [
        sp for sp in missing_parent_spans if "SERVER" in str(sp.get("kind") or "").upper()
    ]
    dangling_internal = [
        sp for sp in missing_parent_spans if "SERVER" not in str(sp.get("kind") or "").upper()
    ]

    incomplete_reasons: list[str] = []
    if not roots:
        if len(external_server_roots) == 1 and not dangling_internal:
            roots = external_server_roots
        else:
            incomplete_reasons.append(
                "Missing root span (no root or single external-parent SERVER entry span)."
            )
    if dangling_internal:
        incomplete_reasons.append(
            f"{len(dangling_internal)} internal span(s) reference missing parent_span_id."
        )

    is_complete = len(incomplete_reasons) == 0

    # Pick deterministic root for identity
    if roots:
        roots_sorted = sorted(
            roots,
            key=lambda s: (
                str(s.get("service_name") or ""),
                normalise_span_name(str(s.get("name") or "")),
            ),
        )
        root = roots_sorted[0]
        root_service = str(root.get("service_name") or "unknown")
        root_operation = normalise_span_name(str(root.get("name") or "unknown"))
    else:
        root_service = "unknown"
        root_operation = "unknown"

    # Build order-independent multiset of (service, span_name, kind, parent_service:parent_name)
    edges: Counter[tuple[str, str, str, str]] = Counter()
    services: set[str] = set()
    for sp in spans:
        svc = str(sp.get("service_name") or "unknown")
        services.add(svc)
        sname = normalise_span_name(str(sp.get("name") or ""))
        kind = str(sp.get("kind") or "SPAN_KIND_UNSPECIFIED")
        pid = sp.get("parent_span_id")
        if pid and str(pid) in span_by_id:
            psp = span_by_id[str(pid)]
            p_label = (
                f"{psp.get('service_name', 'unknown')}:"
                f"{normalise_span_name(str(psp.get('name') or ''))}"
            )
        elif not pid:
            p_label = "<ROOT>"
        else:
            p_label = "<MISSING_PARENT>"
        edges[(svc, sname, kind, p_label)] += 1

    canonical_edges = [
        {"edge": list(edge), "count": count}
        for edge, count in sorted(edges.items(), key=lambda kv: kv[0])
    ]
    fp_payload = json.dumps(canonical_edges, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(fp_payload.encode("utf-8")).hexdigest()[:16]

    return {
        "fingerprint": fingerprint,
        "is_complete": is_complete,
        "incomplete_reasons": incomplete_reasons,
        "root_service": root_service,
        "root_operation": root_operation,
        "services": sorted(services),
        "span_count": len(spans),
    }
