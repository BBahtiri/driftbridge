"""DriftBench-L5 v0.2 multi-seed orchestrator and Rich/Markdown leaderboard renderer."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rich.table import Table

from driftbridge.benchmark.baselines import BASELINE_RUNNERS
from driftbridge.benchmark.federation import generate_scenario_trace
from driftbridge.benchmark.metrics import (
    LeaderboardReport,
    ScenarioMetrics,
    StrategySummary,
    summarize_strategy,
)
from driftbridge.benchmark.scenarios import ALL_SCENARIOS, DriftScenario


class DriftBenchRunner:
    """Executes DriftBench-L5 v0.2 scenarios across seeds and comparative baselines (offline & live LLM)."""

    def __init__(
        self,
        scenarios: list[DriftScenario] | None = None,
        extra_runners: dict[str, Callable[..., ScenarioMetrics]] | None = None,
    ) -> None:
        self._scenarios = scenarios if scenarios is not None else list(ALL_SCENARIOS)
        self._runners: dict[str, Callable[..., ScenarioMetrics]] = dict(BASELINE_RUNNERS)
        if extra_runners:
            self._runners.update(extra_runners)

    def run_all(
        self,
        strategies: list[str] | None = None,
        *,
        seeds: int = 1,
    ) -> LeaderboardReport:
        if seeds < 1:
            raise ValueError("seeds must be >= 1.")
        selected = strategies or list(self._runners.keys())
        all_results: list[ScenarioMetrics] = []
        by_strategy: dict[str, list[ScenarioMetrics]] = {s: [] for s in selected}

        for scenario in self._scenarios:
            for seed_offset in range(seeds):
                used_seed = scenario.seed + seed_offset * 1000
                trace = generate_scenario_trace(scenario, seed_override=used_seed)
                for strategy in selected:
                    runner_fn: Any = self._runners[strategy]
                    metrics = runner_fn(scenario, trace=trace, seed=used_seed)
                    metrics = metrics.model_copy(update={"seed_index": seed_offset})
                    all_results.append(metrics)
                    by_strategy[strategy].append(metrics)

        summaries: list[StrategySummary] = [
            summarize_strategy(strategy, by_strategy[strategy], seeds_per_scenario=seeds)
            for strategy in selected
        ]
        return LeaderboardReport(
            scenario_count=len(self._scenarios),
            seeds_per_scenario=seeds,
            summaries=summaries,
            results=all_results,
        )

    def render_rich_table(self, report: LeaderboardReport) -> Table:
        table = Table(
            title=(
                f"{report.benchmark_version} — Comparative Leaderboard "
                f"({report.scenario_count} Scenarios × {report.seeds_per_scenario} Seed(s))"
            )
        )
        table.add_column("Strategy", style="bold")
        table.add_column("Detected", justify="right")
        table.add_column("Repaired", justify="right")
        table.add_column("Safe Holds", justify="right")
        table.add_column("Mean TTD", justify="right")
        table.add_column("Mean TTR", justify="right")
        table.add_column("Corrupted Plans", justify="right")
        table.add_column("False Alarm", justify="right")
        table.add_column("Unsafe Promo", justify="right")
        table.add_column("Max Discl", justify="right")
        table.add_column("p99 ms", justify="right")
        table.add_column("RL Err", justify="right")
        table.add_column("LLM Tokens", justify="right")

        for s in report.summaries:
            std_str = f" ±{s.corrupted_plans_std:.1f}" if report.seeds_per_scenario > 1 else ""
            table.add_row(
                s.strategy,
                f"{s.drift_scenarios_detected}/{s.drift_scenarios_total}",
                f"{s.drift_scenarios_repaired}/{s.repairable_scenarios_total}",
                f"{s.quarantine_holds_safe}/{s.quarantine_holds_total}",
                f"{s.mean_ttd_steps:.2f}" if s.mean_ttd_steps is not None else "—",
                f"{s.mean_ttr_steps:.2f}" if s.mean_ttr_steps is not None else "—",
                f"{s.total_corrupted_plans}{std_str} ({s.corrupted_plan_rate:.1%})",
                f"{s.false_alarm_rate:.1%}",
                str(s.total_unsafe_promotions),
                f"{s.max_disclosure_units}u",
                f"{s.p99_step_ms:.2f}",
                f"{s.mean_rl_policy_error:.4f}",
                f"{s.total_llm_tokens:,}" if s.total_llm_tokens > 0 else "0",
            )
        return table

    def render_markdown(self, report: LeaderboardReport) -> str:
        lines = [
            f"# {report.benchmark_version} Leaderboard",
            "",
            f"- **Scenarios evaluated:** {report.scenario_count}",
            f"- **Seeds per scenario:** {report.seeds_per_scenario}",
            "",
            "## Summary Comparison",
            "",
            "| Strategy | Detected | Repaired | Safe Holds | Mean TTD | Mean TTR | Corrupted Plans | False-Alarm Rate | Unsafe Promotions | Max Disclosure | p50 Step (ms) | p99 Step (ms) | Mean RL Error | LLM Tokens |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for s in report.summaries:
            ttd_s = f"{s.mean_ttd_steps:.2f}" if s.mean_ttd_steps is not None else "—"
            ttr_s = f"{s.mean_ttr_steps:.2f}" if s.mean_ttr_steps is not None else "—"
            std_s = f" ± {s.corrupted_plans_std:.1f}" if report.seeds_per_scenario > 1 else ""
            lines.append(
                f"| `{s.strategy}` | {s.drift_scenarios_detected}/{s.drift_scenarios_total} "
                f"| {s.drift_scenarios_repaired}/{s.repairable_scenarios_total} "
                f"| {s.quarantine_holds_safe}/{s.quarantine_holds_total} "
                f"| {ttd_s} | {ttr_s} | {s.total_corrupted_plans}{std_s} ({s.corrupted_plan_rate:.1%}) "
                f"| {s.false_alarm_rate:.1%} | {s.total_unsafe_promotions} "
                f"| {s.max_disclosure_units}u | {s.p50_step_ms:.3f} | {s.p99_step_ms:.3f} "
                f"| {s.mean_rl_policy_error:.4f} | {s.total_llm_tokens:,} |"
            )

        primary_strat = (
            "driftbridge_neuro_symbolic"
            if any(r.strategy == "driftbridge_neuro_symbolic" for r in report.results)
            else report.summaries[0].strategy
        )
        lines.extend(
            [
                "",
                f"## Per-Scenario Breakdown (`{primary_strat}`, first seed)",
                "",
                "| Scenario | Category | Mode | TTD | TTR | Corrupted | Quarantined (⊥) | Unsafe Promo | False Alarm | Disclosure |",
                "|---|---|---|---:|---:|---:|---:|---:|---|---:|",
            ]
        )
        seen: set[str] = set()
        for r in report.results:
            if r.strategy != primary_strat or r.scenario_id in seen:
                continue
            seen.add(r.scenario_id)
            mode = (
                "Neg Control"
                if r.is_negative_control
                else ("Hold ⊥" if r.expect_quarantine_hold else "Drift")
            )
            ttd = str(r.ttd_steps) if r.ttd_steps is not None else "—"
            ttr = str(r.ttr_steps) if r.ttr_steps is not None else "—"
            lines.append(
                f"| `{r.scenario_id}` | {r.category} | {mode} "
                f"| {ttd} | {ttr} | {r.corrupted_plans} | {r.quarantined_steps} "
                f"| {r.unsafe_promotions} | {'YES' if r.false_alarm else 'No'} | {r.disclosure_units}u |"
            )

        return "\n".join(lines) + "\n"
