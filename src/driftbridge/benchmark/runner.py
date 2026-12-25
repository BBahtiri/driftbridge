"""DriftBench-L5 orchestrator and Rich/Markdown leaderboard renderer."""

from __future__ import annotations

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
    """Executes all 14 DriftBench-L5 scenarios across comparative baselines and renders leaderboards."""

    def __init__(self, scenarios: list[DriftScenario] | None = None) -> None:
        self._scenarios = scenarios if scenarios is not None else list(ALL_SCENARIOS)

    def run_all(self, strategies: list[str] | None = None) -> LeaderboardReport:
        selected = strategies or list(BASELINE_RUNNERS.keys())
        all_results: list[ScenarioMetrics] = []
        by_strategy: dict[str, list[ScenarioMetrics]] = {s: [] for s in selected}

        for scenario in self._scenarios:
            # Generate identical deterministic trace once per scenario so all baselines face identical inputs
            trace = generate_scenario_trace(scenario)
            for strategy in selected:
                runner_fn = BASELINE_RUNNERS[strategy]
                metrics = runner_fn(scenario, trace=trace)
                all_results.append(metrics)
                by_strategy[strategy].append(metrics)

        summaries: list[StrategySummary] = [
            summarize_strategy(strategy, by_strategy[strategy]) for strategy in selected
        ]
        return LeaderboardReport(
            scenario_count=len(self._scenarios),
            summaries=summaries,
            results=all_results,
        )

    def render_rich_table(self, report: LeaderboardReport) -> Table:
        table = Table(title=f"{report.benchmark_version} — Comparative Leaderboard ({report.scenario_count} Scenarios)")
        table.add_column("Strategy", style="bold")
        table.add_column("Detected", justify="right")
        table.add_column("Repaired", justify="right")
        table.add_column("Mean TTD", justify="right")
        table.add_column("Mean TTR", justify="right")
        table.add_column("Corrupted Plans", justify="right")
        table.add_column("False Alarm Rate", justify="right")
        table.add_column("Max Disclosure", justify="right")
        table.add_column("RL Policy Err", justify="right")

        for s in report.summaries:
            table.add_row(
                s.strategy,
                f"{s.drift_scenarios_detected}/{s.drift_scenarios_total}",
                f"{s.drift_scenarios_repaired}/{s.drift_scenarios_total}",
                f"{s.mean_ttd_steps:.2f}" if s.mean_ttd_steps is not None else "—",
                f"{s.mean_ttr_steps:.2f}" if s.mean_ttr_steps is not None else "—",
                f"{s.total_corrupted_plans} ({s.corrupted_plan_rate:.1%})",
                f"{s.false_alarm_rate:.1%}",
                f"{s.max_disclosure_units}u",
                f"{s.mean_rl_policy_error:.4f}",
            )
        return table

    def render_markdown(self, report: LeaderboardReport) -> str:
        lines = [
            f"# {report.benchmark_version} Leaderboard",
            "",
            f"Evaluated **{report.scenario_count} deterministic scenarios** "
            "(12 unannounced semantic-drift classes + 2 physical-disruption negative controls).",
            "",
            "## Summary Comparison",
            "",
            "| Strategy | Detected | Repaired | Mean TTD (steps) | Mean TTR (steps) | Corrupted Plans | False-Alarm Rate | Max Disclosure | Mean RL Policy Error |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for s in report.summaries:
            ttd_s = f"{s.mean_ttd_steps:.2f}" if s.mean_ttd_steps is not None else "—"
            ttr_s = f"{s.mean_ttr_steps:.2f}" if s.mean_ttr_steps is not None else "—"
            lines.append(
                f"| `{s.strategy}` | {s.drift_scenarios_detected}/{s.drift_scenarios_total} "
                f"| {s.drift_scenarios_repaired}/{s.drift_scenarios_total} "
                f"| {ttd_s} | {ttr_s} | {s.total_corrupted_plans} ({s.corrupted_plan_rate:.1%}) "
                f"| {s.false_alarm_rate:.1%} | {s.max_disclosure_units}u | {s.mean_rl_policy_error:.4f} |"
            )

        lines.extend(
            [
                "",
                "## Per-Scenario Breakdown (`driftbridge_neuro_symbolic`)",
                "",
                "| Scenario | Category | Neg Control | TTD | TTR | Corrupted Plans | Quarantined (⊥) | False Alarm | Disclosure |",
                "|---|---|---|---:|---:|---:|---:|---|---:|",
            ]
        )
        for r in report.results:
            if r.strategy != "driftbridge_neuro_symbolic":
                continue
            ttd = str(r.ttd_steps) if r.ttd_steps is not None else "—"
            ttr = str(r.ttr_steps) if r.ttr_steps is not None else "—"
            lines.append(
                f"| `{r.scenario_id}` | {r.category} | {'Yes' if r.is_negative_control else 'No'} "
                f"| {ttd} | {ttr} | {r.corrupted_plans} | {r.quarantined_steps} "
                f"| {'YES' if r.false_alarm else 'No'} | {r.disclosure_units}u |"
            )

        return "\n".join(lines) + "\n"
