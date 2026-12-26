"""W3C Brick Schema (.ttl) ontology parser and plant-historian / BATS semantic-drift benchmark harness."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from rdflib import RDF, RDFS, Graph, Namespace, URIRef

from driftbridge.benchmark.baselines import BASELINE_RUNNERS
from driftbridge.benchmark.federation import StepFrame
from driftbridge.benchmark.metrics import (
    LeaderboardReport,
    ScenarioMetrics,
    summarize_strategy,
)
from driftbridge.benchmark.runner import DriftBenchRunner
from driftbridge.benchmark.scenarios import DriftScenario, StreamScenarioSpec
from driftbridge.core.models import ImpactLevel, MappingRecord, SignalObservation

BRICK = Namespace("https://brickschema.org/schema/Brick#")

_QUDT_LOCAL_TO_UCUM: dict[str, str] = {
    "deg_c": "Cel",
    "degc": "Cel",
    "deg_f": "[degF]",
    "degf": "[degF]",
    "k": "K",
    "kilow": "kW",
    "kw": "kW",
    "w": "W",
    "megaw": "MW",
    "mw": "MW",
    "kilow-hr": "kW.h",
    "w-hr": "W.h",
    "percent": "%",
    "pa": "Pa",
    "kilopa": "kPa",
    "bar": "bar",
    "kilogm": "kg",
    "gm": "g",
    "lb": "[lb_av]",
    "sec": "s",
    "min": "min",
    "hr": "h",
    "day": "d",
    "m3-per-hr": "m3/h",
    "l-per-sec": "L/s",
    "unitless": "1",
}

_BRICK_POINT_SUFFIXES = (
    "Sensor",
    "Setpoint",
    "Meter",
    "Command",
    "Status",
    "Alarm",
    "Parameter",
    "Point",
)

# License-clean Apache-2.0 reference W3C Brick Schema 1.3 plant/HVAC ontology graph
DEFAULT_BRICK_PLANT_TTL = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix unit:  <http://qudt.org/vocab/unit/> .
@prefix bldg:  <urn:driftbridge:brick:plant01#> .
@prefix rdf:   <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs:  <http://www.w3.org/2000/01/rdf-schema#> .

bldg:AHU_01 a brick:AHU ;
    rdfs:label "Air Handling Unit 01" .

bldg:Chiller_01 a brick:Chiller ;
    rdfs:label "Centrifugal Chiller 01" ;
    brick:feeds bldg:AHU_01 .

bldg:AHU_01_Zone_Temp a brick:Zone_Air_Temperature_Sensor ;
    rdfs:label "Zone Air Temperature Sensor" ;
    brick:isPointOf bldg:AHU_01 ;
    brick:hasUnit unit:DEG_C .

bldg:AHU_01_Supply_Temp a brick:Supply_Air_Temperature_Sensor ;
    rdfs:label "Supply Air Temperature Sensor" ;
    brick:isPointOf bldg:AHU_01 ;
    brick:hasUnit unit:DEG_C .

bldg:Chiller_01_Elec_Power a brick:Electric_Power_Sensor ;
    rdfs:label "Chiller Electrical Power Meter" ;
    brick:isPointOf bldg:Chiller_01 ;
    brick:hasUnit unit:KiloW .

bldg:Chiller_01_Thermal_Power a brick:Thermal_Power_Sensor ;
    rdfs:label "Chiller Thermal Cooling Power Sensor" ;
    brick:isPointOf bldg:Chiller_01 ;
    brick:hasUnit unit:KiloW .

bldg:Chiller_01_CHW_Supply_Temp a brick:Chilled_Water_Supply_Temperature_Sensor ;
    rdfs:label "Chilled Water Supply Temperature Sensor" ;
    brick:isPointOf bldg:Chiller_01 ;
    brick:hasUnit unit:DEG_C .

bldg:Chiller_01_CHW_Return_Temp a brick:Chilled_Water_Return_Temperature_Sensor ;
    rdfs:label "Chilled Water Return Temperature Sensor" ;
    brick:isPointOf bldg:Chiller_01 ;
    brick:hasUnit unit:DEG_C .
"""


def _local_name(uri: str) -> str:
    if "#" in uri:
        return uri.rsplit("#", 1)[-1]
    return uri.rstrip("/").rsplit("/", 1)[-1]


def map_qudt_to_ucum(qudt_iri: str | None) -> str | None:
    """Convert a QUDT unit URI (e.g., `unit:DEG_C`) to a canonical UCUM code; degrades cleanly on unknown URIs."""
    if qudt_iri is None:
        return None
    cleaned = qudt_iri.strip()
    if not cleaned:
        return None
    local = _local_name(cleaned)
    return _QUDT_LOCAL_TO_UCUM.get(local.lower(), local)


class BrickPointSpec(BaseModel):
    """Telemetry point discovered from a W3C Brick Schema `.ttl` RDF graph."""

    iri: str
    point_id: str
    brick_class: str
    label: str | None = None
    qudt_unit_iri: str | None = None
    ucum_unit: str | None = None
    equipment_iri: str | None = None
    co_located_points: list[str] = Field(default_factory=list)


def parse_brick_turtle(source: str | Path) -> list[BrickPointSpec]:
    """Parse a W3C Brick `.ttl` RDF graph to discover telemetry points, UCUM units, and co-located references."""
    graph = Graph()
    if isinstance(source, Path):
        graph.parse(location=str(source), format="turtle")
    else:
        graph.parse(data=source, format="turtle")

    # Map every point -> owning equipment (supporting both brick:isPointOf and inverse brick:hasPoint)
    point_to_equip: dict[str, str] = {}
    equip_to_points: dict[str, list[str]] = {}
    for subj, _, obj in graph.triples((None, BRICK.isPointOf, None)):
        s_iri, e_iri = str(subj), str(obj)
        point_to_equip[s_iri] = e_iri
        equip_to_points.setdefault(e_iri, []).append(s_iri)
    for equip, _, subj in graph.triples((None, BRICK.hasPoint, None)):
        s_iri, e_iri = str(subj), str(equip)
        point_to_equip.setdefault(s_iri, e_iri)
        if s_iri not in equip_to_points.setdefault(e_iri, []):
            equip_to_points[e_iri].append(s_iri)

    # Track physical topology neighbors (brick:feeds / brick:isFedBy)
    equip_neighbors: dict[str, set[str]] = {}
    for src, _, dst in graph.triples((None, BRICK.feeds, None)):
        s_iri, d_iri = str(src), str(dst)
        equip_neighbors.setdefault(s_iri, set()).add(d_iri)
        equip_neighbors.setdefault(d_iri, set()).add(s_iri)
    for dst, _, src in graph.triples((None, BRICK.isFedBy, None)):
        s_iri, d_iri = str(src), str(dst)
        equip_neighbors.setdefault(s_iri, set()).add(d_iri)
        equip_neighbors.setdefault(d_iri, set()).add(s_iri)

    # Discover all candidate Brick points
    candidate_subjects: set[URIRef] = set()
    point_classes: dict[str, str] = {}
    for subj, _, cls_obj in graph.triples((None, RDF.type, None)):
        if not isinstance(subj, URIRef) or not isinstance(cls_obj, URIRef):
            continue
        cls_str = str(cls_obj)
        if cls_str.startswith(str(BRICK)):
            local_cls = _local_name(cls_str)
            if local_cls.endswith(_BRICK_POINT_SUFFIXES):
                candidate_subjects.add(subj)
                point_classes[str(subj)] = local_cls

    for subj, _, _ in graph.triples((None, BRICK.hasUnit, None)):
        if isinstance(subj, URIRef):
            candidate_subjects.add(subj)
    for subj in list(point_to_equip.keys()):
        candidate_subjects.add(URIRef(subj))

    specs: list[BrickPointSpec] = []
    for subj in sorted(candidate_subjects, key=str):
        s_iri = str(subj)
        point_id = _local_name(s_iri)
        unit_obj = graph.value(subj, BRICK.hasUnit)
        qudt_iri = str(unit_obj) if unit_obj is not None else None
        label_obj = graph.value(subj, RDFS.label)
        equip_iri = point_to_equip.get(s_iri)

        # Prioritize sibling sensors on the same equipment, then sensors on physically connected equipment
        same_equip_peers: list[str] = []
        neighbor_peers: list[str] = []
        if equip_iri is not None:
            for peer_iri in sorted(equip_to_points.get(equip_iri, [])):
                if peer_iri != s_iri:
                    same_equip_peers.append(_local_name(peer_iri))
            for nb_equip in sorted(equip_neighbors.get(equip_iri, set())):
                for peer_iri in sorted(equip_to_points.get(nb_equip, [])):
                    peer_id = _local_name(peer_iri)
                    if peer_iri != s_iri and peer_id not in same_equip_peers:
                        neighbor_peers.append(peer_id)

        specs.append(
            BrickPointSpec(
                iri=s_iri,
                point_id=point_id,
                brick_class=point_classes.get(s_iri, "Point"),
                label=str(label_obj) if label_obj is not None else None,
                qudt_unit_iri=qudt_iri,
                ucum_unit=map_qudt_to_ucum(qudt_iri),
                equipment_iri=equip_iri,
                co_located_points=same_equip_peers + neighbor_peers,
            )
        )
    return specs


def build_mappings_from_brick(
    points: list[BrickPointSpec],
    *,
    target_units: dict[str, str] | None = None,
) -> list[MappingRecord]:
    """Auto-generate DriftBridge MappingRecords from parsed W3C Brick telemetry points."""
    target_map = target_units or {}
    records: list[MappingRecord] = []
    for pt in points:
        if not pt.ucum_unit:
            continue
        tgt_unit = target_map.get(pt.point_id, pt.ucum_unit)
        records.append(
            MappingRecord(
                mapping_id=f"brick:{pt.point_id}->plant:{pt.point_id}",
                source_iri=pt.iri,
                target_iri=f"urn:driftbridge:canonical:{pt.point_id}",
                source_unit=pt.ucum_unit,
                target_unit=tgt_unit,
                transform_expr="x",
                impact_level=ImpactLevel.MEDIUM,
            )
        )
    return records


@dataclass(frozen=True)
class CsvHistorianRow:
    """One validated finite row loaded from a local plant-historian / BATS CSV file."""

    timestamp: datetime
    value: float
    references: dict[str, float]


@dataclass(frozen=True)
class LoadedCsvTrace:
    """Result of loading a local historian CSV with non-finite row resilience accounting."""

    rows: list[CsvHistorianRow]
    skipped_rows: int


def _parse_finite_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        val = float(stripped)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def load_csv_historian_trace(
    csv_path: Path,
    *,
    value_col: str,
    ref_cols: list[str] | None = None,
    timestamp_col: str = "timestamp",
) -> LoadedCsvTrace:
    """Load finite numeric rows from a plant-historian / BATS CSV, skipping NaN/Inf/blank dropouts."""
    refs_list = list(ref_cols or [])
    rows: list[CsvHistorianRow] = []
    skipped = 0
    base_ts = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, raw_row in enumerate(reader):
            val = _parse_finite_float(raw_row.get(value_col))
            if val is None:
                skipped += 1
                continue
            ref_vals: dict[str, float] = {}
            bad_ref = False
            for rcol in refs_list:
                rval = _parse_finite_float(raw_row.get(rcol))
                if rval is None:
                    bad_ref = True
                    break
                ref_vals[rcol] = rval
            if bad_ref:
                skipped += 1
                continue

            raw_ts = (raw_row.get(timestamp_col) or "").strip()
            ts = base_ts + timedelta(minutes=idx)
            if raw_ts:
                try:
                    parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    ts = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
                except ValueError:
                    pass
            rows.append(CsvHistorianRow(timestamp=ts, value=val, references=ref_vals))

    return LoadedCsvTrace(rows=rows, skipped_rows=skipped)


def run_csv_historian_benchmark(
    *,
    csv_path: Path,
    value_col: str,
    ref_cols: list[str] | None = None,
    source_unit: str = "Cel",
    inject_drift: str = "degC_to_degF",
    drift_step: int | None = None,
    source_iri: str | None = None,
    strategies: list[str] | None = None,
) -> LeaderboardReport:
    """Replay a local plant-historian / BATS CSV through DriftBench-L5 comparative baselines."""
    loaded = load_csv_historian_trace(csv_path, value_col=value_col, ref_cols=ref_cols)
    if len(loaded.rows) < 15:
        raise ValueError(
            f"CSV historian trace {csv_path} needs at least 15 finite rows (got {len(loaded.rows)})."
        )

    total_steps = len(loaded.rows)
    effective_drift_step = drift_step if drift_step is not None else max(15, int(total_steps * 0.4))
    drift_mode = inject_drift.strip()

    if drift_mode == "degC_to_degF":
        pre_unit, post_unit = "Cel", "[degF]"
        init_expr = "x"
        target_unit = "Cel"
        is_neg = False

        def _drift_fn(v: float) -> float:
            return v * 1.8 + 32.0

        def _gt_fn(v: float) -> float:
            return v
    elif drift_mode == "kW_to_W":
        pre_unit, post_unit = "kW", "W"
        init_expr = "x"
        target_unit = "kW"
        is_neg = False

        def _drift_fn(v: float) -> float:
            return v * 1000.0

        def _gt_fn(v: float) -> float:
            return v
    elif drift_mode == "shift_to_hour":
        pre_unit, post_unit = "{units}/(8.h)", "{units}/h"
        init_expr = "x / 8.0"
        target_unit = "{units}/h"
        is_neg = False

        def _drift_fn(v: float) -> float:
            return v / 8.0

        def _gt_fn(v: float) -> float:
            return v / 8.0
    elif drift_mode == "none":
        pre_unit = source_unit
        post_unit = source_unit
        init_expr = "x"
        target_unit = source_unit
        is_neg = True

        def _drift_fn(v: float) -> float:
            return v

        def _gt_fn(v: float) -> float:
            return v
    else:
        raise ValueError(
            f"Unsupported inject_drift mode {inject_drift!r}. "
            "Use 'degC_to_degF', 'kW_to_W', 'shift_to_hour', or 'none'."
        )

    mid = f"historian:{csv_path.stem}:{value_col}"
    resolved_iri = source_iri or f"urn:driftbridge:historian:{csv_path.stem}#{value_col}"
    mapping = MappingRecord(
        mapping_id=mid,
        source_iri=resolved_iri,
        target_iri=f"urn:driftbridge:canonical:{value_col}",
        source_unit=pre_unit,
        target_unit=target_unit,
        transform_expr=init_expr,
        impact_level=ImpactLevel.MEDIUM,
    )
    scenario = DriftScenario(
        scenario_id=f"CSV_{csv_path.stem}_{drift_mode}",
        category="csv_historian_replay",
        description=f"Local CSV historian replay ({csv_path.name}, skipped={loaded.skipped_rows}, drift={drift_mode}).",
        is_negative_control=is_neg,
        drift_step=effective_drift_step,
        total_steps=total_steps,
        seed=401,
        streams=[
            StreamScenarioSpec(
                mapping_id=mid,
                attribute_name=value_col,
                initial_mapping=mapping,
                base_target_value=_gt_fn(loaded.rows[0].value),
                pre_partner_metadata={"unit": pre_unit},
                post_partner_metadata={"unit": post_unit},
            )
        ],
    )

    frames: list[StepFrame] = []
    for idx, row in enumerate(loaded.rows):
        post = idx >= effective_drift_step
        raw_val = _drift_fn(row.value) if post else row.value
        gt_val = _gt_fn(row.value)
        obs = SignalObservation(
            mapping_id=mid,
            timestamp=row.timestamp,
            raw_value=raw_val,
            source_iri=resolved_iri,
            source_model_version="1.0.0",
            reference_signals=dict(row.references),
        )
        frames.append(
            StepFrame(
                step=idx,
                observations={mid: obs},
                ground_truth_targets={mid: gt_val},
                expected_canonical_iris={mid: resolved_iri},
            )
        )

    selected = strategies or list(BASELINE_RUNNERS.keys())
    all_results: list[ScenarioMetrics] = []
    by_strat: dict[str, list[ScenarioMetrics]] = {s: [] for s in selected}
    for strat in selected:
        runner_fn: Any = BASELINE_RUNNERS[strat]
        metrics = runner_fn(scenario, trace=frames, seed=scenario.seed)
        all_results.append(metrics)
        by_strat[strat].append(metrics)

    summaries = [summarize_strategy(s, by_strat[s], seeds_per_scenario=1) for s in selected]
    return LeaderboardReport(
        benchmark_version="DriftBench-L5-Historian v0.4 (CSV Replay)",
        scenario_count=1,
        seeds_per_scenario=1,
        summaries=summaries,
        results=all_results,
    )


def build_brick_historian_scenarios(
    brick_ttl: str | Path | None = None,
) -> list[DriftScenario]:
    """Construct 4 W3C Brick-ontology plant-historian scenarios using auto-discovered points & co-located refs."""
    points = parse_brick_turtle(brick_ttl if brick_ttl is not None else DEFAULT_BRICK_PLANT_TTL)
    if not points:
        raise ValueError("Brick graph contains no discoverable telemetry points.")
    by_id = {p.point_id: p for p in points}

    zone_pt = by_id.get("AHU_01_Zone_Temp") or points[0]
    zone_ref = zone_pt.co_located_points[0] if zone_pt.co_located_points else "AHU_01_Supply_Temp"

    power_pt = by_id.get("Chiller_01_Elec_Power") or points[0]
    power_ref = (
        power_pt.co_located_points[0] if power_pt.co_located_points else "Chiller_01_Thermal_Power"
    )

    chw_pt = by_id.get("Chiller_01_CHW_Supply_Temp") or zone_pt
    chw_ref = (
        chw_pt.co_located_points[0] if chw_pt.co_located_points else "Chiller_01_CHW_Return_Temp"
    )

    return [
        # H01: Brick AHU Zone_Air_Temperature_Sensor degC -> degF hardware/firmware swap
        DriftScenario(
            scenario_id="H01_brick_degC_to_degF_sensor_swap",
            category="brick_unit_affine_swap",
            description=(
                "Brick AHU_01 Zone_Air_Temperature_Sensor swaps silently from unit:DEG_C to unit:DEG_F "
                "while co-located Supply_Air_Temperature_Sensor remains steady."
            ),
            seed=401,
            streams=[
                StreamScenarioSpec(
                    mapping_id=f"brick:{zone_pt.point_id}",
                    attribute_name=zone_pt.point_id,
                    initial_mapping=MappingRecord(
                        mapping_id=f"brick:{zone_pt.point_id}",
                        source_iri=zone_pt.iri,
                        target_iri="urn:bms:ahu01:zone_temp_c",
                        source_unit=zone_pt.ucum_unit or "Cel",
                        target_unit="Cel",
                        transform_expr="x",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=22.0,
                    noise_rel_std=0.015,
                    ref_noise_rel_std=0.01,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.8,
                    post_raw_offset=32.0,
                    reference_ratios={zone_ref: 0.72},
                    pre_partner_metadata={"unit": "Cel"},
                    post_partner_metadata={"unit": "[degF]"},
                )
            ],
        ),
        # H02: Brick Chiller Electric_Power_Sensor kW -> W sub-meter firmware scaling change (1000x)
        DriftScenario(
            scenario_id="H02_brick_kW_to_W_meter_firmware",
            category="brick_unit_scale_firmware",
            description=(
                "Brick Chiller_01 Electric_Power_Sensor firmware flips reporting from unit:KiloW to unit:W "
                "(1000x jump) while co-located Thermal_Power_Sensor stays steady."
            ),
            seed=402,
            streams=[
                StreamScenarioSpec(
                    mapping_id=f"brick:{power_pt.point_id}",
                    attribute_name=power_pt.point_id,
                    initial_mapping=MappingRecord(
                        mapping_id=f"brick:{power_pt.point_id}",
                        source_iri=power_pt.iri,
                        target_iri="urn:bms:chiller01:elec_power_kw",
                        source_unit=power_pt.ucum_unit or "kW",
                        target_unit="kW",
                        transform_expr="x",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=120.0,
                    noise_rel_std=0.02,
                    ref_noise_rel_std=0.01,
                    pre_raw_scale=1.0,
                    post_raw_scale=1000.0,
                    reference_ratios={power_ref: 3.8},
                    pre_partner_metadata={"unit": "kW"},
                    post_partner_metadata={"unit": "W"},
                )
            ],
        ),
        # H03: Brick Chilled_Water_Supply_Temperature_Sensor gradual calibration/aggregation creep
        DriftScenario(
            scenario_id="H03_brick_calibration_creep_cusum",
            category="brick_creeping_calibration",
            description=(
                "Brick Chiller_01 CHW_Supply_Temp experiences +1%/step creeping aggregation bias reaching +18% "
                "while co-located CHW_Return_Temp stays steady (caught by directional consensus CUSUM)."
            ),
            seed=403,
            streams=[
                StreamScenarioSpec(
                    mapping_id=f"brick:{chw_pt.point_id}",
                    attribute_name=chw_pt.point_id,
                    initial_mapping=MappingRecord(
                        mapping_id=f"brick:{chw_pt.point_id}",
                        source_iri=chw_pt.iri,
                        target_iri="urn:bms:chiller01:chw_supply_temp_c",
                        source_unit=chw_pt.ucum_unit or "Cel",
                        target_unit="Cel",
                        transform_expr="x",
                        aggregation_window="15min_mean",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=7.0,
                    noise_rel_std=0.01,
                    ref_noise_rel_std=0.008,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.0,
                    creeping_drift_per_step=0.01,
                    creeping_drift_max_mult=1.18,
                    reference_ratios={chw_ref: 1.7},
                    pre_partner_metadata={"unit": "Cel", "aggregation_window": "15min_mean"},
                    post_partner_metadata={"unit": "Cel", "aggregation_window": "rolling_max_drift"},
                )
            ],
        ),
        # H04: Negative Control — Genuine +60% afternoon HVAC cooling load surge (correlated thermal + electric)
        DriftScenario(
            scenario_id="H04_brick_hvac_load_surge_neg_control",
            category="brick_negative_control_load_surge",
            description=(
                "Genuine +60% physical HVAC cooling load surge where Brick Chiller Electric_Power and "
                "co-located Thermal_Power surge together (MUST NOT false-alarm)."
            ),
            is_negative_control=True,
            seed=404,
            streams=[
                StreamScenarioSpec(
                    mapping_id=f"brick:{power_pt.point_id}",
                    attribute_name=power_pt.point_id,
                    initial_mapping=MappingRecord(
                        mapping_id=f"brick:{power_pt.point_id}",
                        source_iri=power_pt.iri,
                        target_iri="urn:bms:chiller01:elec_power_kw",
                        source_unit=power_pt.ucum_unit or "kW",
                        target_unit="kW",
                        transform_expr="x",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=120.0,
                    noise_rel_std=0.04,
                    raw_noise_rel_std=0.03,
                    ref_noise_rel_std=0.03,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.0,
                    post_target_scale=1.60,
                    reference_ratios={power_ref: 3.8},
                    pre_partner_metadata={"unit": "kW"},
                    post_partner_metadata={"unit": "kW"},
                )
            ],
        ),
    ]


def run_historian_benchmark(
    *,
    brick_ttl: str | Path | None = None,
    seeds: int = 1,
    strategies: list[str] | None = None,
) -> LeaderboardReport:
    """Run the 4-scenario W3C Brick plant-historian benchmark suite across all DriftBench-L5 baselines."""
    scenarios = build_brick_historian_scenarios(brick_ttl=brick_ttl)
    runner = DriftBenchRunner(scenarios=scenarios)
    report = runner.run_all(strategies=strategies, seeds=seeds)
    return report.model_copy(update={"benchmark_version": "DriftBench-L5-Historian v0.4 (Brick)"})
