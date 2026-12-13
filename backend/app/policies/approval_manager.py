"""Explicit human approval binding and verification (Command 13)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.policies.models import ApprovalBinding, PolicySpec, ValidationResult


def create_approval_binding(
    *,
    policy: PolicySpec,
    validation: ValidationResult,
    validation_id: str,
    approved_by: str,
    approval_reason: str,
    approval_ttl_hours: int = 24,
) -> ApprovalBinding:
    """Bind human approval to the exact immutable policy version and candidate hash."""
    if policy.status != "validated":
        raise ValueError(
            f"Policy must be in 'validated' state before approval (current={policy.status!r})."
        )
    if validation.status != "passed":
        raise ValueError("Cannot approve a policy whose latest validation failed.")
    if policy.risk_assessment in {"unacceptable", "unknown"}:
        raise ValueError(
            f"Hard protection prevents approving policy with risk={policy.risk_assessment!r}."
        )
    now = datetime.now(UTC)
    exp = (
        validation.expires_at.replace(tzinfo=UTC)
        if validation.expires_at.tzinfo is None
        else validation.expires_at.astimezone(UTC)
    )
    if now > exp:
        raise ValueError("Validation has expired; revalidate the policy before approving.")
    if not validation.candidate_config_hash or not validation.baseline_config_hash:
        raise ValueError("Validation missing candidate or baseline configuration hash.")
    if policy.config_hash and policy.config_hash != validation.candidate_config_hash:
        raise ValueError(
            "Candidate configuration hash changed since validation; revalidation required."
        )

    actor = approved_by.strip()
    reason = approval_reason.strip()
    if not actor or len(actor) < 2:
        raise ValueError("approved_by must identify the local operator or reviewer.")
    if not reason or len(reason) < 5:
        raise ValueError("approval_reason must be at least 5 characters.")

    return ApprovalBinding(
        approval_id=str(uuid.uuid4()),
        policy_id=policy.policy_id,
        policy_version=policy.version,
        candidate_config_hash=validation.candidate_config_hash,
        baseline_config_hash=validation.baseline_config_hash,
        validation_id=validation_id,
        approved_by=actor,
        approval_reason=reason,
        approved_at=now,
        expires_at=now + timedelta(hours=approval_ttl_hours),
    )


def verify_approval_binding(
    *,
    policy: PolicySpec,
    approval: ApprovalBinding | None,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Verify approval exists, matches exact version/hash, and is unexpired."""
    if approval is None:
        return False, "No approval record bound to this policy version."
    if approval.policy_id != policy.policy_id or approval.policy_version != policy.version:
        return False, "Approval does not match policy ID or immutable version."
    if not policy.config_hash or approval.candidate_config_hash != policy.config_hash:
        return False, "Approval candidate hash does not match current policy configuration hash."
    if policy.baseline_config_hash and approval.baseline_config_hash != policy.baseline_config_hash:
        return False, "Approval baseline hash does not match current baseline configuration hash."
    check_now = now or datetime.now(UTC)
    exp = (
        approval.expires_at.replace(tzinfo=UTC)
        if approval.expires_at.tzinfo is None
        else approval.expires_at.astimezone(UTC)
    )
    if check_now > exp:
        return False, "Policy approval has expired; revalidation and re-approval required."
    return True, "Approval binding verified."
