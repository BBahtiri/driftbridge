"""Integration tests for the Confluent Kafka Schema Registry v1 client and 5-byte wire-frame decoder."""

from __future__ import annotations

import importlib.util
import json
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.kafka import KafkaInboundRecord, KafkaStreamProcessor
from driftbridge.connectors.schema_registry import (
    SchemaRegistryClient,
    SchemaRegistryError,
    decode_confluent_wire_frame,
    encode_confluent_wire_frame,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar

_HAS_FASTAVRO = importlib.util.find_spec("fastavro") is not None

_AVRO_CAPACITY_SCHEMA: dict[str, Any] = {
    "type": "record",
    "name": "CapacityObservation",
    "namespace": "io.driftbridge.telemetry",
    "fields": [
        {"name": "mapping_id", "type": "string"},
        {"name": "source_iri", "type": "string"},
        {"name": "raw_value", "type": "double"},
        {"name": "source_model_version", "type": "string", "default": "1.0.0"},
        {"name": "reference_signals", "type": {"type": "map", "values": "double"}},
    ],
}

_JSON_CAPACITY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "mapping_id": {"type": "string"},
        "source_iri": {"type": "string"},
        "raw_value": {"type": "number"},
    },
    "required": ["mapping_id", "source_iri", "raw_value"],
}


def _build_sync_client(app: FastAPI, *, base_url: str = "http://registry.local") -> httpx.Client:
    tc = TestClient(app)

    def _handler(request: httpx.Request) -> httpx.Response:
        resp = tc.request(
            method=request.method,
            url=request.url.raw_path.decode("ascii"),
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


def _create_mock_schema_registry_app(state: dict[str, Any]) -> FastAPI:
    app = FastAPI(title="Mock Confluent Schema Registry v1")
    schemas: dict[int, dict[str, Any]] = {
        1: {"schemaType": "JSON", "schema": json.dumps(_JSON_CAPACITY_SCHEMA)},
        2: {"schemaType": "AVRO", "schema": json.dumps(_AVRO_CAPACITY_SCHEMA)},
    }
    state["schemas"] = schemas
    state["fetch_count"] = 0

    @app.get("/schemas/ids/{schema_id}")
    def get_by_id(schema_id: int) -> dict[str, Any]:
        state["fetch_count"] += 1
        entry = schemas.get(schema_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Schema {schema_id} not found")
        return entry

    @app.post("/subjects/{subject}/versions")
    def register_version(subject: str, body: dict[str, Any]) -> dict[str, Any]:
        new_id = max(schemas.keys(), default=0) + 1
        schemas[new_id] = {
            "schemaType": body.get("schemaType", "AVRO"),
            "schema": body["schema"],
        }
        return {"id": new_id}

    return app


def test_schema_registry_client_redacts_secrets_caches_by_id_and_fails_closed() -> None:
    state: dict[str, Any] = {}
    app = _create_mock_schema_registry_app(state)
    client = SchemaRegistryClient(
        "http://registry.local",
        username="sr-user",
        password="SUPER-SECRET-SR-PASSWORD-999",
        client=_build_sync_client(app),
    )
    assert "SUPER-SECRET-SR-PASSWORD-999" not in repr(client)
    assert "SUPER-SECRET-SR-PASSWORD-999" not in str(client)

    s1 = client.get_schema(1)
    s1_cached = client.get_schema(1)
    assert s1.schema_id == 1
    assert s1.schema_type == "JSON"
    assert s1_cached == s1
    assert state["fetch_count"] == 1

    with pytest.raises(SchemaRegistryError, match="404"):
        client.get_schema(999)


def test_confluent_wire_frame_json_schema_roundtrip() -> None:
    state: dict[str, Any] = {}
    app = _create_mock_schema_registry_app(state)
    sr = SchemaRegistryClient("http://registry.local", client=_build_sync_client(app))

    record = {
        "mapping_id": "sr:cap",
        "source_iri": "urn:sr:cap",
        "raw_value": 800.0,
        "reference_signals": {"delivered_units": 95.0},
    }
    wire = encode_confluent_wire_frame(record, schema_id=1, schema_type="JSON")
    assert wire[0] == 0x00
    schema_id, decoded = decode_confluent_wire_frame(wire, registry=sr)
    assert schema_id == 1
    assert decoded["raw_value"] == 800.0


@pytest.mark.skipif(not _HAS_FASTAVRO, reason="fastavro extra not installed")
def test_kafka_processor_decodes_confluent_avro_wire_frames_and_isolates_bottom_to_dlq() -> None:
    state: dict[str, Any] = {}
    app = _create_mock_schema_registry_app(state)
    sr = SchemaRegistryClient("http://registry.local", client=_build_sync_client(app))

    secret = "kafka-sr-secret"
    mid = "kafka:sr:capacity->hourly"
    iri = "urn:kafka:sr:capacity"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:kafka-sr-supplier",
        name="Kafka Avro Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri=iri,
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri=iri,
            target_iri="urn:assembler:hourly_capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    processor = KafkaStreamProcessor(
        target=InProcessSidecarTarget(sidecar),
        output_topic="assembler.capacity.clean",
        quarantine_topic="assembler.capacity.quarantine.dlq",
        schema_registry=sr,
    )

    tp_val = "00-99887766554433221100ffeeddccbbaa-aabbccddeeff0011-01"
    avro_schema = sr.get_schema(2)

    # 1. Warm 10 healthy 5-byte Confluent Avro wire-framed messages
    for _ in range(10):
        frame = encode_confluent_wire_frame(
            {
                "mapping_id": mid,
                "source_iri": iri,
                "raw_value": 800.0,
                "source_model_version": "1.0.0",
                "reference_signals": {"delivered_units": 95.0},
            },
            schema_id=2,
            schema_type="AVRO",
            schema=avro_schema.parsed_schema,
        )
        out = processor.process_record(
            KafkaInboundRecord(
                topic="supplier.capacity.avro",
                key=b"plant-avro-1",
                value=frame,
                headers=[("traceparent", tp_val.encode("utf-8"))],
            )
        )
        assert out.quarantined is False
        assert out.topic == "assembler.capacity.clean"
        assert json.loads(out.value.decode("utf-8"))["value"] == pytest.approx(100.0)
        hdrs = dict(out.headers)
        assert hdrs["driftbridge-schema-id"] == b"2"
        assert hdrs["traceparent"] == tp_val.encode("utf-8")

    # 2. Silent shift->hour drift in 5-byte Avro frame -> MUST isolate exclusively to quarantine DLQ!
    responder.register_field_semantics(
        iri=iri,
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_frame = encode_confluent_wire_frame(
        {
            "mapping_id": mid,
            "source_iri": iri,
            "raw_value": 100.0,
            "source_model_version": "1.0.0",
            "reference_signals": {"delivered_units": 95.0},
        },
        schema_id=2,
        schema_type="AVRO",
        schema=avro_schema.parsed_schema,
    )
    dlq_out = processor.process_record(
        KafkaInboundRecord(
            topic="supplier.capacity.avro",
            key=b"plant-avro-1",
            value=drift_frame,
            headers=[("traceparent", tp_val.encode("utf-8"))],
        )
    )
    assert dlq_out.quarantined is True
    assert dlq_out.topic == "assembler.capacity.quarantine.dlq"
    dlq_body = json.loads(dlq_out.value.decode("utf-8"))
    assert dlq_body["status"] == "QUARANTINED_BOTTOM"
    assert dlq_body["value"] is None
    assert dlq_body["schema_id"] == 2
    assert dlq_body["sentinel_json_ld"]["symbol"] == "⊥"
    dlq_hdrs = dict(dlq_out.headers)
    assert dlq_hdrs["driftbridge-symbol"] == "⊥".encode()
    assert dlq_hdrs["driftbridge-schema-id"] == b"2"
    assert dlq_hdrs["traceparent"] == tp_val.encode("utf-8")

    # 3. Recovery Avro frame -> v2 promoted ACTIVE on clean output_topic!
    rec_out = processor.process_record(
        KafkaInboundRecord(
            topic="supplier.capacity.avro",
            key=b"plant-avro-1",
            value=drift_frame,
            headers=[("traceparent", tp_val.encode("utf-8"))],
        )
    )
    assert rec_out.quarantined is False
    assert rec_out.topic == "assembler.capacity.clean"
    rec_body = json.loads(rec_out.value.decode("utf-8"))
    assert rec_body["mapping_version"] == 2
    assert rec_body["value"] == pytest.approx(100.0)
