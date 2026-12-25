"""Integration tests verifying docker/supplier_app.py endpoints and BaSyx AAS + A2A wire contract."""

from __future__ import annotations

from fastapi.testclient import TestClient

from docker.supplier_app import app as supplier_app
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator, verify_attestation
from driftbridge.negotiation.privacy_budget import PrivacyBudgetTracker


def test_docker_supplier_app_telemetry_drift_injection_and_a2a() -> None:
    with TestClient(supplier_app) as client:
        assert client.get("/health").status_code == 200
        client.post("/inject-drift", json={"mode": "reset"})

        t1 = client.get("/aas/telemetry").json()
        assert t1["raw_value"] == 800.0
        assert t1["source_unit"] is None  # Unannounced drift wire format

        inj = client.post("/inject-drift", json={"mode": "shift_to_hour"})
        assert inj.status_code == 200
        t2 = client.get("/aas/telemetry").json()
        assert t2["raw_value"] == 100.0
        assert t2["reference_signals"]["delivered_units"] == 95.0

        neg = A2ASemanticNegotiator(endpoint_url="http://testserver/a2a", http_client=client)
        card = neg.discover_agent_card()
        assert card.protocol_version == "1.2"
        budget = PrivacyBudgetTracker(max_budget=6)
        att = neg.query_semantics(
            iri="urn:supplier:submodel:capacity#value",
            scopes=["unit", "time_base"],
            budget=budget,
        )
        assert verify_attestation(att, "driftbridge-shared-secret") is True
        assert att.disclosed_fields["unit"] == "{units}/h"
        client.post("/inject-drift", json={"mode": "reset"})
