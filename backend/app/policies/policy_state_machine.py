"""Validated policy lifecycle state machine (Command 13)."""

from __future__ import annotations

from app.policies.models import PolicyLifecycleStatus

ALLOWED_POLICY_TRANSITIONS: dict[PolicyLifecycleStatus, frozenset[PolicyLifecycleStatus]] = {
    "draft": frozenset({"validated", "validation_failed", "rejected", "archived"}),
    "validation_failed": frozenset({"draft", "validated", "rejected", "archived"}),
    "validated": frozenset({"approved", "validated", "validation_failed", "rejected", "archived"}),
    "approved": frozenset(
        {"applying", "superseded", "rejected", "archived", "validated", "validation_failed"}
    ),
    "applying": frozenset({"applied", "deployment_failed", "rollback_pending", "rolled_back"}),
    "applied": frozenset({"rollback_pending", "rolled_back", "superseded", "archived"}),
    "deployment_failed": frozenset(
        {"rollback_pending", "rolled_back", "rollback_failed", "approved", "archived"}
    ),
    "rollback_pending": frozenset({"rolled_back", "rollback_failed"}),
    "rolled_back": frozenset({"approved", "superseded", "archived"}),
    "rollback_failed": frozenset({"rollback_pending", "rolled_back", "archived"}),
    "superseded": frozenset({"archived"}),
    "rejected": frozenset({"archived"}),
    "archived": frozenset(),
}

IMMUTABLE_PARAMETER_STATUSES: frozenset[PolicyLifecycleStatus] = frozenset(
    {"approved", "applying", "applied", "superseded"}
)


def validate_policy_transition(
    current: PolicyLifecycleStatus,
    target: PolicyLifecycleStatus,
) -> None:
    """Raise ValueError if transitioning from current to target is not permitted."""
    if current == target:
        return
    allowed = ALLOWED_POLICY_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise ValueError(f"Invalid policy transition: {current!r} -> {target!r}.")


def is_immutable_status(status: PolicyLifecycleStatus) -> bool:
    """Return True if policy configuration parameters are immutable in this state."""
    return status in IMMUTABLE_PARAMETER_STATUSES
