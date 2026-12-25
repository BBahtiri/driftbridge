"""Unit tests for R3 Cross-Signal Drift Detector & Physical-Disruption Discriminator (Task 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from driftbridge.core.models import (
    DriftClassification,
    MappingRecord,
    SignalObservation,
    ValueType,
)
from driftbridge.detection.discriminator import CrossSignalDriftDetector


def _capacity_mapping() -> MappingRecord:
    return MappingRecord(
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        version=1,
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_model_version="1.0.0",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )


def _feed_baseline(
    detector: CrossSignalDriftDetector,
    mapping: MappingRecord,
    *,
    count: int = 15,
    raw_val: float = 800.0,
    refs: dict[str, float] | None = None,
) -> None:
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(count):
        obs = SignalObservation(
            mapping_id=mapping.mapping_id,
            timestamp=t0 + timedelta(minutes=i),
            raw_value=raw_val,
            source_iri=mapping.source_iri,
            source_model_version=mapping.source_model_version,
            context_iri=mapping.expected_context_iri,
            reference_signals=dict(refs or {}),
        )
        res = detector.observe(mapping, obs)
        assert res.classification == DriftClassification.HEALTHY


def test_detects_shift_to_hour_capacity_drift_within_2_steps() -> None:
    detector = CrossSignalDriftDetector()
    mapping = _capacity_mapping()
    _feed_baseline(detector, mapping, count=15, raw_val=800.0, refs={"delivered_units": 95.0})

    obs_drift = SignalObservation(
        mapping_id=mapping.mapping_id,
        raw_value=100.0,
        source_iri=mapping.source_iri,
        source_model_version="1.0.0",
        reference_signals={"delivered_units": 95.0},
    )
    res = detector.observe(mapping, obs_drift)
    assert res.classification == DriftClassification.DRIFT_CONFIRMED
    assert res.cross_signal_divergence is not None
    assert res.cross_signal_divergence > 0.5
    assert "unit" in res.recommended_scopes

    snap = detector.get_baseline_snapshot(mapping.mapping_id)
    assert snap is not None
    assert snap.mapped_median == 100.0
    assert snap.ref_ratios["delivered_units"] > 1.0


def test_physical_outage_does_not_trigger_semantic_drift() -> None:
    detector = CrossSignalDriftDetector()
    mapping = _capacity_mapping()
    _feed_baseline(detector, mapping, count=15, raw_val=800.0, refs={"delivered_units": 95.0})

    # Genuine 87.5% factory outage: BOTH capacity AND delivered_units drop by 8x
    obs_outage = SignalObservation(
        mapping_id=mapping.mapping_id,
        raw_value=100.0,
        source_iri=mapping.source_iri,
        source_model_version="1.0.0",
        reference_signals={"delivered_units": 11.875},
    )
    res = detector.observe(mapping, obs_outage)
    assert res.classification == DriftClassification.PHYSICAL_DISRUPTION


def test_seasonal_correlated_ramp_does_not_false_alarm() -> None:
    detector = CrossSignalDriftDetector()
    mapping = _capacity_mapping()
    _feed_baseline(
        detector,
        mapping,
        count=15,
        raw_val=800.0,
        refs={"delivered_units": 95.0, "power_kw": 200.0},
    )

    # Gradual +40% physical throughput ramp across capacity, deliveries, and power
    for step in range(1, 11):
        factor = 1.0 + 0.04 * step
        obs = SignalObservation(
            mapping_id=mapping.mapping_id,
            raw_value=800.0 * factor,
            source_iri=mapping.source_iri,
            source_model_version="1.0.0",
            reference_signals={
                "delivered_units": 95.0 * factor,
                "power_kw": 200.0 * factor,
            },
        )
        res = detector.observe(mapping, obs)
        assert res.classification in (
            DriftClassification.HEALTHY,
            DriftClassification.PHYSICAL_DISRUPTION,
        )


def test_deterministic_metadata_version_and_iri_collision_triggers_at_ttd_zero() -> None:
    detector = CrossSignalDriftDetector()
    mapping = _capacity_mapping()
    _feed_baseline(detector, mapping, count=10, raw_val=800.0, refs={"delivered_units": 95.0})

    obs_ver = SignalObservation(
        mapping_id=mapping.mapping_id,
        raw_value=100.0,
        source_iri=mapping.source_iri,
        source_model_version="2.0.0",
        reference_signals={"delivered_units": 95.0},
    )
    res_ver = detector.observe(mapping, obs_ver)
    assert res_ver.classification == DriftClassification.DRIFT_CONFIRMED
    assert res_ver.deterministic_trigger is True
    assert "model_version" in res_ver.recommended_scopes

    # Categorical NGSI-LD mapping must NOT crash on string values and must catch @context collision
    cat_mapping = MappingRecord(
        mapping_id="supplier:category->assembler:category",
        version=1,
        source_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
        target_iri="urn:assembler:category",
        source_unit="{nominal}",
        target_unit="{nominal}",
        transform_expr="x",
        value_type=ValueType.CATEGORICAL,
        expected_context_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
    )
    healthy_cat = SignalObservation(
        mapping_id=cat_mapping.mapping_id,
        raw_value="CNC_MILLING",
        source_iri=cat_mapping.source_iri,
        source_model_version="1.0.0",
        context_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
    )
    assert detector.observe(cat_mapping, healthy_cat).classification == DriftClassification.HEALTHY

    collided_cat = SignalObservation(
        mapping_id=cat_mapping.mapping_id,
        raw_value="CNC_MILLING",
        source_iri="https://smartdatamodels.org/dataModel.Building/category",
        source_model_version="1.0.0",
        context_iri="https://smartdatamodels.org/dataModel.Building/category",
    )
    res_cat = detector.observe(cat_mapping, collided_cat)
    assert res_cat.classification == DriftClassification.DRIFT_CONFIRMED
    assert res_cat.deterministic_trigger is True
    assert "iri_canonical" in res_cat.recommended_scopes


def test_sign_inversion_and_no_reference_signal_fail_closed() -> None:
    # 1. Positive -> Negative sign flip
    detector = CrossSignalDriftDetector()
    flow_pos = MappingRecord(
        mapping_id="supplier:net_flow_pos",
        source_iri="urn:supplier:net_flow",
        target_iri="urn:assembler:net_flow",
        source_unit="{units}",
        target_unit="{units}",
        transform_expr="x",
        allow_negative=True,
    )
    _feed_baseline(detector, flow_pos, count=12, raw_val=50.0, refs={"shipped_minus_recv": 50.0})
    obs_flip = SignalObservation(
        mapping_id=flow_pos.mapping_id,
        raw_value=-50.0,
        source_iri=flow_pos.source_iri,
        source_model_version="1.0.0",
        reference_signals={"shipped_minus_recv": 50.0},
    )
    res_flip = detector.observe(flow_pos, obs_flip)
    assert res_flip.classification == DriftClassification.DRIFT_CONFIRMED
    assert "sign_convention" in res_flip.recommended_scopes

    # 2. Negative baseline ratio -> sign flip (guards against missing abs(r_base) bug!)
    flow_neg = MappingRecord(
        mapping_id="supplier:net_flow_neg",
        source_iri="urn:supplier:net_flow_neg",
        target_iri="urn:assembler:net_flow_neg",
        source_unit="{units}",
        target_unit="{units}",
        transform_expr="x",
        allow_negative=True,
    )
    _feed_baseline(detector, flow_neg, count=12, raw_val=-50.0, refs={"shipped_minus_recv": 50.0})
    obs_flip_neg = SignalObservation(
        mapping_id=flow_neg.mapping_id,
        raw_value=50.0,
        source_iri=flow_neg.source_iri,
        source_model_version="1.0.0",
        reference_signals={"shipped_minus_recv": 50.0},
    )
    res_flip_neg = detector.observe(flow_neg, obs_flip_neg)
    assert res_flip_neg.classification == DriftClassification.DRIFT_CONFIRMED
    assert "sign_convention" in res_flip_neg.recommended_scopes

    # 3. Unreferenced jump fails closed as SUSPECT (never silently accepted)
    unref = MappingRecord(
        mapping_id="supplier:unreferenced_metric",
        source_iri="urn:supplier:unref",
        target_iri="urn:assembler:unref",
        source_unit="d",
        target_unit="h",
        transform_expr="x * 24.0",
    )
    _feed_baseline(detector, unref, count=12, raw_val=2.0)
    obs_jump = SignalObservation(
        mapping_id=unref.mapping_id,
        raw_value=48.0,
        source_iri=unref.source_iri,
        source_model_version="1.0.0",
    )
    res_jump = detector.observe(unref, obs_jump)
    assert res_jump.classification == DriftClassification.SUSPECT


def test_rebaseline_after_promotion_prevents_re_quarantine_loop() -> None:
    detector = CrossSignalDriftDetector()
    v1 = _capacity_mapping()
    _feed_baseline(detector, v1, count=15, raw_val=800.0, refs={"delivered_units": 95.0})

    # Drift detected on v1
    res_drift = detector.observe(
        v1,
        SignalObservation(
            mapping_id=v1.mapping_id,
            raw_value=100.0,
            source_iri=v1.source_iri,
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        ),
    )
    assert res_drift.classification == DriftClassification.DRIFT_CONFIRMED

    # Promote v2 (transform_expr="x"), rebaseline preserving semantic mapped baseline
    detector.rebaseline(v1.mapping_id, preserve_mapped_baseline=True)
    v2 = v1.model_copy(update={"version": 2, "source_unit": "{units}/h", "transform_expr": "x"})
    res_after = detector.observe(
        v2,
        SignalObservation(
            mapping_id=v2.mapping_id,
            raw_value=100.0,
            source_iri=v2.source_iri,
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        ),
    )
    assert res_after.classification == DriftClassification.HEALTHY
