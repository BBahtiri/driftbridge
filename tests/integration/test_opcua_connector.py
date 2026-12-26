"""Live embedded asyncua.Server integration tests for the OPC UA DriftBridge connector (Task 1)."""

from __future__ import annotations

import importlib.util
import socket

import pytest

from driftbridge.connectors.base import HttpSidecarTarget, InProcessSidecarTarget
from driftbridge.connectors.opcua import (
    EmbeddedOpcUaPlantServer,
    OpcUaConnector,
    OpcUaNodeBinding,
    map_opcua_eu_to_ucum,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.auth import AuthManager
from driftbridge.runtime.sidecar import DriftBridgeSidecar

_HAS_ASYNCUA = importlib.util.find_spec("asyncua") is not None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_map_opcua_engineering_units_to_ucum_codes() -> None:
    assert map_opcua_eu_to_ucum("°C") == "Cel"
    assert map_opcua_eu_to_ucum("degF") == "[degF]"
    assert map_opcua_eu_to_ucum("kW") == "kW"
    assert map_opcua_eu_to_ucum("units/8h") == "{units}/(8.h)"
    assert map_opcua_eu_to_ucum("units/h") == "{units}/h"
    assert map_opcua_eu_to_ucum("lb") == "[lb_av]"
    assert map_opcua_eu_to_ucum("custom_unit") == "custom_unit"


def test_http_sidecar_target_forwards_auth_and_traceparent_via_asgi() -> None:
    import httpx

    secret = "http-target-secret"
    sidecar = DriftBridgeSidecar(partner_secret=secret)
    mid = "opcua:cap->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:opcua:plant:capacity",
            target_iri="urn:assembler:hourly",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
        )
    )
    auth = AuthManager.from_env(
        {
            "DRIFTBRIDGE_AUTH_MODE": "required",
            "DRIFTBRIDGE_API_TOKENS": "operator:opcua-bridge:tok-op",
        }
    )
    from fastapi.testclient import TestClient

    app = create_sidecar_app(sidecar, auth_manager=auth)
    tc = TestClient(app)

    def _sync_asgi_handler(request: httpx.Request) -> httpx.Response:
        r = tc.request(
            request.method,
            str(request.url.raw_path.decode("ascii")),
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(r.status_code, content=r.content, headers=dict(r.headers))

    target = HttpSidecarTarget(
        base_url="http://sidecar.local",
        api_token="tok-op",
        transport=httpx.MockTransport(_sync_asgi_handler),
    )
    try:
        from datetime import UTC, datetime

        from driftbridge.core.models import SignalObservation

        tp = "00-11111111111111111111111111111111-2222222222222222-01"
        outcome = target.translate(
            SignalObservation(
                mapping_id=mid,
                timestamp=datetime(2026, 12, 26, 12, 0, tzinfo=UTC),
                raw_value=800.0,
                source_iri="urn:opcua:plant:capacity",
                reference_signals={"delivered_units": 95.0},
            ),
            traceparent=tp,
        )
        assert outcome.quarantined is False
        assert outcome.value == 100.0
        assert outcome.traceparent == tp
    finally:
        target.close()


@pytest.mark.asyncio
@pytest.mark.skipif(not _HAS_ASYNCUA, reason="asyncua extra not installed")
async def test_live_opcua_server_detects_shift_to_hour_drift_and_sets_bad_status_on_bottom() -> None:
    """Real live asyncua.Server <-> OpcUaConnector E2E: warm -> drift -> BadDataUnavailable (⊥) -> v2 Good."""
    from asyncua import ua

    secret = "opcua-e2e-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:opcua-supplier",
        name="OPC UA Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:opcua:plant:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "opcua:capacity->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:opcua:plant:capacity",
            target_iri="urn:assembler:hourly",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )

    port = _free_port()
    endpoint = f"opc.tcp://127.0.0.1:{port}/driftbridge/opcua/"
    plant = EmbeddedOpcUaPlantServer(endpoint=endpoint)

    async with plant:
        binding = OpcUaNodeBinding(
            mapping_id=mid,
            source_node_id=plant.source_capacity_node_id,
            source_iri="urn:opcua:plant:capacity",
            target_node_id=plant.target_hourly_node_id,
            status_node_id=plant.target_status_node_id,
            reference_nodes={"delivered_units": plant.ref_delivered_node_id},
        )
        connector = OpcUaConnector(
            endpoint_url=endpoint,
            bindings=[binding],
            target=InProcessSidecarTarget(sidecar),
        )
        async with connector:
            # 1. Warm 10 normal OPC UA ticks (raw=800.0 -> target=100.0 Good)
            for _ in range(10):
                results = await connector.poll_once()
                assert len(results) == 1
                assert results[0].quarantined is False
                assert results[0].value == 100.0

            good_dv = await plant.read_target_datavalue()
            assert good_dv.StatusCode.value == ua.StatusCodes.Good
            assert float(good_dv.Value.Value) == 100.0
            assert await plant.read_target_status() == "ACTIVE"

            # 2. Supplier PLC silently flips shift->hour (raw=100.0, delivered=95.0)
            await plant.set_source_capacity(100.0)
            responder.register_field_semantics(
                iri="urn:opcua:plant:capacity",
                model_version="1.0.0",
                metadata={"unit": "{units}/h", "time_base": "1h"},
            )

            drift_res = await connector.poll_once()
            assert drift_res[0].quarantined is True

            # Consumer OPC UA node MUST carry BadDataUnavailable (NEVER 12.5 or 0.0!)
            bad_dv = await plant.read_target_datavalue()
            assert bad_dv.StatusCode.value == ua.StatusCodes.BadDataUnavailable
            assert await plant.read_target_status() == "QUARANTINED_BOTTOM (⊥)"

            # 3. Next tick serves auto-repaired v2 (raw=100.0 -> target=100.0 Good!)
            rec_res = await connector.poll_once()
            assert rec_res[0].quarantined is False
            assert rec_res[0].mapping_version == 2
            assert rec_res[0].value == 100.0

            ok_dv = await plant.read_target_datavalue()
            assert ok_dv.StatusCode.value == ua.StatusCodes.Good
            assert float(ok_dv.Value.Value) == 100.0
            assert await plant.read_target_status() == "ACTIVE"
