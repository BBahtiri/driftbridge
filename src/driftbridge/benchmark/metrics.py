"""Evaluation metrics and leaderboard summary models for DriftBench-L5."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from driftbridge.core.models import utc_now


class ScenarioMetrics(BaseModel):
    """Per-scenario LCIM-5 evaluation metrics for one baseline strategy."""

    scenario_id: str
    category: str
    strategy: str
    is_negative_control: bool = False
    ttd_steps: int | None = None
    ttr_steps: int | None = None
    detected: bool = False
    repaired: bool = False
    corrupted_plans: int = 0
    total_post_drift_steps: int = 80
    false_alarm: bool = False
    disclosure_units: int = 0
    rl_policy_error: float = 0.0
    quarantined_steps: int = 0


class StrategySummary(BaseModel):
    """Aggregated DriftBench-L5 leaderboard row for a strategy across all 14 scenarios."""

    strategy: str
    drift_scenarios_total: int
    drift_scenarios_detected: int
    drift_scenarios_repaired: int
    mean_ttd_steps: float | None = None
    mean_ttr_steps: float | None = None
    total_corrupted_plans: int
    corrupted_plan_rate: float
    false_alarm_rate: float
    mean_disclosure_units: float
    max_disclosure_units: int
    mean_rl_policy_error: float
    total_quarantined_steps: int


class LeaderboardReport(BaseModel):
    """Complete serializable DriftBench-L5 evaluation artifact."""

    benchmark_version: str = "DriftBench-L5 v0.1.0"
    generated_at: datetime = Field(default_factory=utc_now)
    scenario_count: int
    summaries: list[StrategySummary]
    results: list[ScenarioMetrics]


def summarize_strategy(strategy: str, rows: list[ScenarioMetrics]) -> StrategySummary:
    """Aggregate per-scenario metrics into a StrategySummary row."""
    positives = [r for r in rows if not r.is_negative_control]
    negatives = [r for r in rows if r.is_negative_control]

    ttds = [r.ttd_steps for r in positives if r.ttd_steps is not None]
    ttrs = [r.ttr_steps for r in positives if r.ttr_steps is not None]

    total_corrupted = sum(r.corrupted_plans for r in rows)
    total_post = sum(r.total_post_drift_steps for r in rows)
    false_alarms = sum(1 for r in negatives if r.false_alarm)

    return StrategySummary(
        strategy=strategy,
        drift_scenarios_total=len(positives),
        drift_scenarios_detected=sum(1 for r in positives if r.detected),
        drift_scenarios_repaired=sum(1 for r in positives if r.repaired),
        mean_ttd_steps=round(sum(ttds) / len(ttds), 2) if ttds else None,
        mean_ttr_steps=round(sum(ttrs) / len(ttrs), 2) if ttrs else None,
        total_corrupted_plans=total_corrupted,
        corrupted_plan_rate=round(total_corrupted / max(total_post, 1), 4),
        false_alarm_rate=round(false_alarms / max(len(negatives), 1), 4),
        mean_disclosure_units=round(sum(r.disclosure_units for r in rows) / max(len(rows), 1), 2),
        max_disclosure_units=max((r.disclosure_units for r in rows), default=0),
        mean_rl_policy_error=round(sum(r.rl_policy_error for r in rows) / max(len(rows), 1), 4),
        total_quarantined_steps=sum(r.quarantined_steps for r in rows),
    )
