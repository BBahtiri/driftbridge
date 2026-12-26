"""Unit tests for the pure-Python Eclipse Sparkplug B binary Protobuf wire codec and auto-detection."""

from __future__ import annotations

import pytest

from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.mqtt_sparkplug import (
    SparkplugBridgeProcessor,
    SparkplugMetricBinding,
)
from driftbridge.connectors.sparkplug_proto import (
    SparkplugDataType,
    SparkplugProtobufError,
    decode_sparkplug_payload,
    encode_sparkplug_payload,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def test_sparkplug_protobuf_roundtrip_doubles_aliases_and_properties() -> None:
    payload_dict = {
        "timestamp": 1766664000000,
        "seq": 42,
        "uuid": "00-11223344556677889900aabbccddeeff-1122334455667788-01",
        "metrics": [
            {
                "name": "capacity",
                "alias": 1,
                "timestamp": 1766664000000,
                "datatype": int(SparkplugDataType.DOUBLE),
                "value": 800.25,
                "properties": {"unit": "{units}/(8.h)", "quality": "GOOD"},
            },
            {
                "name": "negative_flow",
                "alias": 2,
                "datatype": int(SparkplugDataType.DOUBLE),
                "value": -12.75,
            },
            {
                "name": "mode",
                "alias": 3,
                "datatype": int(SparkplugDataType.STRING),
                "value": "RUN",
            },
            {
                "name": "delta_count",
                "alias": 4,
                "datatype": int(SparkplugDataType.INT32),
                "value": -42,
            },
        ],
    }

    wire = encode_sparkplug_payload(payload_dict)
    assert isinstance(wire, bytes)
    assert not wire.startswith(b"{")

    decoded = decode_sparkplug_payload(wire)
    assert decoded["timestamp"] == 1766664000000
    assert decoded["seq"] == 42
    assert decoded["uuid"] == "00-11223344556677889900aabbccddeeff-1122334455667788-01"
    assert len(decoded["metrics"]) == 4

    m0, m1, m2, m3 = decoded["metrics"]
    assert m0["name"] == "capacity"
    assert m0["alias"] == 1
    assert m0["value"] == pytest.approx(800.25)
    assert m0["properties"]["unit"] == "{units}/(8.h)"
    assert m1["value"] == pytest.approx(-12.75)
    assert m2["value"] == "RUN"
    assert m3["value"] == -42


def test_sparkplug_protobuf_is_null_omits_numeric_zero_and_preserves_bottom_properties() -> None:
    wire = encode_sparkplug_payload(
        {
            "timestamp": 1766664700000,
            "metrics": [
                {
                    "name": "capacity",
                    "is_null": True,
                    "value": None,
                    "properties": {
                        "quality": "BAD_SEMANTIC_DRIFT",
                        "semantic_status": "QUARANTINED_BOTTOM",
                        "symbol": "⊥",
                    },
                }
            ],
        }
    )
    decoded = decode_sparkplug_payload(wire)
    m = decoded["metrics"][0]
    assert m["is_null"] is True
    assert m["value"] is None
    assert m["properties"]["quality"] == "BAD_SEMANTIC_DRIFT"
    assert m["properties"]["symbol"] == "⊥"


def test_sparkplug_protobuf_rejects_truncated_and_corrupt_wire_frames() -> None:
    with pytest.raises(SparkplugProtobufError):
        decode_sparkplug_payload(b"\x08\x80\x80")  # truncated varint
    with pytest.raises(SparkplugProtobufError):
        decode_sparkplug_payload(b"\x12\x10short")  # truncated length-delimited field
    with pytest.raises(SparkplugProtobufError):
        decode_sparkplug_payload(b"\x0f\x00")  # invalid wire type 7


def test_sparkplug_bridge_processor_auto_detects_binary_protobuf_and_emits_binary_bottom_on_drift() -> None:
    secret = "sparkplug-proto-secret"
    iri = "urn:sparkplug:proto:capacity"
    mid = "spb:proto:capacity->hourly"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:spb-proto-supplier",
        name="Binary Sparkplug PLC",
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
    processor = SparkplugBridgeProcessor(
        target=InProcessSidecarTarget(sidecar),
        bindings=[
            SparkplugMetricBinding(
                mapping_id=mid,
                metric_name="capacity",
                source_iri=iri,
                output_topic="spBv1.0/plantB/DDATA/driftbridge/press01",
                reference_metrics={"delivered_units": "delivered_units"},
            )
        ],
    )

    # 1. Binary DBIRTH establishing numeric aliases 1 & 2
    birth_wire = encode_sparkplug_payload(
        {
            "timestamp": 1766664000000,
            "metrics": [
                {"name": "capacity", "alias": 1, "value": 800.0},
                {"name": "delivered_units", "alias": 2, "value": 95.0},
            ],
        }
    )
    out0 = processor.process_message("spBv1.0/plantB/DBIRTH/edge01/press01", birth_wire)
    assert len(out0) == 1
    assert out0[0].quarantined is False
    assert not out0[0].payload.startswith(b"{")
    dec0 = decode_sparkplug_payload(out0[0].payload)
    assert dec0["metrics"][0]["is_null"] is False
    assert dec0["metrics"][0]["value"] == pytest.approx(100.0)
    assert dec0["metrics"][0]["properties"]["quality"] == "GOOD"

    # 2. 9 binary alias-only DDATA ticks
    for i in range(9):
        ddata_wire = encode_sparkplug_payload(
            {
                "timestamp": 1766664060000 + i * 60000,
                "metrics": [
                    {"alias": 1, "value": 800.0},
                    {"alias": 2, "value": 95.0},
                ],
            }
        )
        outs = processor.process_message("spBv1.0/plantB/DDATA/edge01/press01", ddata_wire)
        assert outs[0].quarantined is False
        assert decode_sparkplug_payload(outs[0].payload)["metrics"][0]["value"] == pytest.approx(100.0)

    # 3. Silent shift->hour drift in binary alias-only DDATA -> MUST emit binary is_null=True & ⊥ (NEVER 12.5 or 0.0!)
    responder.register_field_semantics(
        iri=iri,
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_wire = encode_sparkplug_payload(
        {
            "timestamp": 1766664700000,
            "metrics": [
                {"alias": 1, "value": 100.0},
                {"alias": 2, "value": 95.0},
            ],
        }
    )
    drift_outs = processor.process_message("spBv1.0/plantB/DDATA/edge01/press01", drift_wire)
    assert drift_outs[0].quarantined is True
    assert not drift_outs[0].payload.startswith(b"{")
    dec_drift = decode_sparkplug_payload(drift_outs[0].payload)
    dm = dec_drift["metrics"][0]
    assert dm["is_null"] is True
    assert dm["value"] is None
    assert dm["properties"]["quality"] == "BAD_SEMANTIC_DRIFT"
    assert dm["properties"]["symbol"] == "⊥"

    # 4. Recovery binary DDATA -> v2 promoted, GOOD at 100.0!
    rec_outs = processor.process_message("spBv1.0/plantB/DDATA/edge01/press01", drift_wire)
    assert rec_outs[0].quarantined is False
    dec_rec = decode_sparkplug_payload(rec_outs[0].payload)
    rm = dec_rec["metrics"][0]
    assert rm["is_null"] is False
    assert rm["value"] == pytest.approx(100.0)
    assert rm["properties"]["quality"] == "GOOD"
    assert rm["properties"]["mapping_version"] == "2"
