"""Unit tests for MQTT / Sparkplug B topic/birth-alias codec and ⊥ quarantine publishing (Task 2)."""

from __future__ import annotations

import json

from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.mqtt_sparkplug import (
    SparkplugBirthCache,
    SparkplugBridgeProcessor,
    SparkplugMetricBinding,
    parse_sparkplug_topic,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def test_parse_sparkplug_topic_handles_node_and_device_topics() -> None:
    node_t = parse_sparkplug_topic("spBv1.0/plant-eu/NBIRTH/edge-line-1")
    assert node_t.group_id == "plant-eu"
    assert node_t.message_type == "NBIRTH"
    assert node_t.edge_node_id == "edge-line-1"
    assert node_t.device_id is None

    dev_t = parse_sparkplug_topic("spBv1.0/plant-eu/DDATA/edge-line-1/press-07")
    assert dev_t.group_id == "plant-eu"
    assert dev_t.message_type == "DDATA"
    assert dev_t.edge_node_id == "edge-line-1"
    assert dev_t.device_id == "press-07"


def test_sparkplug_birth_cache_resolves_numeric_aliases_and_emits_null_bottom_on_drift() -> None:
    secret = "sparkplug-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:mqtt-supplier",
        name="MQTT Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:mqtt:plant:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "mqtt:press07:capacity->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:mqtt:plant:capacity",
            target_iri="urn:assembler:hourly",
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
                source_iri="urn:mqtt:plant:capacity",
                reference_metrics={"delivered_units": "delivered_units"},
                output_topic="driftbridge/out/press07/hourly_capacity",
            )
        ],
        birth_cache=SparkplugBirthCache(),
    )

    # 1. Process DBIRTH registering numeric aliases (alias 1 -> capacity, alias 2 -> delivered_units)
    birth_payload = json.dumps(
        {
            "timestamp": 1766700000000,
            "metrics": [
                {"name": "capacity", "alias": 1, "value": 800.0, "properties": {"unit": "{units}/(8.h)"}},
                {"name": "delivered_units", "alias": 2, "value": 95.0},
            ],
        }
    ).encode("utf-8")
    birth_out = processor.process_message("spBv1.0/plant-eu/DBIRTH/edge-1/press-07", birth_payload)
    assert len(birth_out) == 1
    assert birth_out[0].topic == "driftbridge/out/press07/hourly_capacity"
    birth_doc = json.loads(birth_out[0].payload.decode("utf-8"))
    assert birth_doc["metrics"][0]["is_null"] is False
    assert birth_doc["metrics"][0]["value"] == 100.0

    # 2. Warm 10 compact alias-only DDATA messages (no metric names on the wire!)
    for step in range(10):
        ddata = json.dumps(
            {
                "timestamp": 1766700001000 + step * 1000,
                "metrics": [
                    {"alias": 1, "value": 800.0},
                    {"alias": 2, "value": 95.0},
                ],
            }
        ).encode("utf-8")
        out = processor.process_message("spBv1.0/plant-eu/DDATA/edge-1/press-07", ddata)
        assert len(out) == 1
        doc = json.loads(out[0].payload.decode("utf-8"))
        assert doc["metrics"][0]["value"] == 100.0
        assert doc["metrics"][0]["quality"] == "GOOD"

    # 3. Unannounced shift-to-hour drift on alias 1 (raw=100.0, ref=95.0) -> MUST emit is_null=True & ⊥!
    responder.register_field_semantics(
        iri="urn:mqtt:plant:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_ddata = json.dumps(
        {
            "timestamp": 1766700020000,
            "metrics": [
                {"alias": 1, "value": 100.0},
                {"alias": 2, "value": 95.0},
            ],
        }
    ).encode("utf-8")
    drift_out = processor.process_message("spBv1.0/plant-eu/DDATA/edge-1/press-07", drift_ddata)
    assert len(drift_out) == 1
    drift_doc = json.loads(drift_out[0].payload.decode("utf-8"))
    m0 = drift_doc["metrics"][0]
    assert m0["is_null"] is True
    assert m0["value"] is None
    assert m0["quality"] == "BAD_SEMANTIC_DRIFT"
    assert m0["properties"]["semantic_status"] == "QUARANTINED_BOTTOM"
    assert m0["properties"]["symbol"] == "⊥"

    # 4. Next DDATA resumes cleanly on auto-promoted v2 (value=100.0, GOOD)!
    rec_out = processor.process_message("spBv1.0/plant-eu/DDATA/edge-1/press-07", drift_ddata)
    rec_doc = json.loads(rec_out[0].payload.decode("utf-8"))
    assert rec_doc["metrics"][0]["is_null"] is False
    assert rec_doc["metrics"][0]["value"] == 100.0
    assert rec_doc["metrics"][0]["quality"] == "GOOD"
