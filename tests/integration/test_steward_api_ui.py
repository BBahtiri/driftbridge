"""Integration tests for Steward Governance Console (/ui), /repairs/pending, and CLI sidecar wiring (Task 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from driftbridge.core.models import ImpactLevel, MappingRecord, SignalObservation
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.auth import AuthManager
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.runtime.steward_ui import render_steward_console_html


def test_steward_console_ui_is_self_contained_and_xss_safe() -> None:
    html = render_steward_console_html()
    assert "DriftBridge" in html
    assert "Steward Governance Console" in html
    # Zero external CDN dependencies (air-gapped OT network compatible)
    assert "https://cdn." not in html
    assert "https://unpkg.com" not in html
    # Uses explicit HTML escaping / textContent, never raw unescaped interpolation
    assert "escapeHtml" in html


def test_repairs_pending_endpoint_and_ui_route_work_with_and_without_auth(tmp_path: Path) -> None:
    secret = "ui-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:ui-supplier",
        name="UI Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:supplier:avail",
        model_version="1.0.0",
        metadata={"unit": "%", "boundary_definition": "excludes_planned_maintenance"},
    )
    sidecar = DriftBridgeSidecar(
        data_dir=tmp_path / "ui_data",
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "supplier:avail->assembler:oee"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:supplier:avail",
            target_iri="urn:assembler:oee",
            source_unit="%",
            target_unit="%",
            transform_expr="x",
            boundary_definition="excludes_planned_maintenance",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    t0 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
    for step in range(10):
        sidecar.process_observation(
            SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=90.0,
                source_iri="urn:supplier:avail",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 90.0},
            )
        )
    # Boundary shift -> ESCALATE_HUMAN -> PENDING_APPROVAL
    responder.register_field_semantics(
        iri="urn:supplier:avail",
        model_version="1.0.0",
        metadata={"unit": "%", "boundary_definition": "includes_planned_maintenance"},
    )
    sidecar.process_observation(
        SignalObservation(
            mapping_id=mid,
            timestamp=t0 + timedelta(minutes=10),
            raw_value=75.0,
            source_iri="urn:supplier:avail",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 90.0},
        )
    )

    auth = AuthManager.from_env(
        {
            "DRIFTBRIDGE_AUTH_MODE": "required",
            "DRIFTBRIDGE_API_TOKENS": "viewer:v1:tok-v,steward:s1:tok-s",
        }
    )
    app = create_sidecar_app(sidecar, auth_manager=auth)
    client = TestClient(app)

    # /ui static console shell is served cleanly so steward can enter their token in the UI bar
    ui_resp = client.get("/ui")
    assert ui_resp.status_code == 200
    assert "text/html" in ui_resp.headers.get("content-type", "")
    assert "Steward Governance Console" in ui_resp.text

    # /repairs/pending requires at least VIEWER role when auth is enabled
    assert client.get("/repairs/pending").status_code == 401
    pending_resp = client.get("/repairs/pending", headers={"X-API-Key": "tok-v"})
    assert pending_resp.status_code == 200
    items = pending_resp.json()
    assert len(items) == 1
    assert items[0]["mapping_id"] == mid
    assert items[0]["current_record"]["transform_expr"] == "x"
    assert items[0]["decision"]["verdict"] == "ESCALATE_HUMAN"
    assert items[0]["decision"]["prospective_record"]["boundary_definition"] == "includes_planned_maintenance"

    # Steward rejects via API -> pending queue clears and mapping stays QUARANTINED
    rej = client.post(
        f"/repairs/{mid}/reject",
        json={"reason": "Verify maintenance SLA first"},
        headers={"X-API-Key": "tok-s"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "QUARANTINED"
    assert client.get("/repairs/pending", headers={"X-API-Key": "tok-v"}).json() == []
    sidecar.close()
