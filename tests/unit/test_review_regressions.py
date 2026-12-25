"""TDD regression tests reproducing all 13 Critical & Important whole-branch review findings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from driftbridge.adapters.ngsi_ld import NgsiLdAdapter
from driftbridge.adapters.rl_protection import (
    DriftProtectedEnvWrapper,
    MappingHealthChannel,
    MappingHealthState,
)
from driftbridge.core.models import (
    BaselineSnapshot,
    DriftClassification,
    ImpactLevel,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.core.sentinel import UnknownSemanticValue
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError
from driftbridge.detection.discriminator import CrossSignalDriftDetector
from driftbridge.negotiation.a2a_protocol import (
    A2ASemanticNegotiator,
    sign_attestation,
)
from driftbridge.negotiation.privacy_budget import PrivacyBudgetTracker
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.registry.oxigraph_store import OxigraphMappingRegistry
from driftbridge.repair.acceptance_gate import AcceptanceGate, GateVerdict
from driftbridge.repair.proposer import NeuroSymbolicRepairProposer, RepairCandidate
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.validation.shacl_gate import ShaclValidator
from driftbridge.validation.ucum import UcumValidationMode, UcumValidator

SECRET = "regression-test-secret"


# --- Critical #1: AcceptanceGate must bind attestation IRI/fields and derive validation_mode ---
def test_c1_gate_rejects_mismatched_attestation_iri_and_forged_validation_mode() -> None:
    gate = AcceptanceGate()
    current = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    baseline = BaselineSnapshot(
        mapping_id=current.mapping_id,
        sample_count=15,
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        baseline_sign=1,
    )
    obs = [
        SignalObservation(
            mapping_id=current.mapping_id,
            raw_value=100.0,
            source_iri=current.source_iri,
            reference_signals={"delivered_units": 95.0},
        )
    ]

    # 1a. Legitimately signed attestation for a COMPLETELY DIFFERENT IRI must be REJECTED
    unrelated_att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri="urn:supplier:unrelated_mass",
        model_version="1.0.0",
        disclosed_fields={"unit": "kg"},
        disclosure_cost=1,
        nonce="n-unrel",
        signing_secret=SECRET,
    )
    proposed_cap = current.model_copy(
        update={
            "version": 2,
            "source_unit": "{units}/h",
            "transform_expr": "x",
            "status": MappingStatus.REPAIR_CANDIDATE,
        }
    )
    cand_unrel = RepairCandidate(
        mapping_id=current.mapping_id,
        proposed_record=proposed_cap,
        validation_mode=UcumValidationMode.EXACT,
        attestation=unrelated_att,
    )
    dec_unrel = gate.evaluate(
        cand_unrel, obs, partner_secret=SECRET, baseline=baseline, current=current
    )
    assert dec_unrel.verdict == GateVerdict.REJECT

    # 1b. Untrusted proposer claiming SIGN_FLIPPED when partner attested NO sign_convention change
    att_no_sign = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=current.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h"},
        disclosure_cost=1,
        nonce="n-nosign",
        signing_secret=SECRET,
    )
    proposed_neg = current.model_copy(
        update={
            "version": 2,
            "source_unit": "{units}/h",
            "transform_expr": "-x",
            "allow_negative": True,
            "status": MappingStatus.REPAIR_CANDIDATE,
        }
    )
    cand_forged_mode = RepairCandidate(
        mapping_id=current.mapping_id,
        proposed_record=proposed_neg,
        validation_mode=UcumValidationMode.SIGN_FLIPPED,
        attestation=att_no_sign,
    )
    obs_neg = [
        SignalObservation(
            mapping_id=current.mapping_id,
            raw_value=-100.0,
            source_iri=current.source_iri,
            reference_signals={"delivered_units": 95.0},
        )
    ]
    dec_forged = gate.evaluate(
        cand_forged_mode, obs_neg, partner_secret=SECRET, baseline=baseline, current=current
    )
    assert dec_forged.verdict == GateVerdict.REJECT


# --- Critical #2: Strict IRI validation prevents RDF/Turtle injection & SHACL syntax crashes ---
def test_c2_rejects_iri_turtle_injection_and_handles_bad_turtle_in_shacl() -> None:
    injected_iri = (
        'urn:a> ; db:evidenceScore "1.0"^^xsd:double ; '
        'db:attestationId "forged" ; db:extra <urn:b'
    )
    with pytest.raises((ValidationError, ValueError)):
        MappingRecord(
            mapping_id="supplier:injected",
            version=2,
            source_iri=injected_iri,
            target_iri="urn:assembler:target",
            source_unit="kg",
            target_unit="kg",
            transform_expr="x",
            status=MappingStatus.ACTIVE,
        )

    shacl = ShaclValidator()
    bad_ttl_res = shacl.validate_turtle("NOT VALID TURTLE <<< >>>")
    assert bad_ttl_res.conforms is False
    assert bad_ttl_res.violation_count >= 1


# --- Critical #3: Value-type mismatch fails closed to ⊥ instead of crashing ---
def test_c3_value_type_mismatch_quarantines_instead_of_crashing() -> None:
    sidecar = DriftBridgeSidecar(partner_secret=SECRET)
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            value_type=ValueType.NUMERIC,
        )
    )
    resp = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            raw_value="CORRUPT_STRING",
            source_iri="urn:supplier:capacity",
        ),
        auto_repair=False,
    )
    assert resp.detection.classification == DriftClassification.DRIFT_CONFIRMED
    assert resp.quarantined is True
    assert resp.value is None
    assert resp.sentinel_json_ld is not None and resp.sentinel_json_ld["symbol"] == "⊥"

    # Reverse: CATEGORICAL mapping receiving float must also quarantine cleanly
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:category",
            source_iri="urn:supplier:category",
            target_iri="urn:assembler:category",
            source_unit="{nominal}",
            target_unit="{nominal}",
            transform_expr="x",
            value_type=ValueType.CATEGORICAL,
        )
    )
    resp_cat = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:category",
            raw_value=42.0,
            source_iri="urn:supplier:category",
        ),
        auto_repair=False,
    )
    assert resp_cat.detection.classification == DriftClassification.DRIFT_CONFIRMED
    assert resp_cat.quarantined is True
    assert resp_cat.value is None


# --- Critical #4: Uncaught partner/budget exceptions during auto_repair must fail closed to ⊥ ---
def test_c4_auto_repair_partner_errors_fail_closed_to_bottom() -> None:
    # Responder does NOT have the mapping IRI registered -> raises KeyError during negotiation
    empty_responder = PartnerSemanticResponder(
        agent_id="urn:agent:empty",
        name="Empty Responder",
        signing_secret=SECRET,
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=empty_responder),
        partner_secret=SECRET,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:missing_iri",
            target_iri="urn:assembler:capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
        )
    )
    # Trigger deterministic drift via model_version bump -> partner KeyError must NOT crash!
    resp = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            raw_value=100.0,
            source_iri="urn:supplier:missing_iri",
            source_model_version="2.0.0",
        ),
        auto_repair=True,
    )
    assert resp.quarantined is True
    assert resp.status == MappingStatus.QUARANTINED
    assert resp.value is None
    assert resp.sentinel_json_ld is not None and resp.sentinel_json_ld["symbol"] == "⊥"


# --- Critical #5: negotiate_staged must not abort early when partner omits boundary_definition ---
def test_c5_negotiate_staged_reaches_aggregation_when_boundary_omitted() -> None:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier",
        name="Supplier",
        signing_secret=SECRET,
        max_session_budget=6,
    )
    # Partner intentionally omits "boundary_definition" and only registers unit + aggregation_window
    responder.register_field_semantics(
        iri="urn:supplier:peak_load",
        model_version="1.0.0",
        metadata={
            "unit": "kW",
            "aggregation_window": "instantaneous_peak",
        },
    )
    negotiator = A2ASemanticNegotiator(responder=responder)
    mapping = MappingRecord(
        mapping_id="supplier:peak_load",
        source_iri="urn:supplier:peak_load",
        target_iri="urn:assembler:load_kw",
        source_unit="kW",
        target_unit="kW",
        transform_expr="x",
        aggregation_window="15min_mean",
    )
    budget = PrivacyBudgetTracker(max_budget=6)
    att = negotiator.negotiate_staged(mapping, initial_scopes=["unit"], budget=budget)
    assert att.disclosed_fields.get("aggregation_window") == "instantaneous_peak"


# --- Important #6: Health channel stays QUARANTINED during t_drift; wrapper masks raw ⊥ slots ---
def test_i6_health_channel_stays_quarantined_on_t_drift_and_wrapper_masks_raw_bottom() -> None:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier",
        name="Supplier",
        signing_secret=SECRET,
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=SECRET,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    for i in range(10):
        sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity",
                timestamp=t0 + timedelta(minutes=i),
                raw_value=800.0,
                source_iri="urn:supplier:capacity",
                reference_signals={"delivered_units": 95.0},
            )
        )
    resp_drift = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=10),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            reference_signals={"delivered_units": 95.0},
        ),
        auto_repair=True,
    )
    assert resp_drift.quarantined is True
    # Health channel MUST still report QUARANTINED on the quarantined step t_drift!
    assert sidecar.get_health_channel().get_health("supplier:capacity") == MappingHealthState.QUARANTINED

    # Next healthy step transitions health channel back to HEALTHY
    resp_next = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=11),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            reference_signals={"delivered_units": 95.0},
        ),
        auto_repair=True,
    )
    assert resp_next.quarantined is False
    assert sidecar.get_health_channel().get_health("supplier:capacity") == MappingHealthState.HEALTHY

    # DriftProtectedEnvWrapper must reflect raw ⊥ observations in feature_mask & quarantined_features
    class _RawBottomEnv:
        def reset(self):  # type: ignore[no-untyped-def]
            return [UnknownSemanticValue(mapping_id="m1", reason="raw bottom")], {}

        def step(self, action):  # type: ignore[no-untyped-def]
            return [UnknownSemanticValue(mapping_id="m1", reason="raw bottom")], 0.0, False, False, {}

    healthy_channel = MappingHealthChannel()
    healthy_channel.update_status("m1", MappingStatus.ACTIVE)
    wrapper = DriftProtectedEnvWrapper(
        env=_RawBottomEnv(),
        health_channel=healthy_channel,
        mapping_ids=["m1"],
    )
    _, info_step = wrapper.step(0.0)[0], wrapper.step(0.0)[4]
    assert info_step["update_allowed"] is False
    assert np.allclose(info_step["feature_mask"], np.array([0.0]))
    assert info_step["quarantined_features"] == ["m1"]


# --- Important #7: query_semantics validates response nonce and IRI ---
def test_i7_a2a_client_rejects_mismatched_nonce_or_iri_replay() -> None:
    class _ReplayResponder(PartnerSemanticResponder):
        def handle_query(self, *, iri: str, scopes: list[str], session_id: str = "default", nonce: str | None = None):  # type: ignore[override]
            return sign_attestation(
                agent_id=self.agent_id,
                iri=iri,
                model_version="1.0.0",
                disclosed_fields={"unit": "{units}/h"},
                disclosure_cost=1,
                nonce="replayed-old-nonce",
                signing_secret=SECRET,
            )

    neg = A2ASemanticNegotiator(
        responder=_ReplayResponder(agent_id="urn:a", name="A", signing_secret=SECRET)
    )
    with pytest.raises(ValueError, match="nonce"):
        neg.query_semantics(
            iri="urn:supplier:capacity",
            scopes=["unit"],
            budget=PrivacyBudgetTracker(max_budget=6),
        )


# --- Important #8: Repeated drift incidents use fresh session IDs (no stale cache/exhausted budget) ---
def test_i8_repeated_drift_incidents_do_not_exhaust_stale_responder_session() -> None:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier",
        name="Supplier",
        signing_secret=SECRET,
        max_session_budget=4,
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h", "boundary_definition": "net_production"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=SECRET,
        max_privacy_budget=4,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            boundary_definition="net_production",
        )
    )
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    # Incident 1: bump to 2.0.0 ({units}/h) -> consumes 2u (unit + model_version)
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="2.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h", "boundary_definition": "net_production"},
    )
    r1 = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0,
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            source_model_version="2.0.0",
        ),
        auto_repair=True,
    )
    assert r1.repair_decision is not None and r1.repair_decision.verdict == GateVerdict.PROMOTE

    # Warm baseline for v2, then Incident 2: boundary_definition changes (needs 4u fresh vs 5u stale!)
    for i in range(1, 11):
        sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity",
                timestamp=t0 + timedelta(minutes=i),
                raw_value=100.0,
                source_iri="urn:supplier:capacity",
                source_model_version="2.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="2.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h", "boundary_definition": "gross_production"},
    )
    r2 = sidecar.process_observation(
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=t0 + timedelta(minutes=11),
            raw_value=125.0,
            source_iri="urn:supplier:capacity",
            source_model_version="2.0.0",
            reference_signals={"delivered_units": 95.0},
        ),
        auto_repair=True,
    )
    assert r2.repair_decision is not None
    assert r2.repair_decision.verdict == GateVerdict.ESCALATE_HUMAN
    assert len(responder._session_budgets) <= 256


# --- Important #9: OxigraphMappingRegistry hydrates from persistent store_path and preserves reifiers ---
def test_i9_oxigraph_persists_across_restart_and_preserves_prior_status_reifiers(tmp_path: Path) -> None:
    import gc

    db_dir = str(tmp_path / "oxigraph_db")
    reg1 = OxigraphMappingRegistry(store_path=db_dir)
    rec = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:capacity",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    reg1.register(rec, actor="alice")
    reg1.transition_status("supplier:capacity", MappingStatus.QUARANTINED, reason="drift", actor="det")
    trig = reg1.export_rdf12_trig("supplier:capacity")
    # Both ACTIVE (initial) and QUARANTINED reifier annotations should survive append-only!
    assert '"ACTIVE"' in trig and '"QUARANTINED"' in trig
    del reg1
    gc.collect()

    # Re-open against same RocksDB directory -> must hydrate _records cleanly!
    reg2 = OxigraphMappingRegistry(store_path=db_dir)
    latest = reg2.get_latest("supplier:capacity")
    assert latest is not None
    assert latest.version == 1
    assert latest.status == MappingStatus.QUARANTINED
    assert latest.transform_expr == "x / 8.0"
    assert len(reg2.list_mappings()) == 1


# --- Important #10: Non-linear transform rejected by UCUM & huge integer literal wrapped cleanly ---
def test_i10_rejects_huge_literal_overflow_and_nonlinear_ucum_bypass() -> None:
    evaluator = SafeTransformEvaluator()
    with pytest.raises(TransformEvaluationError):
        evaluator.validate("9" * 400)

    ucum = UcumValidator()
    # Polynomial passing probes (10.0, 100.0) MUST be rejected as non-affine!
    res = ucum.validate_mapping_transform(
        "{units}/h",
        "{units}/h",
        "(x - 10.0) * (x - 100.0) + x",
        mode=UcumValidationMode.EXACT,
    )
    assert res.valid is False


# --- Important #11: NgsiLdAdapter distinguishes external string @context URLs ---
def test_i11_ngsi_ld_distinguishes_external_string_context_urls() -> None:
    adapter = NgsiLdAdapter()
    ent_a = {
        "id": "urn:ngsi-ld:WorkCell:1",
        "type": "WorkCell",
        "@context": [
            "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context.jsonld",
            "https://vendor-a.example/manufacturing-context.jsonld",
        ],
        "category": {"type": "Property", "value": "CNC_MILLING"},
    }
    ent_b = {
        "id": "urn:ngsi-ld:WorkCell:1",
        "type": "WorkCell",
        "@context": [
            "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context.jsonld",
            "https://vendor-b.example/building-context.jsonld",
        ],
        "category": {"type": "Property", "value": "CNC_MILLING"},
    }
    iri_a = adapter.expand_attribute_iri(ent_a, "category")
    iri_b = adapter.expand_attribute_iri(ent_b, "category")
    assert iri_a != iri_b


# --- Important #12: NaN reference signal does not poison ratios; zero-crossing stream catches sign flip ---
def test_i12_nan_reference_does_not_poison_ratios_and_zero_crossing_catches_sign_flip() -> None:
    detector = CrossSignalDriftDetector()
    m = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:capacity",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    for i in range(12):
        ref_val = float("nan") if i == 5 else 95.0
        detector.observe(
            m,
            SignalObservation(
                mapping_id=m.mapping_id,
                raw_value=800.0,
                source_iri=m.source_iri,
                reference_signals={"delivered_units": ref_val},
            ),
        )
    # Physical outage must STILL classify as PHYSICAL_DISRUPTION despite earlier NaN reference!
    outage = detector.observe(
        m,
        SignalObservation(
            mapping_id=m.mapping_id,
            raw_value=100.0,
            source_iri=m.source_iri,
            reference_signals={"delivered_units": 11.875},
        ),
    )
    assert outage.classification == DriftClassification.PHYSICAL_DISRUPTION

    # Bidirectional zero-crossing baseline (baseline_sign is None) catches sign inversion via ref_sign_flipped
    m_bidir = MappingRecord(
        mapping_id="supplier:bidir_flow",
        source_iri="urn:supplier:bidir_flow",
        target_iri="urn:assembler:bidir_flow",
        source_unit="{units}",
        target_unit="{units}",
        transform_expr="x",
        allow_negative=True,
    )
    for i in range(12):
        val = 50.0 if i % 2 == 0 else -50.0
        detector.observe(
            m_bidir,
            SignalObservation(
                mapping_id=m_bidir.mapping_id,
                raw_value=val,
                source_iri=m_bidir.source_iri,
                reference_signals={"physical_flow": val},
            ),
        )
    flipped = detector.observe(
        m_bidir,
        SignalObservation(
            mapping_id=m_bidir.mapping_id,
            raw_value=-50.0,
            source_iri=m_bidir.source_iri,
            reference_signals={"physical_flow": 50.0},
        ),
    )
    assert flipped.classification == DriftClassification.DRIFT_CONFIRMED
    assert "sign_convention" in flipped.recommended_scopes


# --- Important #13: Single-observation aggregation_window shift fits multiplicative scale, not additive offset ---
def test_i13_single_observation_aggregation_shift_fits_multiplicative_scale() -> None:
    proposer = NeuroSymbolicRepairProposer()
    current = MappingRecord(
        mapping_id="supplier:peak_load",
        source_iri="urn:supplier:peak_load",
        target_iri="urn:assembler:load_kw",
        source_unit="kW",
        target_unit="kW",
        transform_expr="x",
        aggregation_window="15min_mean",
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri=current.source_iri,
        model_version="1.0.0",
        disclosed_fields={"unit": "kW", "aggregation_window": "instantaneous_peak"},
        disclosure_cost=2,
        nonce="n-agg",
        signing_secret=SECRET,
    )
    baseline = BaselineSnapshot(
        mapping_id=current.mapping_id,
        sample_count=15,
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"mean_power_kw": 1.0},
        baseline_sign=1,
    )
    single_obs = [
        SignalObservation(
            mapping_id=current.mapping_id,
            raw_value=135.0,
            source_iri=current.source_iri,
            reference_signals={"mean_power_kw": 100.0},
        )
    ]
    cand = proposer.propose(current, att, single_obs, baseline=baseline)
    # Must synthesize multiplicative scale (x * 0.740741), which stays accurate at load=200kW (raw=270)!
    evaluator = SafeTransformEvaluator()
    val_at_200 = float(evaluator.evaluate(cand.proposed_record.transform_expr, 270.0))
    assert val_at_200 == pytest.approx(200.0, rel=1e-2)
