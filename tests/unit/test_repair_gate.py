"""Unit tests for R4 Neuro-Symbolic Repair Proposer, Shadow Replay, and Acceptance Gate (Task 6)."""

from __future__ import annotations

from datetime import UTC, datetime

from driftbridge.core.models import (
    BaselineSnapshot,
    ImpactLevel,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.negotiation.a2a_protocol import sign_attestation
from driftbridge.repair.acceptance_gate import AcceptanceGate, GateVerdict
from driftbridge.repair.proposer import NeuroSymbolicRepairProposer
from driftbridge.validation.shacl_gate import ShaclValidator

SECRET = "gate-test-secret"


def _make_obs(
    mapping_id: str,
    raw_value: float | str,
    source_iri: str,
    refs: dict[str, float] | None = None,
    version: str = "1.0.0",
    context_iri: str | None = None,
) -> list[SignalObservation]:
    return [
        SignalObservation(
            mapping_id=mapping_id,
            timestamp=datetime(2026, 12, 25, 12, i, 0, tzinfo=UTC),
            raw_value=raw_value,
            source_iri=source_iri,
            source_model_version=version,
            context_iri=context_iri,
            reference_signals=dict(refs or {}),
        )
        for i in range(5)
    ]


def test_gate_promotes_valid_attested_unit_and_sign_and_categorical_repairs() -> None:
    proposer = NeuroSymbolicRepairProposer()
    gate = AcceptanceGate()
    shacl = ShaclValidator()

    # 1. S01 unit shift: {units}/(8.h) -> {units}/h (x / 8 -> x)
    v1_cap = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        impact_level=ImpactLevel.MEDIUM,
    )
    att_cap = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1_cap.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h", "time_base": "1h"},
        disclosure_cost=2,
        nonce="n1",
        signing_secret=SECRET,
    )
    baseline_cap = BaselineSnapshot(
        mapping_id=v1_cap.mapping_id,
        sample_count=15,
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        baseline_sign=1,
    )
    obs_cap = _make_obs(v1_cap.mapping_id, 100.0, v1_cap.source_iri, {"delivered_units": 95.0})
    cand_cap = proposer.propose(v1_cap, att_cap, obs_cap, baseline=baseline_cap)
    dec_cap = gate.evaluate(cand_cap, obs_cap, partner_secret=SECRET, baseline=baseline_cap)

    assert dec_cap.verdict == GateVerdict.PROMOTE, dec_cap.reasons
    assert dec_cap.valid_sem is True
    assert dec_cap.safe_op is True
    assert dec_cap.evidence.composite_score >= 0.85
    assert dec_cap.prospective_record is not None
    assert dec_cap.prospective_record.status == MappingStatus.ACTIVE
    assert shacl.validate_mapping(dec_cap.prospective_record).conforms is True

    # 2. S09 sign inversion: allow_negative=True, -x
    v1_flow = MappingRecord(
        mapping_id="supplier:net_flow",
        source_iri="urn:supplier:net_flow",
        target_iri="urn:assembler:net_flow",
        source_unit="{units}",
        target_unit="{units}",
        transform_expr="x",
        allow_negative=True,
        sign_convention="positive_export",
        impact_level=ImpactLevel.MEDIUM,
    )
    att_flow = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1_flow.source_iri,
        model_version="1.0.0",
        disclosed_fields={"sign_convention": "positive_import", "unit": "{units}"},
        disclosure_cost=2,
        nonce="n2",
        signing_secret=SECRET,
    )
    baseline_flow = BaselineSnapshot(
        mapping_id=v1_flow.mapping_id,
        sample_count=15,
        mapped_median=50.0,
        mapped_mad=1.0,
        mapped_min=45.0,
        mapped_max=55.0,
        ref_ratios={"shipped_minus_recv": 1.0},
        baseline_sign=1,
    )
    obs_flow = _make_obs(v1_flow.mapping_id, -50.0, v1_flow.source_iri, {"shipped_minus_recv": 50.0})
    cand_flow = proposer.propose(v1_flow, att_flow, obs_flow, baseline=baseline_flow)
    dec_flow = gate.evaluate(cand_flow, obs_flow, partner_secret=SECRET, baseline=baseline_flow)
    assert dec_flow.verdict == GateVerdict.PROMOTE, dec_flow.reasons
    assert dec_flow.prospective_record is not None
    assert dec_flow.prospective_record.transform_expr == "-x"

    # 3. S07 categorical IRI collision repair
    v1_cat = MappingRecord(
        mapping_id="supplier:category",
        source_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
        target_iri="urn:assembler:category",
        source_unit="{nominal}",
        target_unit="{nominal}",
        transform_expr="x",
        value_type=ValueType.CATEGORICAL,
        expected_context_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
        impact_level=ImpactLevel.LOW,
    )
    att_cat = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1_cat.source_iri,
        model_version="1.0.0",
        disclosed_fields={
            "iri_canonical": "https://smartdatamodels.org/dataModel.ManufacturingV2/category",
            "model_version": "1.0.0",
        },
        disclosure_cost=2,
        nonce="n3",
        signing_secret=SECRET,
    )
    obs_cat = _make_obs(
        v1_cat.mapping_id,
        "CNC_MILLING",
        "https://smartdatamodels.org/dataModel.ManufacturingV2/category",
        context_iri="https://smartdatamodels.org/dataModel.ManufacturingV2/category",
    )
    cand_cat = proposer.propose(v1_cat, att_cat, obs_cat, baseline=None)
    dec_cat = gate.evaluate(cand_cat, obs_cat, partner_secret=SECRET, baseline=None)
    assert dec_cat.verdict == GateVerdict.PROMOTE, dec_cat.reasons
    assert dec_cat.prospective_record is not None
    assert (
        dec_cat.prospective_record.expected_context_iri
        == "https://smartdatamodels.org/dataModel.ManufacturingV2/category"
    )


def test_gate_escalates_boundary_shift_and_high_impact_repairs() -> None:
    proposer = NeuroSymbolicRepairProposer()
    gate = AcceptanceGate()

    # S05 boundary shift -> DIMENSIONALITY_ONLY -> s_unit_exact == 0.0 -> E <= 0.80 -> ESCALATE_HUMAN
    v1_avail = MappingRecord(
        mapping_id="supplier:availability",
        source_iri="urn:supplier:availability",
        target_iri="urn:assembler:availability",
        source_unit="%",
        target_unit="%",
        transform_expr="x",
        boundary_definition="includes_scheduled_maintenance",
        impact_level=ImpactLevel.MEDIUM,
    )
    att_avail = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1_avail.source_iri,
        model_version="1.0.0",
        disclosed_fields={
            "unit": "%",
            "boundary_definition": "excludes_scheduled_maintenance",
        },
        disclosure_cost=3,
        nonce="n4",
        signing_secret=SECRET,
    )
    baseline_avail = BaselineSnapshot(
        mapping_id=v1_avail.mapping_id,
        sample_count=15,
        mapped_median=80.0,
        mapped_mad=0.5,
        mapped_min=78.0,
        mapped_max=82.0,
        ref_ratios={"uptime_sensor_pct": 1.0},
        baseline_sign=1,
    )
    obs_avail = _make_obs(v1_avail.mapping_id, 95.0, v1_avail.source_iri, {"uptime_sensor_pct": 80.0})
    cand_avail = proposer.propose(v1_avail, att_avail, obs_avail, baseline=baseline_avail)
    dec_avail = gate.evaluate(cand_avail, obs_avail, partner_secret=SECRET, baseline=baseline_avail)
    assert dec_avail.valid_sem is True
    assert dec_avail.safe_op is True
    assert dec_avail.evidence.unit_exact_score == 0.0
    assert dec_avail.verdict == GateVerdict.ESCALATE_HUMAN

    # S10 HIGH impact unit cost shift -> ESCALATE_HUMAN even when evidence >= 0.85
    v1_cost = MappingRecord(
        mapping_id="supplier:unit_cost",
        source_iri="urn:supplier:unit_cost",
        target_iri="urn:assembler:unit_cost",
        source_unit="USD/{unit}",
        target_unit="USD/{unit}",
        transform_expr="x",
        impact_level=ImpactLevel.HIGH,
    )
    att_cost = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1_cost.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "USD/(100.{unit})"},
        disclosure_cost=1,
        nonce="n5",
        signing_secret=SECRET,
    )
    baseline_cost = BaselineSnapshot(
        mapping_id=v1_cost.mapping_id,
        sample_count=15,
        mapped_median=12.5,
        mapped_mad=0.1,
        mapped_min=12.0,
        mapped_max=13.0,
        ref_ratios={"invoice_total_per_unit": 1.0},
        baseline_sign=1,
    )
    obs_cost = _make_obs(v1_cost.mapping_id, 1250.0, v1_cost.source_iri, {"invoice_total_per_unit": 12.5})
    cand_cost = proposer.propose(v1_cost, att_cost, obs_cost, baseline=baseline_cost)
    dec_cost = gate.evaluate(cand_cost, obs_cost, partner_secret=SECRET, baseline=baseline_cost)
    assert dec_cost.valid_sem is True
    assert dec_cost.safe_op is True
    assert dec_cost.verdict == GateVerdict.ESCALATE_HUMAN


def test_gate_rejects_tampered_attestation() -> None:
    proposer = NeuroSymbolicRepairProposer()
    gate = AcceptanceGate()
    v1 = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h"},
        disclosure_cost=1,
        nonce="n6",
        signing_secret=SECRET,
    )
    # Tamper with disclosed field after signing!
    tampered = att.model_copy(update={"disclosed_fields": {"unit": "{units}/h", "tampered": "yes"}})
    obs = _make_obs(v1.mapping_id, 100.0, v1.source_iri, {"delivered_units": 95.0})
    baseline = BaselineSnapshot(
        mapping_id=v1.mapping_id,
        sample_count=15,
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        baseline_sign=1,
    )
    cand = proposer.propose(v1, tampered, obs, baseline=baseline)
    dec = gate.evaluate(cand, obs, partner_secret=SECRET, baseline=baseline)
    assert dec.verdict == GateVerdict.REJECT
    assert any("attestation" in r.lower() for r in dec.reasons)


def test_gate_rejects_ucum_incompatible_or_unsafe_shadow_replay() -> None:
    gate = AcceptanceGate()
    proposer = NeuroSymbolicRepairProposer()
    v1 = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=v1.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h"},
        disclosure_cost=1,
        nonce="n7",
        signing_secret=SECRET,
    )
    baseline = BaselineSnapshot(
        mapping_id=v1.mapping_id,
        sample_count=15,
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        baseline_sign=1,
    )
    obs = _make_obs(v1.mapping_id, 100.0, v1.source_iri, {"delivered_units": 95.0})
    cand = proposer.propose(v1, att, obs, baseline=baseline)
    bad_cand = cand.model_copy(
        update={
            "proposed_record": cand.proposed_record.model_copy(
                update={"transform_expr": "x * 100.0"}
            )
        }
    )
    dec = gate.evaluate(bad_cand, obs, partner_secret=SECRET, baseline=baseline)
    assert dec.verdict == GateVerdict.REJECT
    assert dec.valid_sem is False or dec.safe_op is False
