"""Unit tests for Apache Kafka Quarantine Dead-Letter Routing and traceparent header propagation (Task 2)."""

from __future__ import annotations

import json

from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.kafka import (
    KafkaInboundRecord,
    KafkaStreamProcessor,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def test_kafka_processor_routes_healthy_to_output_and_quarantined_exclusively_to_dlq() -> None:
    secret = "kafka-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:kafka-supplier",
        name="Kafka Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:kafka:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "kafka:supplier:capacity->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:kafka:supplier:capacity",
            target_iri="urn:assembler:hourly",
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
    )

    incoming_tp = "00-aaaa1111bbbb2222cccc3333dddd4444-1111222233334444-01"
    # 1. Warm 10 healthy Kafka records -> ALL routed ONLY to output_topic with ACTIVE & traceparent headers
    for _step in range(10):
        rec = KafkaInboundRecord(
            topic="supplier.capacity.raw",
            key=b"plant-01",
            value=json.dumps(
                {
                    "mapping_id": mid,
                    "source_iri": "urn:kafka:supplier:capacity",
                    "raw_value": 800.0,
                    "source_model_version": "1.0.0",
                    "reference_signals": {"delivered_units": 95.0},
                }
            ).encode("utf-8"),
            headers=[("traceparent", incoming_tp.encode("utf-8"))],
        )
        out = processor.process_record(rec)
        assert out.topic == "assembler.capacity.clean"
        hdrs = dict(out.headers)
        assert hdrs["driftbridge-status"] == b"ACTIVE"
        assert hdrs["traceparent"] == incoming_tp.encode("utf-8")
        body = json.loads(out.value.decode("utf-8"))
        assert body["value"] == 100.0
        assert body["quarantined"] is False

    # 2. Unannounced shift-to-hour drift -> MUST divert EXCLUSIVELY to quarantine_topic (NEVER output_topic!)
    responder.register_field_semantics(
        iri="urn:kafka:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_rec = KafkaInboundRecord(
        topic="supplier.capacity.raw",
        key=b"plant-01",
        value=json.dumps(
            {
                "mapping_id": mid,
                "source_iri": "urn:kafka:supplier:capacity",
                "raw_value": 100.0,
                "source_model_version": "1.0.0",
                "reference_signals": {"delivered_units": 95.0},
            }
        ).encode("utf-8"),
        headers=[("traceparent", incoming_tp.encode("utf-8"))],
    )
    q_out = processor.process_record(drift_rec)
    assert q_out.topic == "assembler.capacity.quarantine.dlq"
    q_hdrs = dict(q_out.headers)
    assert q_hdrs["driftbridge-status"] == b"QUARANTINED_BOTTOM"
    assert q_hdrs["driftbridge-symbol"] == "⊥".encode()
    assert q_hdrs["traceparent"] == incoming_tp.encode("utf-8")
    q_body = json.loads(q_out.value.decode("utf-8"))
    assert q_body["quarantined"] is True
    assert q_body["value"] is None
    assert q_body["sentinel_json_ld"]["symbol"] == "⊥"

    # 3. Next record auto-recovers on v2 and routes back to clean output_topic!
    rec_out = processor.process_record(drift_rec)
    assert rec_out.topic == "assembler.capacity.clean"
    rec_body = json.loads(rec_out.value.decode("utf-8"))
    assert rec_body["mapping_version"] == 2
    assert rec_body["value"] == 100.0
