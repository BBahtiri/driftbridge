"""Integration tests for FastAPI sidecar HTTP server and Typer CLI (Task 9)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from driftbridge.cli import app as cli_app
from driftbridge.core.models import MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def test_fastapi_sidecar_endpoints() -> None:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-a",
        name="Supplier A",
        signing_secret="api-secret",
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret="api-secret",
    )
    app = create_sidecar_app(sidecar)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/health").json()["status"] == "ok"

        rec = MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
        )
        reg = client.post("/mappings", json=rec.model_dump(mode="json"))
        assert reg.status_code == 200
        assert reg.json()["mapping_id"] == "supplier:capacity"

        listed = client.get("/mappings")
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        tr = client.post(
            "/translate",
            json={
                "mapping_id": "supplier:capacity",
                "raw_value": 800.0,
                "source_iri": "urn:supplier:capacity",
                "source_model_version": "1.0.0",
                "reference_signals": {"delivered_units": 95.0},
            },
        )
        assert tr.status_code == 200
        assert tr.json()["value"] == 100.0
        assert tr.json()["quarantined"] is False

        prov = client.get("/provenance/supplier:capacity")
        assert prov.status_code == 200
        assert len(prov.json()) >= 1


def test_cli_validate_and_demo_commands() -> None:
    runner = CliRunner()
    res_val = runner.invoke(
        cli_app,
        ["validate", "--source-unit", "{units}/(8.h)", "--target-unit", "{units}/h", "--expr", "x / 8.0"],
    )
    assert res_val.exit_code == 0, res_val.stdout
    assert "VALID" in res_val.stdout.upper()

    res_demo = runner.invoke(cli_app, ["demo"])
    assert res_demo.exit_code == 0, res_demo.stdout
    assert "⊥" in res_demo.stdout or "QUARANTINED" in res_demo.stdout.upper()
