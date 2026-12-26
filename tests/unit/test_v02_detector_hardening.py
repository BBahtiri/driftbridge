"""Unit tests for v0.2 CUSUM creeping-drift detection and noisy physical-disruption discrimination."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from driftbridge.core.models import (
    DriftClassification,
    MappingRecord,
    SignalObservation,
)
from driftbridge.detection.discriminator import CrossSignalDriftDetector


def test_cusum_detects_gradual_creeping_semantic_drift_within_15_steps() -> None:
    """S16: Slow +1.5%/step drift on power_kw while delivered_units stays steady must be caught via CUSUM."""
    detector = CrossSignalDriftDetector()
    mapping = MappingRecord(
        mapping_id="supplier:power_kw",
        source_iri="urn:supplier:power_kw",
        target_iri="urn:assembler:power_kw",
        source_unit="kW",
        target_unit="kW",
        transform_expr="x",
    )
    rng = np.random.default_rng(116)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    # 30 normal steps with 1.5% noise
    for step in range(30):
        true_p = 100.0 * (1.0 + float(rng.normal(0.0, 0.015)))
        ref_d = true_p * 0.95 * (1.0 + float(rng.normal(0.0, 0.01)))
        res = detector.observe(
            mapping,
            SignalObservation(
                mapping_id=mapping.mapping_id,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=true_p,
                source_iri=mapping.source_iri,
                reference_signals={"delivered_units": ref_d},
            ),
        )
        assert res.classification == DriftClassification.HEALTHY

    # Slow creeping drift: +0.5% per step relative to physical deliveries (below single-step 12% for 24 steps!)
    detected_step: int | None = None
    for k in range(1, 31):
        true_p = 100.0 * (1.0 + float(rng.normal(0.0, 0.01)))
        drifted_p = true_p * (1.0 + 0.005 * k)
        ref_d = true_p * 0.95 * (1.0 + float(rng.normal(0.0, 0.008)))
        res = detector.observe(
            mapping,
            SignalObservation(
                mapping_id=mapping.mapping_id,
                timestamp=t0 + timedelta(minutes=30 + k),
                raw_value=drifted_p,
                source_iri=mapping.source_iri,
                reference_signals={"delivered_units": ref_d},
            ),
        )
        if res.classification == DriftClassification.DRIFT_CONFIRMED:
            detected_step = k
            break

    assert detected_step is not None
    assert detected_step <= 15


def test_high_noise_physical_outage_does_not_false_alarm() -> None:
    """S17: Genuine 70% physical outage under 8% raw / 6% ref sensor jitter must NOT false-alarm."""
    detector = CrossSignalDriftDetector()
    mapping = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:capacity",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    rng = np.random.default_rng(117)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    # 35 noisy baseline steps (adaptive tolerance learns real cross-signal noise floor!)
    for step in range(35):
        true_cap = 100.0 * (1.0 + float(rng.normal(0.0, 0.06)))
        raw_cap = true_cap * 8.0 * (1.0 + float(rng.normal(0.0, 0.04)))
        ref_del = true_cap * 0.95 * (1.0 + float(rng.normal(0.0, 0.04)))
        res = detector.observe(
            mapping,
            SignalObservation(
                mapping_id=mapping.mapping_id,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=raw_cap,
                source_iri=mapping.source_iri,
                reference_signals={"delivered_units": ref_del},
            ),
        )
        assert res.classification in (
            DriftClassification.HEALTHY,
            DriftClassification.PHYSICAL_DISRUPTION,
        )

    # 30 noisy outage steps (BOTH capacity and deliveries drop 70% with noisy sensors!)
    for step in range(35, 65):
        true_cap = 30.0 * (1.0 + float(rng.normal(0.0, 0.06)))
        raw_cap = true_cap * 8.0 * (1.0 + float(rng.normal(0.0, 0.04)))
        ref_del = true_cap * 0.95 * (1.0 + float(rng.normal(0.0, 0.04)))
        res = detector.observe(
            mapping,
            SignalObservation(
                mapping_id=mapping.mapping_id,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=raw_cap,
                source_iri=mapping.source_iri,
                reference_signals={"delivered_units": ref_del},
            ),
        )
        assert res.classification in (
            DriftClassification.HEALTHY,
            DriftClassification.PHYSICAL_DISRUPTION,
        ), f"False alarm on noisy physical outage at step {step}: {res.reasons}"


def test_multiseed_high_noise_negative_controls_zero_false_alarms() -> None:
    """S17 & S18 across 5 seeds each (including 1117 & 2118) MUST achieve 0% false alarms."""
    from driftbridge.benchmark.federation import generate_scenario_trace
    from driftbridge.benchmark.scenarios import ALL_SCENARIOS

    for scenario_id in (
        "S17_high_noise_physical_outage_neg",
        "S18_high_noise_demand_surge_neg",
    ):
        scenario = next(s for s in ALL_SCENARIOS if s.scenario_id == scenario_id)
        mapping = scenario.streams[0].initial_mapping
        for offset in range(5):
            seed = scenario.seed + offset * 1000
            trace = generate_scenario_trace(scenario, seed_override=seed)
            detector = CrossSignalDriftDetector()
            for frame in trace:
                res = detector.observe(mapping, frame.observations[mapping.mapping_id])
                assert res.classification in (
                    DriftClassification.HEALTHY,
                    DriftClassification.PHYSICAL_DISRUPTION,
                ), f"False alarm on {scenario_id} seed={seed} step={frame.step}: {res.reasons}"
