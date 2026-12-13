"""Adaptive sampling evaluation engine (Command 14)."""

from __future__ import annotations

from pydantic import BaseModel

from app.intelligence.adaptive_sampling.sampling_profiles import SamplingProfileSpec


class AdaptiveSamplingAssessment(BaseModel):
    """Result of evaluating whether adaptive trace sampling is safe and effective."""

    trace_sampling_supported: bool
    recommended_healthy_trace_pct: float
    reason: str
    blocker: str | None = None


class AdaptiveSamplingEngine:
    """Evaluates trace sampling eligibility conservatively against diagnostic protections."""

    def assess(
        self,
        *,
        health_state: str,
        profile: SamplingProfileSpec,
    ) -> AdaptiveSamplingAssessment:
        if not profile.trace_sampling_enabled:
            return AdaptiveSamplingAssessment(
                trace_sampling_supported=False,
                recommended_healthy_trace_pct=100.0,
                reason="Trace tail sampling is kept non-deployable; preserving 100% of traces.",
                blocker=profile.trace_sampling_blocker,
            )
        if health_state != "healthy":
            return AdaptiveSamplingAssessment(
                trace_sampling_supported=True,
                recommended_healthy_trace_pct=100.0,
                reason=f"Service health is {health_state!r}; preserving 100% of traces.",
            )
        return AdaptiveSamplingAssessment(
            trace_sampling_supported=True,
            recommended_healthy_trace_pct=25.0,
            reason="Healthy state verified.",
        )
