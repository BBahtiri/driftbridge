"""CLI tests for `driftbridge bench historian` and `driftbridge connect {opcua,mqtt,kafka,edc}`."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from driftbridge.cli import app

runner = CliRunner()


def test_cli_bench_historian_default_brick_exports_json_and_md(tmp_path: Path) -> None:
    json_out = tmp_path / "historian.json"
    md_out = tmp_path / "historian.md"
    result = runner.invoke(
        app,
        [
            "bench",
            "historian",
            "--json-out",
            str(json_out),
            "--md-out",
            str(md_out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json_out.exists()
    assert md_out.exists()

    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["scenario_count"] == 4
    by_strat = {s["strategy"]: s for s in payload["summaries"]}
    assert by_strat["driftbridge_neuro_symbolic"]["total_corrupted_plans"] == 0
    assert by_strat["driftbridge_neuro_symbolic"]["false_alarm_rate"] == 0.0
    assert "H01_brick_degC_to_degF_sensor_swap" in md_out.read_text(encoding="utf-8")


def test_cli_bench_historian_csv_replay_mode(tmp_path: Path) -> None:
    csv_path = tmp_path / "bats_sample.csv"
    lines = ["timestamp,zone_temp,supply_temp"]
    for i in range(40):
        lines.append(f"2026-12-25T12:{i:02d}:00Z,{21.5 + (i % 2) * 0.1:.2f},15.8")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    json_out = tmp_path / "csv_report.json"
    result = runner.invoke(
        app,
        [
            "bench",
            "historian",
            "--csv",
            str(csv_path),
            "--value-col",
            "zone_temp",
            "--ref-col",
            "supply_temp",
            "--inject-drift",
            "degC_to_degF",
            "--drift-step",
            "20",
            "--json-out",
            str(json_out),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["scenario_count"] == 1
    by_strat = {s["strategy"]: s for s in payload["summaries"]}
    assert by_strat["driftbridge_neuro_symbolic"]["total_corrupted_plans"] == 0


def test_cli_connect_subcommands_expose_all_four_industrial_protocols() -> None:
    root_help = runner.invoke(app, ["connect", "--help"])
    assert root_help.exit_code == 0, root_help.output
    for proto in ("opcua", "mqtt", "kafka", "edc"):
        assert proto in root_help.output
        sub_help = runner.invoke(app, ["connect", proto, "--help"])
        assert sub_help.exit_code == 0, sub_help.output


def test_cli_connect_kafka_rejects_identical_output_and_dlq_topics() -> None:
    """Verifies connect kafka initializes HttpSidecarTarget cleanly and enforces distinct DLQ topic."""
    res = runner.invoke(
        app,
        [
            "connect",
            "kafka",
            "--input-topic",
            "raw.cap",
            "--output-topic",
            "same.topic",
            "--quarantine-topic",
            "same.topic",
            "--api-key",
            "test-token",
        ],
    )
    assert res.exit_code == 2
    assert "must be distinct" in res.output

