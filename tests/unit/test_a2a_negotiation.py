"""Unit tests for R4 staged A2A v1.2 partial-disclosure negotiator and privacy budget (Task 5)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from driftbridge.core.models import MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator, verify_attestation
from driftbridge.negotiation.privacy_budget import (
    PrivacyBudgetExceededError,
    PrivacyBudgetTracker,
    ScopeViolationError,
)
from driftbridge.negotiation.responder import PartnerSemanticResponder

SECRET = "test-partner-secret-key"


def _build_responder() -> PartnerSemanticResponder:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-a",
        name="Supplier A Semantic Responder",
        signing_secret=SECRET,
        max_session_budget=6,
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={
            "unit": "{units}/h",
            "time_base": "1h",
            "boundary_definition": "net_production",
            "sign_convention": "positive_outflow",
            "iri_canonical": "urn:supplier:capacity",
            "aggregation_window": "instantaneous",
            "proprietary_margin_formula": "DO_NOT_DISCLOSE",
        },
    )
    responder.register_field_semantics(
        iri="urn:supplier:availability",
        model_version="1.0.0",
        metadata={
            "unit": "%",
            "time_base": "none",
            "boundary_definition": "excludes_scheduled_maintenance",
            "sign_convention": "positive_outflow",
            "iri_canonical": "urn:supplier:availability",
            "aggregation_window": "instantaneous",
        },
    )
    return responder


def test_scoped_a2a_query_returns_valid_signed_attestation() -> None:
    responder = _build_responder()
    negotiator = A2ASemanticNegotiator(responder=responder)
    budget = PrivacyBudgetTracker(max_budget=6)

    att = negotiator.query_semantics(
        iri="urn:supplier:capacity",
        scopes=["unit", "time_base"],
        budget=budget,
    )
    assert verify_attestation(att, SECRET) is True
    assert verify_attestation(att, "wrong-secret") is False
    assert budget.spent == 2
    assert set(att.disclosed_fields.keys()) == {"unit", "time_base"}
    assert att.disclosed_fields["unit"] == "{units}/h"
    assert "proprietary_margin_formula" not in att.disclosed_fields


def test_staged_negotiation_stops_early_on_unit_drift_and_escalates_scope_on_boundary_drift() -> None:
    responder = _build_responder()
    negotiator = A2ASemanticNegotiator(responder=responder)

    # S01-like unit shift stops at Stage 1 (2 units spent)
    cap_mapping = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    budget_s01 = PrivacyBudgetTracker(max_budget=6)
    att_cap = negotiator.negotiate_staged(
        cap_mapping,
        initial_scopes=["unit", "time_base"],
        budget=budget_s01,
    )
    assert verify_attestation(att_cap, SECRET) is True
    assert att_cap.disclosed_fields["unit"] == "{units}/h"
    assert budget_s01.spent == 2

    # S05-like boundary shift: Stage 1 unit unchanged -> escalates to Stage 2 boundary_definition
    avail_mapping = MappingRecord(
        mapping_id="supplier:availability",
        source_iri="urn:supplier:availability",
        target_iri="urn:assembler:availability",
        source_unit="%",
        target_unit="%",
        transform_expr="x",
        boundary_definition="includes_scheduled_maintenance",
    )
    budget_s05 = PrivacyBudgetTracker(max_budget=6)
    att_avail = negotiator.negotiate_staged(
        avail_mapping,
        initial_scopes=["unit", "time_base"],
        budget=budget_s05,
    )
    assert verify_attestation(att_avail, SECRET) is True
    assert att_avail.disclosed_fields["boundary_definition"] == "excludes_scheduled_maintenance"
    assert budget_s05.spent <= 4

    # Compound S12 sharing ONE max_budget=6 across both capacity and availability stays <= 6
    shared_budget = PrivacyBudgetTracker(max_budget=6)
    att1 = negotiator.negotiate_staged(
        cap_mapping, initial_scopes=["unit", "time_base"], budget=shared_budget, session_id="s12"
    )
    att2 = negotiator.negotiate_staged(
        avail_mapping, initial_scopes=["unit"], budget=shared_budget, session_id="s12"
    )
    assert verify_attestation(att1, SECRET) and verify_attestation(att2, SECRET)
    assert shared_budget.spent <= 6


def test_privacy_budget_blocks_overdisclosure() -> None:
    responder = _build_responder()
    negotiator = A2ASemanticNegotiator(responder=responder)
    budget = PrivacyBudgetTracker(max_budget=3)

    with pytest.raises(ScopeViolationError):
        negotiator.query_semantics(
            iri="urn:supplier:capacity",
            scopes=["full_ontology"],
            budget=budget,
        )

    # Server-side responder also rejects unauthorized scopes directly
    with pytest.raises(ScopeViolationError):
        responder.handle_query(
            iri="urn:supplier:capacity",
            scopes=["proprietary_margin_formula"],
            session_id="direct-1",
        )

    # Exceeding budget raises PrivacyBudgetExceededError
    negotiator.query_semantics(
        iri="urn:supplier:capacity",
        scopes=["unit", "time_base"],
        budget=budget,
    )
    with pytest.raises(PrivacyBudgetExceededError):
        negotiator.query_semantics(
            iri="urn:supplier:capacity",
            scopes=["boundary_definition"],
            budget=budget,
        )


def test_http_a2a_jsonrpc_and_agent_card_roundtrip() -> None:
    responder = _build_responder()
    app = FastAPI()
    app.include_router(responder.create_router())

    with TestClient(app) as client:
        card_resp = client.get("/.well-known/agent-card.json")
        assert card_resp.status_code == 200
        card = card_resp.json()
        assert card["protocol_version"] == "1.2"
        assert "semantic_metadata_query" in card["skills"]

        negotiator = A2ASemanticNegotiator(endpoint_url="http://testserver/a2a", http_client=client)
        discovered = negotiator.discover_agent_card()
        assert discovered.protocol_version == "1.2"

        budget = PrivacyBudgetTracker(max_budget=6)
        att = negotiator.query_semantics(
            iri="urn:supplier:capacity",
            scopes=["unit", "time_base"],
            budget=budget,
            session_id="http-sess-1",
        )
        assert verify_attestation(att, SECRET) is True
        assert att.disclosed_fields["unit"] == "{units}/h"
        assert budget.spent == 2
