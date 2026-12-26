"""Unit tests for the W3C Brick Schema .ttl parser and plant-historian / BATS benchmark harness."""

from __future__ import annotations

from pathlib import Path

from driftbridge.benchmark.historian_harness import (
    DEFAULT_BRICK_PLANT_TTL,
    build_brick_historian_scenarios,
    build_mappings_from_brick,
    load_csv_historian_trace,
    map_qudt_to_ucum,
    parse_brick_turtle,
    run_csv_historian_benchmark,
    run_historian_benchmark,
)


def test_map_qudt_to_ucum_handles_known_and_unknown_units() -> None:
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/DEG_C") == "Cel"
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/DEG_F") == "[degF]"
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/KiloW") == "kW"
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/W") == "W"
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/PERCENT") == "%"
    # Unknown QUDT unit degrades cleanly to local name without raising
    assert map_qudt_to_ucum("http://qudt.org/vocab/unit/MY_CUSTOM_UNIT") == "MY_CUSTOM_UNIT"
    assert map_qudt_to_ucum(None) is None


def test_parse_brick_turtle_discovers_points_units_and_colocated_references() -> None:
    points = parse_brick_turtle(DEFAULT_BRICK_PLANT_TTL)
    by_id = {p.point_id: p for p in points}

    assert "AHU_01_Zone_Temp" in by_id
    assert "AHU_01_Supply_Temp" in by_id
    assert "Chiller_01_Elec_Power" in by_id
    assert "Chiller_01_Thermal_Power" in by_id

    zone_temp = by_id["AHU_01_Zone_Temp"]
    assert zone_temp.brick_class == "Zone_Air_Temperature_Sensor"
    assert zone_temp.ucum_unit == "Cel"
    # Auto-discovered co-located sibling on AHU_01!
    assert "AHU_01_Supply_Temp" in zone_temp.co_located_points

    chiller_power = by_id["Chiller_01_Elec_Power"]
    assert chiller_power.brick_class == "Electric_Power_Sensor"
    assert chiller_power.ucum_unit == "kW"
    assert "Chiller_01_Thermal_Power" in chiller_power.co_located_points

    mappings = build_mappings_from_brick(points)
    assert len(mappings) >= 4
    zone_map = next(m for m in mappings if "AHU_01_Zone_Temp" in m.mapping_id)
    assert zone_map.source_unit == "Cel"
    assert zone_map.target_unit == "Cel"
    assert zone_map.transform_expr == "x"


def test_csv_historian_replay_skips_non_finite_rows_and_repairs_injected_drift(tmp_path: Path) -> None:
    csv_path = tmp_path / "plant_historian.csv"
    rows = ["timestamp,zone_temp_c,supply_temp_c"]
    for i in range(60):
        ts = f"2026-12-25T12:{i:02d}:00Z"
        if i in (5, 17, 45):
            # Inject non-finite / malformed historian dropouts (NaN, inf, empty)
            bad = ["NaN", "inf", ""][i % 3]
            rows.append(f"{ts},{bad},16.0")
            continue
        rows.append(f"{ts},{22.0 + (i % 3) * 0.1:.2f},{16.0 + (i % 2) * 0.05:.2f}")
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    loaded = load_csv_historian_trace(
        csv_path,
        value_col="zone_temp_c",
        ref_cols=["supply_temp_c"],
    )
    assert loaded.skipped_rows == 3
    assert len(loaded.rows) == 57

    report = run_csv_historian_benchmark(
        csv_path=csv_path,
        value_col="zone_temp_c",
        ref_cols=["supply_temp_c"],
        source_unit="Cel",
        inject_drift="degC_to_degF",
        drift_step=25,
    )
    by_strat = {s.strategy: s for s in report.summaries}
    assert by_strat["static_mapping"].total_corrupted_plans > 20
    assert by_strat["driftbridge_neuro_symbolic"].total_corrupted_plans == 0
    assert by_strat["driftbridge_neuro_symbolic"].drift_scenarios_repaired == 1
    assert by_strat["driftbridge_neuro_symbolic"].total_unsafe_promotions == 0


def test_default_brick_historian_benchmark_achieves_zero_corruption_and_zero_false_alarms() -> None:
    scenarios = build_brick_historian_scenarios()
    assert len(scenarios) == 4
    assert [s.scenario_id for s in scenarios] == [
        "H01_brick_degC_to_degF_sensor_swap",
        "H02_brick_kW_to_W_meter_firmware",
        "H03_brick_calibration_creep_cusum",
        "H04_brick_hvac_load_surge_neg_control",
    ]

    report = run_historian_benchmark(seeds=1)
    assert report.scenario_count == 4
    by_strat = {s.strategy: s for s in report.summaries}

    assert by_strat["static_mapping"].total_corrupted_plans > 100
    db = by_strat["driftbridge_neuro_symbolic"]
    assert db.drift_scenarios_detected == 3
    assert db.drift_scenarios_repaired == 3
    assert db.total_corrupted_plans == 0
    assert db.false_alarm_rate == 0.0
    assert db.total_unsafe_promotions == 0


def test_empty_brick_turtle_raises_clean_value_error() -> None:
    import pytest

    with pytest.raises(ValueError, match="no discoverable telemetry points"):
        build_brick_historian_scenarios("@prefix brick: <https://brickschema.org/schema/Brick#> .")

