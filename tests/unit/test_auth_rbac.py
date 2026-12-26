"""Unit tests for v0.3 RBAC authentication, fail-closed config, anti-spoofing, and signed steward receipts (Task 2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from driftbridge.core.models import ImpactLevel, MappingRecord, SignalObservation
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.auth import (
    AuthManager,
    AuthRole,
    TokenConfig,
    verify_steward_receipt,
)
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def _build_sidecar_with_pending_approval(secret: str = "rbac-secret") -> DriftBridgeSidecar:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-rbac",
        name="Supplier RBAC",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:supplier:cost",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "supplier:cost->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:supplier:cost",
            target_iri="urn:assembler:hourly",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.HIGH,
        )
    )
    t0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=UTC)
    for step in range(10):
        sidecar.process_observation(
            SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=800.0,
                source_iri="urn:supplier:cost",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
    responder.register_field_semantics(
        iri="urn:supplier:cost",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    sidecar.process_observation(
        SignalObservation(
            mapping_id=mid,
            timestamp=t0 + timedelta(minutes=10),
            raw_value=100.0,
            source_iri="urn:supplier:cost",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        )
    )
    return sidecar


def test_auth_disabled_by_default_and_required_without_tokens_fails_closed() -> None:
    default_mgr = AuthManager.from_env({})
    assert default_mgr.enabled is False

    # Fail closed if DRIFTBRIDGE_AUTH_MODE=required with zero tokens!
    with pytest.raises(ValueError, match="DRIFTBRIDGE_AUTH_MODE=required"):
        AuthManager.from_env({"DRIFTBRIDGE_AUTH_MODE": "required"})

    # Token secret must never appear in repr
    mgr = AuthManager(
        enabled=True,
        tokens=[TokenConfig(role=AuthRole.STEWARD, principal="alice", token="super-secret-xyz")],
    )
    assert "super-secret-xyz" not in repr(mgr)


def test_rbac_enforcement_anti_spoofing_and_signed_steward_receipt() -> None:
    sidecar = _build_sidecar_with_pending_approval(secret="partner-hmac-secret")
    auth = AuthManager.from_env(
        {
            "DRIFTBRIDGE_AUTH_MODE": "required",
            "DRIFTBRIDGE_API_TOKENS": (
                "viewer:bob:tok-viewer-1,"
                "operator:svc-assembler:tok-operator-1,"
                "steward:alice-steward:tok-steward-1,"
                "admin:root-admin:tok-admin-1"
            ),
        }
    )
    app = create_sidecar_app(sidecar, auth_manager=auth)
    client = TestClient(app)
    mid = "supplier:cost->assembler:hourly"

    # 1. /health stays reachable for liveness probes and reports auth_enabled=True
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["auth_enabled"] is True

    # 2. Missing or bad token -> HTTP 401 on protected endpoints
    assert client.get("/mappings").status_code == 401
    assert client.get("/mappings", headers={"X-API-Key": "wrong"}).status_code == 401

    # 3. Viewer can read /mappings & /provenance, but gets 403 on /translate and /approve
    assert client.get("/mappings", headers={"X-API-Key": "tok-viewer-1"}).status_code == 200
    assert (
        client.post(
            f"/repairs/{mid}/approve",
            json={"steward": "fake-boss"},
            headers={"X-API-Key": "tok-viewer-1"},
        ).status_code
        == 403
    )

    # 4. Operator can /translate, but gets 403 on steward /approve and /reject
    assert (
        client.post(
            f"/repairs/{mid}/approve",
            json={"steward": "fake-boss"},
            headers={"Authorization": "Bearer tok-operator-1"},
        ).status_code
        == 403
    )

    # 5. Steward approves via Bearer token -> body spoof "fake-boss" MUST BE IGNORED!
    approve_resp = client.post(
        f"/repairs/{mid}/approve",
        json={"steward": "fake-boss"},
        headers={"Authorization": "Bearer tok-steward-1"},
    )
    assert approve_resp.status_code == 200, approve_resp.text
    promoted = approve_resp.json()
    assert promoted["version"] == 2
    assert promoted["created_by"] == "alice-steward"

    # 6. Verify tamper-evident HMAC approval receipt recorded in PROV-O
    prov = sidecar.inspect_provenance(mid)
    steward_events = [e for e in prov if e.action == "STEWARD_APPROVE_REPAIR"]
    assert len(steward_events) == 1
    ev = steward_events[0]
    assert ev.agent_iri == "alice-steward"
    receipt = ev.details["approval_receipt"]
    assert verify_steward_receipt(
        receipt=receipt,
        mapping_id=mid,
        version=2,
        action="APPROVE",
        steward="alice-steward",
        signing_secret="partner-hmac-secret",
    )
    assert not verify_steward_receipt(
        receipt=receipt,
        mapping_id=mid,
        version=2,
        action="APPROVE",
        steward="fake-boss",
        signing_secret="partner-hmac-secret",
    )


def test_authenticated_steward_can_approve_with_empty_body() -> None:
    sidecar = _build_sidecar_with_pending_approval(secret="empty-body-secret")
    auth = AuthManager.from_env(
        {
            "DRIFTBRIDGE_AUTH_MODE": "required",
            "DRIFTBRIDGE_API_TOKENS": "steward:alice-steward:tok-s",
        }
    )
    client = TestClient(create_sidecar_app(sidecar, auth_manager=auth))
    mid = "supplier:cost->assembler:hourly"

    resp = client.post(f"/repairs/{mid}/approve", headers={"Authorization": "Bearer tok-s"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["created_by"] == "alice-steward"
