"""Integration tests for R6 DriftBench-L5 14-scenario federation benchmark & leaderboard (Task 10)."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from driftbridge.benchmark.runner import DriftBenchRunner
from driftbridge.benchmark.scenarios import V01_SCENARIOS
from driftbridge.cli import app as cli_app


def test_driftbench_has_14_v01_scenarios_including_2_negative_controls() -> None:
    assert len(V01_SCENARIOS) == 14
    negatives = [s for s in V01_SCENARIOS if s.is_negative_control]
    positives = [s for s in V01_SCENARIOS if not s.is_negative_control]
    assert len(negatives) == 2
    assert len(positives) == 12
    assert {s.scenario_id for s in negatives} == {
        "S13_neg_physical_factory_outage",
        "S14_neg_seasonal_demand_regime_shift",
    }


def test_driftbridge_beats_static_and_unconstrained_baselines() -> None:
    runner = DriftBenchRunner(scenarios=V01_SCENARIOS)
    report = runner.run_all()

    summaries = {s.strategy: s for s in report.summaries}
    assert set(summaries.keys()) == {
        "static_mapping",
        "unconstrained_llm_repair",
        "driftbridge_neuro_symbolic",
    }

    static_s = summaries["static_mapping"]
    llm_s = summaries["unconstrained_llm_repair"]
    db_s = summaries["driftbridge_neuro_symbolic"]

    # DriftBridge achieves zero corrupted plans (fail-closed ⊥) vs huge static leakage
    assert db_s.total_corrupted_plans == 0
    assert static_s.total_corrupted_plans > 500

    # DriftBridge detects and repairs ALL 12 positive v0.1 drift scenarios
    assert db_s.drift_scenarios_repaired == 12
    assert db_s.mean_ttd_steps is not None and db_s.mean_ttd_steps <= 1.0
    assert db_s.mean_ttr_steps is not None and db_s.mean_ttr_steps <= 5.0

    # DriftBridge has 0% false alarms on physical outages/ramps; naive LLM auto-repair false-alarms!
    assert db_s.false_alarm_rate == 0.0
    assert llm_s.false_alarm_rate >= 0.5

    # Strict Privacy Disclosure Budget compliance (<= 6 units on EVERY scenario including S12 compound!)
    db_rows = [r for r in report.results if r.strategy == "driftbridge_neuro_symbolic"]
    assert all(r.disclosure_units <= 6 for r in db_rows)
    assert db_s.max_disclosure_units <= 6

    # R5 RL protection keeps policy error strictly lower than static_mapping
    assert db_s.mean_rl_policy_error < static_s.mean_rl_policy_error


def test_cli_bench_run_exports_json_and_markdown(tmp_path: Path) -> None:
    json_out = tmp_path / "leaderboard.json"
    md_out = tmp_path / "leaderboard.md"

    cli_runner = CliRunner()
    res = cli_runner.invoke(
        cli_app,
        ["bench", "run", "--json-out", str(json_out), "--md-out", str(md_out)],
    )
    assert res.exit_code == 0, res.stdout
    assert json_out.exists() and json_out.stat().st_size > 500
    assert md_out.exists()
    md_text = md_out.read_text(encoding="utf-8")
    assert "DriftBench-L5" in md_text
    assert "driftbridge_neuro_symbolic" in md_text
    assert "static_mapping" in md_text
    assert "unconstrained_llm_repair" in md_text
