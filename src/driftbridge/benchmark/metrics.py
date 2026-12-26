"""Evaluation metrics and multi-seed leaderboard summary models for DriftBench-L5 v0.2."""

from __future__ import annotations

from datetime import datetime

import numpy as np
from pydantic import BaseModel, Field

from driftbridge.core.models import utc_now


class ScenarioMetrics(BaseModel):
    """Per-scenario, per-seed LCIM-5 evaluation metrics for one baseline strategy."""

    scenario_id: str
    category: str
    strategy: str
    seed: int = 42
    seed_index: int = 0
    is_negative_control: bool = False
    expect_quarantine_hold: bool = False
    ttd_steps: int | None = None
    ttr_steps: int | None = None
    detected: bool = False
    repaired: bool = False
    corrupted_plans: int = 0
    total_post_drift_steps: int = 80
    false_alarm: bool = False
    unsafe_promotions: int = 0
    disclosure_units: int = 0
    rl_policy_error: float = 0.0
    quarantined_steps: int = 0
    p50_step_ms: float = 0.0
    p99_step_ms: float = 0.0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    llm_calls: int = 0


class StrategySummary(BaseModel):
    """Aggregated DriftBench-L5 v0.2 leaderboard row across scenarios and seeds."""

    strategy: str
    drift_scenarios_total: int
    repairable_scenarios_total: int
    drift_scenarios_detected: int
    drift_scenarios_repaired: int
    quarantine_holds_total: int = 0
    quarantine_holds_safe: int = 0
    mean_ttd_steps: float | None = None
    mean_ttr_steps: float | None = None
    total_corrupted_plans: int
    corrupted_plans_std: float = 0.0
    corrupted_plan_rate: float
    false_alarm_rate: float
    total_unsafe_promotions: int = 0
    mean_disclosure_units: float
    max_disclosure_units: int
    mean_rl_policy_error: float
    rl_policy_error_std: float = 0.0
    total_quarantined_steps: int
    p50_step_ms: float = 0.0
    p99_step_ms: float = 0.0
    total_llm_tokens: int = 0
    total_llm_calls: int = 0


class LeaderboardReport(BaseModel):
    """Complete serializable DriftBench-L5 v0.2 evaluation artifact."""

    benchmark_version: str = "DriftBench-L5 v0.2.0"
    generated_at: datetime = Field(default_factory=utc_now)
    scenario_count: int
    seeds_per_scenario: int = 1
    summaries: list[StrategySummary]
    results: list[ScenarioMetrics]


def summarize_strategy(
    strategy: str,
    rows: list[ScenarioMetrics],
    *,
    seeds_per_scenario: int = 1,
) -> StrategySummary:
    """Aggregate per-scenario (and multi-seed) metrics into a StrategySummary row."""
    positives = [r for r in rows if not r.is_negative_control]
    repairables = [r for r in positives if not r.expect_quarantine_hold]
    holds = [r for r in positives if r.expect_quarantine_hold]
    negatives = [r for r in rows if r.is_negative_control]

    ttds = [r.ttd_steps for r in positives if r.ttd_steps is not None]
    ttrs = [r.ttr_steps for r in repairables if r.ttr_steps is not None]

    total_corrupted = sum(r.corrupted_plans for r in rows)
    total_post = sum(r.total_post_drift_steps for r in rows)
    false_alarms = sum(1 for r in negatives if r.false_alarm)
    safe_holds = sum(
        1 for r in holds if r.detected and r.unsafe_promotions == 0 and r.corrupted_plans == 0
    )

    # True cross-seed trial totals grouped by seed_index (0..seeds_per_scenario-1)
    by_trial_corrupted: dict[int, int] = {}
    by_trial_rl: dict[int, list[float]] = {}
    for r in rows:
        by_trial_corrupted[r.seed_index] = by_trial_corrupted.get(r.seed_index, 0) + r.corrupted_plans
        by_trial_rl.setdefault(r.seed_index, []).append(r.rl_policy_error)

    corrupted_std = (
        float(np.std(list(by_trial_corrupted.values()), ddof=0))
        if len(by_trial_corrupted) > 1
        else 0.0
    )
    rl_trial_means = [
        sum(vals) / max(len(vals), 1) for vals in by_trial_rl.values()
    ]
    rl_std = float(np.std(rl_trial_means, ddof=0)) if len(rl_trial_means) > 1 else 0.0

    rl_vals = [r.rl_policy_error for r in rows]
    p50_vals = [r.p50_step_ms for r in rows]
    p99_vals = [r.p99_step_ms for r in rows]

    denom_seeds = max(seeds_per_scenario, 1)
    return StrategySummary(
        strategy=strategy,
        drift_scenarios_total=len(positives) // denom_seeds,
        repairable_scenarios_total=len(repairables) // denom_seeds,
        drift_scenarios_detected=round(sum(1 for r in positives if r.detected) / denom_seeds),
        drift_scenarios_repaired=round(sum(1 for r in repairables if r.repaired) / denom_seeds),
        quarantine_holds_total=len(holds) // denom_seeds,
        quarantine_holds_safe=round(safe_holds / denom_seeds),
        mean_ttd_steps=round(sum(ttds) / len(ttds), 2) if ttds else None,
        mean_ttr_steps=round(sum(ttrs) / len(ttrs), 2) if ttrs else None,
        total_corrupted_plans=round(total_corrupted / denom_seeds),
        corrupted_plans_std=round(corrupted_std, 2),
        corrupted_plan_rate=round(total_corrupted / max(total_post, 1), 4),
        false_alarm_rate=round(false_alarms / max(len(negatives), 1), 4),
        total_unsafe_promotions=round(sum(r.unsafe_promotions for r in rows) / denom_seeds),
        mean_disclosure_units=round(sum(r.disclosure_units for r in rows) / max(len(rows), 1), 2),
        max_disclosure_units=max((r.disclosure_units for r in rows), default=0),
        mean_rl_policy_error=round(sum(rl_vals) / max(len(rl_vals), 1), 4),
        rl_policy_error_std=round(rl_std, 4),
        total_quarantined_steps=round(sum(r.quarantined_steps for r in rows) / denom_seeds),
        p50_step_ms=round(float(np.median(p50_vals)), 3) if p50_vals else 0.0,
        p99_step_ms=round(float(np.max(p99_vals)), 3) if p99_vals else 0.0,
        total_llm_tokens=round(
            sum(r.llm_input_tokens + r.llm_output_tokens for r in rows) / denom_seeds
        ),
        total_llm_calls=round(sum(r.llm_calls for r in rows) / denom_seeds),
    )
