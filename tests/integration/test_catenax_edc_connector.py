"""End-to-end integration tests for the Catena-X EDC v3 Dataspace connector."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from driftbridge.adapters.samm_catenax import SammAspectAdapter
from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.catenax_edc import (
    CatenaXEdcConnector,
    EdcAssetBinding,
    EdcNegotiationError,
    EndpointDataReference,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def _build_sync_client_for_asgi(app: FastAPI, *, base_url: str) -> httpx.Client:
    test_client = TestClient(app)

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii")
        resp = test_client.request(
            method=request.method,
            url=path,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            content=resp.content,
            request=request,
        )

    return httpx.Client(transport=httpx.MockTransport(_handler), base_url=base_url)


def _create_mock_edc_v3_app(
    *,
    api_key: str,
    edr_token: str,
    state_box: dict[str, Any],
) -> FastAPI:
    """Faithful in-process EDC v3 Management API + Data Plane HTTP Pull server."""
    app = FastAPI(title="Mock Catena-X EDC v3")
    samm = SammAspectAdapter()

    def _check_mgmt_key(x_api_key: str | None) -> None:
        if x_api_key != api_key:
            raise HTTPException(status_code=401, detail="Invalid EDC management API key")

    @app.post("/management/v3/catalog/request")
    def catalog_request(
        body: dict[str, Any],
        x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
    ) -> dict[str, Any]:
        _check_mgmt_key(x_api_key)
        state_box["catalog_calls"] += 1
        if state_box.get("empty_catalog"):
            return {"@type": "dcat:Catalog", "dcat:dataset": []}
        return {
            "@type": "dcat:Catalog",
            "dcat:dataset": [
                {
                    "@id": "asset-week-capacity",
                    "@type": "dcat:Dataset",
                    "odrl:hasPolicy": {
                        "@id": "offer-week-capacity-v1",
                        "@type": "odrl:Offer",
                        "odrl:permission": [{"odrl:action": "USE"}],
                    },
                }
            ],
        }

    @app.post("/management/v3/contractnegotiations")
    def start_negotiation(
        body: dict[str, Any],
        x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
    ) -> dict[str, Any]:
        _check_mgmt_key(x_api_key)
        state_box["negotiation_starts"] += 1
        return {"@id": "neg-001", "@type": "IdResponse"}

    @app.get("/management/v3/contractnegotiations/{neg_id}")
    def get_negotiation(
        neg_id: str,
        x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
    ) -> dict[str, Any]:
        _check_mgmt_key(x_api_key)
        state_box["negotiation_polls"] += 1
        if state_box.get("terminate_negotiation"):
            return {"@id": neg_id, "state": "TERMINATED", "errorDetail": "Policy rejected"}
        if state_box["negotiation_polls"] == 1:
            return {"@id": neg_id, "state": "REQUESTED"}
        return {
            "@id": neg_id,
            "state": "FINALIZED",
            "contractAgreementId": "agr-catenax-001",
        }

    @app.post("/management/v3/edrs")
    def request_edr(
        body: dict[str, Any],
        x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
    ) -> dict[str, Any]:
        _check_mgmt_key(x_api_key)
        assert body["contractId"] == "agr-catenax-001"
        state_box["edr_requests"] += 1
        return {"@id": "tp-edr-001", "@type": "IdResponse"}

    @app.get("/management/v3/edrs/{transfer_id}/dataaddress")
    def get_edr_dataaddress(
        transfer_id: str,
        x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
    ) -> dict[str, Any]:
        _check_mgmt_key(x_api_key)
        assert transfer_id == "tp-edr-001"
        return {
            "@type": "DataAddress",
            "endpoint": "http://edc.local/dataplane/aspect/week_capacity",
            "authKey": "Authorization",
            "authCode": edr_token,
        }

    @app.get("/dataplane/aspect/week_capacity")
    def dataplane_aspect(
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        if authorization != edr_token:
            raise HTTPException(status_code=403, detail="Invalid EDR token")
        return samm.build_aspect_payload(
            aspect_urn=state_box["aspect_urn"],
            property_name="week_capacity",
            value=state_box["value"],
            unit=state_box["unit"],
            catenax_id="urn:uuid:bpn-tier1-supplier",
        )

    return app


def test_edr_and_connector_repr_redact_secrets() -> None:
    edr = EndpointDataReference(
        transfer_process_id="tp-1",
        asset_id="asset-1",
        endpoint="https://dataplane.example/aspect",
        auth_key="Authorization",
        auth_code="Bearer SUPER-SECRET-EDR-JWT-999",
        agreement_id="agr-1",
    )
    assert "SUPER-SECRET-EDR-JWT-999" not in repr(edr)
    assert "SUPER-SECRET-EDR-JWT-999" not in str(edr)

    sidecar = DriftBridgeSidecar()
    conn = CatenaXEdcConnector(
        management_url="https://edc.example/management",
        target=InProcessSidecarTarget(sidecar),
        api_key="SUPER-SECRET-MGMT-KEY-888",
    )
    assert "SUPER-SECRET-MGMT-KEY-888" not in repr(conn)


def test_catenax_edc_v3_full_flow_catalog_negotiate_edr_samm_drift_and_repair() -> None:
    """Full EDC v3 flow: Catalog -> Negotiation -> EDR -> SAMM v2 warm -> SAMM v3 drift -> ⊥ -> A2A promote."""
    secret = "catenax-partner-secret"
    samm_iri = "urn:samm:io.catenax.week_capacity#week_capacity"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:bpnl-tier1",
        name="Catena-X Tier-1 Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri=samm_iri,
        model_version="2.0.0",
        metadata={"unit": "{units}/wk", "time_base": "7d"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "catenax:week_capacity->oem:daily_capacity"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri=samm_iri,
            target_iri="urn:oem:daily_capacity",
            source_model_version="2.0.0",
            source_unit="{units}/wk",
            target_unit="{units}/d",
            transform_expr="x / 7.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )

    state_box: dict[str, Any] = {
        "catalog_calls": 0,
        "negotiation_starts": 0,
        "negotiation_polls": 0,
        "edr_requests": 0,
        "aspect_urn": "urn:samm:io.catenax.week_capacity:2.0.0#WeekCapacity",
        "value": 700.0,
        "unit": "{units}/wk",
    }
    edc_app = _create_mock_edc_v3_app(
        api_key="edc-mgmt-test-key",
        edr_token="Bearer edr-jwt-ephemeral-token",
        state_box=state_box,
    )
    http_client = _build_sync_client_for_asgi(edc_app, base_url="http://edc.local")
    connector = CatenaXEdcConnector(
        management_url="http://edc.local/management",
        target=InProcessSidecarTarget(sidecar),
        api_key="edc-mgmt-test-key",
        client=http_client,
        negotiation_poll_interval_s=0.0,
    )
    binding = EdcAssetBinding(
        mapping_id=mid,
        asset_id="asset-week-capacity",
        counter_party_address="http://provider-edc.local/api/v1/dsp",
        counter_party_id="BPNL00000003SUPP",
        property_name="week_capacity",
        target_unit="{units}/d",
        include_unit_tag=False,
    )

    # 1. Warm 10 polls under SAMM 2.0.0 (700/wk -> 100/d); EDR negotiated ONCE and cached!
    for _ in range(10):
        outcome, consumer_aspect = connector.poll_binding(
            binding, reference_signals={"shipped_daily": 98.0}
        )
        assert outcome.quarantined is False
        assert outcome.value == pytest.approx(100.0)
        assert consumer_aspect["semanticStatus"] == "ACTIVE"
        assert consumer_aspect["properties"]["week_capacity"]["value"] == pytest.approx(100.0)

    assert state_box["catalog_calls"] == 1
    assert state_box["negotiation_starts"] == 1
    assert state_box["edr_requests"] == 1

    # 2. Supplier upgrades SAMM Aspect 2.0.0 -> 3.0.0 reporting daily units (100/d) instead of weekly (700/wk)
    state_box["aspect_urn"] = "urn:samm:io.catenax.week_capacity:3.0.0#WeekCapacity"
    state_box["value"] = 100.0
    state_box["unit"] = "{units}/d"
    responder.register_field_semantics(
        iri=samm_iri,
        model_version="3.0.0",
        metadata={"unit": "{units}/d", "time_base": "1d"},
    )

    drift_outcome, drift_aspect = connector.poll_binding(
        binding, reference_signals={"shipped_daily": 98.0}
    )
    assert drift_outcome.quarantined is True
    assert drift_outcome.value is None
    assert drift_aspect["semanticStatus"] == "QUARANTINED_BOTTOM"
    assert drift_aspect["properties"]["week_capacity"]["value"]["symbol"] == "⊥"

    # 3. Auto-repair promoted v2 (identity x for {units}/d -> {units}/d): next poll resumes ACTIVE at 100.0!
    rec_outcome, rec_aspect = connector.poll_binding(
        binding, reference_signals={"shipped_daily": 98.0}
    )
    assert rec_outcome.quarantined is False
    assert rec_outcome.mapping_version == 2
    assert rec_outcome.value == pytest.approx(100.0)
    assert rec_aspect["semanticStatus"] == "ACTIVE"
    assert rec_aspect["properties"]["week_capacity"]["value"] == pytest.approx(100.0)


def test_catenax_edc_v3_fails_closed_on_terminated_negotiation() -> None:
    state_box: dict[str, Any] = {
        "catalog_calls": 0,
        "negotiation_starts": 0,
        "negotiation_polls": 0,
        "edr_requests": 0,
        "terminate_negotiation": True,
        "aspect_urn": "urn:samm:io.catenax.week_capacity:2.0.0#WeekCapacity",
        "value": 700.0,
        "unit": "{units}/wk",
    }
    edc_app = _create_mock_edc_v3_app(
        api_key="edc-mgmt-test-key",
        edr_token="Bearer never-issued",
        state_box=state_box,
    )
    http_client = _build_sync_client_for_asgi(edc_app, base_url="http://edc.local")
    connector = CatenaXEdcConnector(
        management_url="http://edc.local/management",
        target=InProcessSidecarTarget(DriftBridgeSidecar()),
        api_key="edc-mgmt-test-key",
        client=http_client,
        negotiation_poll_interval_s=0.0,
    )
    binding = EdcAssetBinding(
        mapping_id="m1",
        asset_id="asset-week-capacity",
        counter_party_address="http://provider-edc.local/api/v1/dsp",
        counter_party_id="BPNL00000003SUPP",
        property_name="week_capacity",
        target_unit="{units}/d",
    )
    with pytest.raises(EdcNegotiationError, match="TERMINATED"):
        connector.acquire_edr(binding)


def test_catenax_edc_v3_refreshes_expired_edr_on_401() -> None:
    """If a cached EDR token expires (HTTP 403), poll_binding renegotiates a fresh EDR once."""
    state_box: dict[str, Any] = {
        "catalog_calls": 0,
        "negotiation_starts": 0,
        "negotiation_polls": 0,
        "edr_requests": 0,
        "aspect_urn": "urn:samm:io.catenax.week_capacity:2.0.0#WeekCapacity",
        "value": 700.0,
        "unit": "{units}/wk",
    }
    edc_app = _create_mock_edc_v3_app(
        api_key="edc-mgmt-test-key",
        edr_token="Bearer fresh-edr-token",
        state_box=state_box,
    )
    sidecar = DriftBridgeSidecar()
    mid = "catenax:refresh-test"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:samm:io.catenax.week_capacity#week_capacity",
            target_iri="urn:oem:daily_capacity",
            source_model_version="2.0.0",
            source_unit="{units}/wk",
            target_unit="{units}/d",
            transform_expr="x / 7.0",
        )
    )
    http_client = _build_sync_client_for_asgi(edc_app, base_url="http://edc.local")
    connector = CatenaXEdcConnector(
        management_url="http://edc.local/management",
        target=InProcessSidecarTarget(sidecar),
        api_key="edc-mgmt-test-key",
        client=http_client,
        negotiation_poll_interval_s=0.0,
    )
    binding = EdcAssetBinding(
        mapping_id=mid,
        asset_id="asset-week-capacity",
        counter_party_address="http://provider-edc.local/api/v1/dsp",
        counter_party_id="BPNL00000003SUPP",
        property_name="week_capacity",
        target_unit="{units}/d",
    )
    # Seed cache with an expired EDR token
    connector._edr_cache[binding.asset_id] = EndpointDataReference(
        transfer_process_id="tp-expired",
        asset_id=binding.asset_id,
        endpoint="http://edc.local/dataplane/aspect/week_capacity",
        auth_key="Authorization",
        auth_code="Bearer stale-expired-token",
        agreement_id="agr-expired",
    )
    outcome, aspect = connector.poll_binding(binding)
    assert outcome.quarantined is False
    assert outcome.value == pytest.approx(100.0)
    assert aspect["semanticStatus"] == "ACTIVE"
    assert state_box["edr_requests"] == 1

