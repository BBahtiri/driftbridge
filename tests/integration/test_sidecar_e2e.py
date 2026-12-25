"""End-to-end integration tests for DriftBridgeSidecar orchestrating R1-R5 (Task 9)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from driftbridge.adapters.rl_protection import MappingHealthState
from driftbridge.core.models import (
    DriftClassification,
    ImpactLevel,
    MappingRecord,
    MappingStatus,
    SignalObservation,
)
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar

SECRET = "e2e-shared-secret"


def _setup_sidecar(impact: ImpactLevel = ImpactLevel.MEDIUM) -> tuple[DriftBridgeSidecar, PartnerSemanticResponder]:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-a",
        name="Supplier A",
        signing_secret=SECRET,
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={
            "unit": "{units}/(8.h)",
            "time_base": "8h",
            "boundary_definition": "net_production",
            "sign_convention": "positive_outflow",
            "aggregation_window": "instantaneous",
        },
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=SECRET,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=impact,
        )
    )
    return sidecar, responder


def test_end_to_end_shift_to_hour_detect_quarantine_negotiate_repair() -> None:
    sidecar, responder = _setup_sidecar(impact=ImpactLevel.MEDIUM)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    # Warm baseline: 12 normal shift-based readings (800 / 8 = 100 units/h)
    for i in range(12):
        resp = sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity",
                timestamp=t0 + timedelta(minutes=i),
                raw_value=800.0,
                source_iri="urn:supplier:capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
        assert resp.quarantined is False
        assert resp.value == pytest.approx(100.0)
        assert resp.mapping_version == 1

    # Unannounced supplier switch: now emits hourly capacity (100 units/h) without warning
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={
            "unit": "{units}/h",
            "time_base": "1h",
            "boundary_definition": "net_production",
            "sign_convention": "positive_outflow",
            "aggregation_window": "instantaneous",
        },
    )

    # Detection step t=12 MUST fail closed (⊥) while negotiating and promoting v2 for t=13
    resp_drift = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=12),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        ),
        auto_repair=True,
    )
    assert resp_drift.quarantined is True
    assert resp_drift.value is None
    assert resp_drift.sentinel_json_ld is not None
    assert resp_drift.sentinel_json_ld["symbol"] == "⊥"
    assert resp_drift.disclosure_units_used <= 3
    assert resp_drift.repair_decision is not None
    assert resp_drift.provenance_envelope.schema_version == "driftbridge.ecosystem.v1"

    # Next step t=13 translates cleanly under promoted v2 (transform_expr="x") -> 100.0!
    resp_recovered = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=13),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        )
    )
    assert resp_recovered.quarantined is False
    assert resp_recovered.mapping_version == 2
    assert resp_recovered.status == MappingStatus.ACTIVE
    assert resp_recovered.value == pytest.approx(100.0)


def test_end_to_end_high_impact_escalation_and_steward_approval() -> None:
    sidecar, responder = _setup_sidecar(impact=ImpactLevel.HIGH)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    for i in range(12):
        sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity",
                timestamp=t0 + timedelta(minutes=i),
                raw_value=800.0,
                source_iri="urn:supplier:capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )

    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )

    resp_esc = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=12),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        ),
        auto_repair=True,
    )
    assert resp_esc.quarantined is True
    assert sidecar.get_mapping_status("supplier:capacity").status == MappingStatus.PENDING_APPROVAL  # type: ignore[union-attr]

    # Subsequent steps remain quarantined (⊥) until human steward approves
    resp_still_pending = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=13),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        )
    )
    assert resp_still_pending.quarantined is True
    assert resp_still_pending.value is None

    promoted = sidecar.approve_repair("supplier:capacity", steward="steward-alice")
    assert promoted.version == 2
    assert promoted.status == MappingStatus.ACTIVE

    resp_after = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=14),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        )
    )
    assert resp_after.quarantined is False
    assert resp_after.value == pytest.approx(100.0)


def test_end_to_end_physical_outage_stays_active_without_quarantine() -> None:
    sidecar, _ = _setup_sidecar(impact=ImpactLevel.MEDIUM)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)

    for i in range(12):
        sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity",
                timestamp=t0 + timedelta(minutes=i),
                raw_value=800.0,
                source_iri="urn:supplier:capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )

    # Genuine 87.5% factory outage (capacity AND deliveries both drop 8x)
    resp = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=12),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 11.875},
        )
    )
    assert resp.detection.classification == DriftClassification.PHYSICAL_DISRUPTION
    assert resp.quarantined is False
    assert resp.status == MappingStatus.ACTIVE
    assert resp.value == pytest.approx(12.5)
    assert sidecar.get_health_channel().get_health("supplier:capacity") == MappingHealthState.HEALTHY
