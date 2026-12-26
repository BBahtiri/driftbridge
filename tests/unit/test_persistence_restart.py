"""Unit tests for v0.3 crash-safe SQLite WAL + Oxigraph restart persistence (Task 1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from driftbridge.core.models import ImpactLevel, MappingRecord, MappingStatus, SignalObservation
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.runtime.state_store import SidecarStateStore


def _make_responder(secret: str, *, drifted: bool = False) -> PartnerSemanticResponder:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-persist",
        name="Supplier Persist Test",
        signing_secret=secret,
    )
    meta = (
        {"unit": "{units}/h", "time_base": "1h"}
        if drifted
        else {"unit": "{units}/(8.h)", "time_base": "8h"}
    )
    responder.register_field_semantics(
        iri="urn:supplier:cost_capacity",
        model_version="1.0.0",
        metadata=meta,
    )
    return responder


def test_sidecar_restart_preserves_pending_approval_provenance_and_baseline(tmp_path: Path) -> None:
    """Mid-approval restart MUST keep PENDING_APPROVAL ticket, PROV-O log, ⊥ quarantine, and baseline."""
    data_dir = tmp_path / "sidecar_data"
    secret = "persist-secret"
    t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
    mid = "supplier:high_impact_cap->assembler:hourly"

    # --- Process 1: Register HIGH-impact mapping, warm baseline, trigger ESCALATE_HUMAN ---
    responder1 = _make_responder(secret, drifted=False)
    sidecar1 = DriftBridgeSidecar(
        data_dir=data_dir,
        negotiator=A2ASemanticNegotiator(responder=responder1),
        partner_secret=secret,
    )
    sidecar1.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:supplier:cost_capacity",
            target_iri="urn:assembler:hourly",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.HIGH,
        )
    )

    for step in range(12):
        resp = sidecar1.process_observation(
            SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=800.0,
                source_iri="urn:supplier:cost_capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
        assert not resp.quarantined

    # Inject unannounced shift-to-hour drift -> HIGH impact escalates to PENDING_APPROVAL
    responder1.register_field_semantics(
        iri="urn:supplier:cost_capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_resp = sidecar1.process_observation(
        SignalObservation(
            mapping_id=mid,
            timestamp=t0 + timedelta(minutes=12),
            raw_value=100.0,
            source_iri="urn:supplier:cost_capacity",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        )
    )
    assert drift_resp.quarantined is True
    assert sidecar1.get_mapping_status(mid).status == MappingStatus.PENDING_APPROVAL  # type: ignore[union-attr]
    assert mid in sidecar1.list_pending_repairs()
    prov_count_before = len(sidecar1.inspect_provenance(mid))
    assert prov_count_before >= 10
    sidecar1.close()

    # --- Process 2: Cold restart pointing at the exact same data_dir ---
    responder2 = _make_responder(secret, drifted=True)
    sidecar2 = DriftBridgeSidecar(
        data_dir=data_dir,
        negotiator=A2ASemanticNegotiator(responder=responder2),
        partner_secret=secret,
    )
    try:
        # 1. Mapping status, pending repair decision, health channel, provenance, and baseline survived!
        status_after = sidecar2.get_mapping_status(mid)
        assert status_after is not None
        assert status_after.status == MappingStatus.PENDING_APPROVAL
        pending_after = sidecar2.list_pending_repairs()
        assert mid in pending_after
        assert pending_after[mid].prospective_record is not None
        assert pending_after[mid].prospective_record.transform_expr == "x"
        assert len(sidecar2.inspect_provenance(mid)) >= prov_count_before
        assert sidecar2.detector.get_baseline_snapshot(mid) is not None

        # 2. Before steward approves, new observations MUST still fail closed to ⊥
        still_q = sidecar2.process_observation(
            SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=13),
                raw_value=100.0,
                source_iri="urn:supplier:cost_capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
        assert still_q.quarantined is True

        # 3. Steward approves pending repair AFTER restart -> promotes v2 cleanly!
        promoted = sidecar2.approve_repair(mid, steward="steward-alice")
        assert promoted.version == 2
        assert promoted.status == MappingStatus.ACTIVE
        assert promoted.transform_expr == "x"
        assert mid not in sidecar2.list_pending_repairs()

        # 4. Subsequent observation translates cleanly with v2 (no re-quarantine loop!)
        ok_resp = sidecar2.process_observation(
            SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=14),
                raw_value=100.0,
                source_iri="urn:supplier:cost_capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
        assert ok_resp.quarantined is False
        assert ok_resp.value == 100.0
    finally:
        sidecar2.close()

    # --- Process 3: Another restart confirms approved v2 stays ACTIVE & pending table stays empty ---
    sidecar3 = DriftBridgeSidecar(data_dir=data_dir, partner_secret=secret)
    try:
        rec3 = sidecar3.get_mapping_status(mid)
        assert rec3 is not None
        assert rec3.version == 2
        assert rec3.status == MappingStatus.ACTIVE
        assert mid not in sidecar3.list_pending_repairs()
    finally:
        sidecar3.close()


def test_state_store_uses_sqlite_wal_mode(tmp_path: Path) -> None:
    store = SidecarStateStore(tmp_path / "state.db")
    try:
        assert store.journal_mode().lower() == "wal"
    finally:
        store.close()
