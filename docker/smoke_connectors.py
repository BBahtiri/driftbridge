"""Live end-to-end verification script against real OPC UA, Eclipse Mosquitto (MQTT/Sparkplug B), and Redpanda (Kafka DLQ)."""

from __future__ import annotations

import asyncio
import json
import math
import os
import queue
import socket
import sys
import threading
import time
import uuid
from typing import Any

from driftbridge.connectors.base import InProcessSidecarTarget
from driftbridge.connectors.kafka import AsyncKafkaDriftBridge, KafkaStreamProcessor
from driftbridge.connectors.mqtt_sparkplug import (
    MqttSparkplugConnector,
    SparkplugBridgeProcessor,
    SparkplugMetricBinding,
)
from driftbridge.connectors.opcua import (
    EmbeddedOpcUaPlantServer,
    OpcUaConnector,
    OpcUaNodeBinding,
)
from driftbridge.connectors.schema_registry import (
    SchemaRegistryClient,
    encode_confluent_wire_frame,
)
from driftbridge.connectors.sparkplug_proto import (
    decode_sparkplug_payload,
    encode_sparkplug_payload,
)
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_tcp(host: str, port: int, *, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.5)
    raise TimeoutError(f"TCP service {host}:{port} not reachable within {timeout_s}s.")


def _make_shift_to_hour_sidecar(
    *,
    mapping_id: str,
    source_iri: str,
    secret: str,
) -> tuple[DriftBridgeSidecar, PartnerSemanticResponder]:
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:live-supplier",
        name="Live Pilot Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri=source_iri,
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mapping_id,
            source_iri=source_iri,
            target_iri="urn:assembler:hourly_capacity",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    return sidecar, responder


async def verify_live_opcua() -> None:
    from asyncua import ua

    mid = "live:opcua:capacity"
    iri = "urn:live:opcua:capacity"
    sidecar, responder = _make_shift_to_hour_sidecar(
        mapping_id=mid, source_iri=iri, secret="live-opcua-secret"
    )
    port = _free_port()
    endpoint = f"opc.tcp://127.0.0.1:{port}/driftbridge/opcua/"
    plant = EmbeddedOpcUaPlantServer(endpoint=endpoint)

    async with plant:
        binding = OpcUaNodeBinding(
            mapping_id=mid,
            source_node_id=plant.source_capacity_node_id,
            source_iri=iri,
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
            for _ in range(10):
                res = await connector.poll_once()
                assert not res[0].quarantined and res[0].value == 100.0

            await plant.set_source_capacity(100.0)
            responder.register_field_semantics(
                iri=iri,
                model_version="1.0.0",
                metadata={"unit": "{units}/h", "time_base": "1h"},
            )
            drift_res = await connector.poll_once()
            assert drift_res[0].quarantined is True

            bad_dv = await plant.read_target_datavalue(raise_on_bad_status=False)
            assert bad_dv.StatusCode.value == ua.StatusCodes.BadDataUnavailable
            assert (
                bad_dv.Value is None
                or bad_dv.Value.Value is None
                or math.isnan(float(bad_dv.Value.Value))
            )
            assert await plant.read_target_status() == "QUARANTINED_BOTTOM (⊥)"

            rec_res = await connector.poll_once()
            assert not rec_res[0].quarantined and rec_res[0].mapping_version == 2
            assert rec_res[0].value == 100.0
            good_dv = await plant.read_target_datavalue(raise_on_bad_status=False)
            assert good_dv.StatusCode.value == ua.StatusCodes.Good
            assert float(good_dv.Value.Value) == 100.0

    print("[PASS] 1/5 Live OPC UA Server: warm -> BadDataUnavailable (⊥) -> v2 Good")


def verify_live_mqtt_mosquitto(host: str, port: int) -> None:
    import paho.mqtt.client as mqtt

    _wait_for_tcp(host, port)
    run_id = uuid.uuid4().hex[:8]
    mid = f"live:mqtt:capacity:{run_id}"
    iri = f"urn:live:mqtt:capacity:{run_id}"
    out_topic = f"driftbridge/pilot/{run_id}/hourly_capacity"
    birth_topic = f"spBv1.0/plantA/DBIRTH/edge01/press_{run_id}"
    data_topic = f"spBv1.0/plantA/DDATA/edge01/press_{run_id}"

    sidecar, responder = _make_shift_to_hour_sidecar(
        mapping_id=mid, source_iri=iri, secret="live-mqtt-secret"
    )
    processor = SparkplugBridgeProcessor(
        target=InProcessSidecarTarget(sidecar),
        bindings=[
            SparkplugMetricBinding(
                mapping_id=mid,
                metric_name="capacity",
                source_iri=iri,
                output_topic=out_topic,
                reference_metrics={"delivered_units": "delivered_units"},
            )
        ],
    )

    received: queue.Queue[dict[str, Any]] = queue.Queue()
    sub_ready = threading.Event()
    verifier = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"driftbridge-verifier-{run_id}",
    )

    def _on_connect(cl: Any, _ud: Any, _fl: Any, rc: Any, _pr: Any) -> None:
        if not getattr(rc, "is_failure", False):
            cl.subscribe(out_topic, qos=1)
            sub_ready.set()

    def _on_msg(_cl: Any, _ud: Any, msg: Any) -> None:
        received.put(json.loads(msg.payload.decode("utf-8")))

    verifier.on_connect = _on_connect
    verifier.on_message = _on_msg
    verifier.connect(host, port, keepalive=30)
    verifier.loop_start()

    pub = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"driftbridge-pub-{run_id}",
    )
    pub_ready = threading.Event()
    pub.on_connect = lambda *_a: pub_ready.set()
    pub.connect(host, port, keepalive=30)
    pub.loop_start()

    connector = MqttSparkplugConnector(
        broker_host=host,
        broker_port=port,
        subscribe_topics=[f"spBv1.0/plantA/+/edge01/press_{run_id}"],
        processor=processor,
        client_id=f"driftbridge-bridge-{run_id}",
    )

    try:
        assert sub_ready.wait(timeout=10.0)
        assert pub_ready.wait(timeout=10.0)
        with connector:
            time.sleep(0.15)

            # 1. Send Sparkplug B DBIRTH defining aliases 1 and 2
            birth_payload = json.dumps(
                {
                    "timestamp": 1766664000000,
                    "metrics": [
                        {"name": "capacity", "alias": 1, "value": 800.0},
                        {"name": "delivered_units", "alias": 2, "value": 95.0},
                    ],
                }
            )
            pub.publish(birth_topic, birth_payload, qos=1).wait_for_publish()
            first = received.get(timeout=10.0)
            assert first["metrics"][0]["is_null"] is False
            assert first["metrics"][0]["value"] == 100.0

            # 2. Send 9 alias-only DDATA ticks (total 10 warmed observations)
            for i in range(9):
                ddata = json.dumps(
                    {
                        "timestamp": 1766664060000 + i * 60000,
                        "metrics": [
                            {"alias": 1, "value": 800.0},
                            {"alias": 2, "value": 95.0},
                        ],
                    }
                )
                pub.publish(data_topic, ddata, qos=1).wait_for_publish()
                msg = received.get(timeout=10.0)
                assert msg["metrics"][0]["is_null"] is False
                assert msg["metrics"][0]["value"] == 100.0

            # 3. Silent shift->hour drift via alias-only DDATA -> MUST emit is_null=True, BAD_SEMANTIC_DRIFT, ⊥
            responder.register_field_semantics(
                iri=iri,
                model_version="1.0.0",
                metadata={"unit": "{units}/h", "time_base": "1h"},
            )
            drift_ddata = json.dumps(
                {
                    "timestamp": 1766664700000,
                    "metrics": [
                        {"alias": 1, "value": 100.0},
                        {"alias": 2, "value": 95.0},
                    ],
                }
            )
            pub.publish(data_topic, drift_ddata, qos=1).wait_for_publish()
            drift_msg = received.get(timeout=10.0)
            dm = drift_msg["metrics"][0]
            assert dm["is_null"] is True
            assert dm["value"] is None
            assert dm["quality"] == "BAD_SEMANTIC_DRIFT"
            assert dm["properties"]["symbol"] == "⊥"

            # 4. Recovery alias-only DDATA -> v2 GOOD at 100.0
            rec_ddata = json.dumps(
                {
                    "timestamp": 1766664760000,
                    "metrics": [
                        {"alias": 1, "value": 100.0},
                        {"alias": 2, "value": 95.0},
                    ],
                }
            )
            pub.publish(data_topic, rec_ddata, qos=1).wait_for_publish()
            rec_msg = received.get(timeout=10.0)
            rm = rec_msg["metrics"][0]
            assert rm["is_null"] is False
            assert rm["quality"] == "GOOD"
            assert rm["value"] == 100.0
            assert rm["properties"]["mapping_version"] == 2
    finally:
        pub.loop_stop()
        pub.disconnect()
        verifier.loop_stop()
        verifier.disconnect()

    print(
        f"[PASS] 2/5 Live Mosquitto MQTT/Sparkplug B JSON ({host}:{port}): "
        "DBIRTH alias -> 10 GOOD -> BAD_SEMANTIC_DRIFT (⊥) -> v2 GOOD"
    )


async def verify_live_kafka_redpanda(bootstrap_servers: str) -> None:
    from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

    host, port_s = bootstrap_servers.split(":", 1)
    _wait_for_tcp(host, int(port_s))

    run_id = uuid.uuid4().hex[:8]
    raw_topic = f"supplier.capacity.raw.{run_id}"
    clean_topic = f"assembler.capacity.clean.{run_id}"
    dlq_topic = f"assembler.capacity.quarantine.dlq.{run_id}"
    mid = f"live:kafka:capacity:{run_id}"
    iri = f"urn:live:kafka:capacity:{run_id}"
    tp_val = "00-11223344556677889900aabbccddeeff-1122334455667788-01"

    sidecar, responder = _make_shift_to_hour_sidecar(
        mapping_id=mid, source_iri=iri, secret="live-kafka-secret"
    )

    # Produce 10 healthy + 1 drifted + 1 recovery message into raw_topic
    producer = AIOKafkaProducer(bootstrap_servers=bootstrap_servers)
    await producer.start()
    try:
        for i in range(10):
            payload = json.dumps(
                {
                    "mapping_id": mid,
                    "source_iri": iri,
                    "raw_value": 800.0,
                    "reference_signals": {"delivered_units": 95.0},
                }
            ).encode("utf-8")
            await producer.send_and_wait(
                raw_topic,
                key=f"plant-{i}".encode(),
                value=payload,
                headers=[("traceparent", tp_val.encode("utf-8"))],
            )
    finally:
        await producer.stop()

    processor = KafkaStreamProcessor(
        target=InProcessSidecarTarget(sidecar),
        output_topic=clean_topic,
        quarantine_topic=dlq_topic,
    )
    bridge = AsyncKafkaDriftBridge(
        bootstrap_servers=bootstrap_servers,
        input_topic=raw_topic,
        group_id=f"driftbridge-smoke-{run_id}",
        processor=processor,
    )
    async with bridge:
        warm_routed = await bridge.run_batch(max_records=10, timeout_ms=10000)
        assert len(warm_routed) == 10
        assert all(not r.quarantined and r.topic == clean_topic for r in warm_routed)

        # Flip partner semantics & produce drifted + recovery records
        responder.register_field_semantics(
            iri=iri,
            model_version="1.0.0",
            metadata={"unit": "{units}/h", "time_base": "1h"},
        )
        producer2 = AIOKafkaProducer(bootstrap_servers=bootstrap_servers)
        await producer2.start()
        try:
            for tag in ("drift", "recover"):
                payload = json.dumps(
                    {
                        "mapping_id": mid,
                        "source_iri": iri,
                        "raw_value": 100.0,
                        "reference_signals": {"delivered_units": 95.0},
                    }
                ).encode("utf-8")
                await producer2.send_and_wait(
                    raw_topic,
                    key=tag.encode("utf-8"),
                    value=payload,
                    headers=[("traceparent", tp_val.encode("utf-8"))],
                )
        finally:
            await producer2.stop()

        post_routed = await bridge.run_batch(max_records=2, timeout_ms=10000)
        assert len(post_routed) == 2
        assert post_routed[0].quarantined is True
        assert post_routed[0].topic == dlq_topic
        assert post_routed[1].quarantined is False
        assert post_routed[1].topic == clean_topic

    # Independently consume BOTH clean_topic and dlq_topic from Redpanda to verify strict DLQ isolation!
    clean_msgs: list[dict[str, Any]] = []
    clean_consumer = AIOKafkaConsumer(
        clean_topic,
        bootstrap_servers=bootstrap_servers,
        group_id=f"verify-clean-{run_id}",
        auto_offset_reset="earliest",
    )
    await clean_consumer.start()
    try:
        while len(clean_msgs) < 11:
            batches = await clean_consumer.getmany(timeout_ms=5000, max_records=20)
            if not batches:
                break
            for msgs in batches.values():
                for m in msgs:
                    clean_msgs.append(json.loads(m.value.decode("utf-8")))
    finally:
        await clean_consumer.stop()

    assert len(clean_msgs) == 11, f"Expected 11 clean records, got {len(clean_msgs)}"
    assert all(m["quarantined"] is False and m["value"] == 100.0 for m in clean_msgs)
    assert clean_msgs[-1]["mapping_version"] == 2

    dlq_records: list[tuple[dict[str, Any], dict[str, str]]] = []
    dlq_consumer = AIOKafkaConsumer(
        dlq_topic,
        bootstrap_servers=bootstrap_servers,
        group_id=f"verify-dlq-{run_id}",
        auto_offset_reset="earliest",
    )
    await dlq_consumer.start()
    try:
        while len(dlq_records) < 1:
            batches = await dlq_consumer.getmany(timeout_ms=5000, max_records=5)
            if not batches:
                break
            for msgs in batches.values():
                for m in msgs:
                    hdr_map = {
                        str(k): (v.decode("utf-8") if v is not None else "")
                        for k, v in (m.headers or [])
                    }
                    dlq_records.append((json.loads(m.value.decode("utf-8")), hdr_map))
    finally:
        await dlq_consumer.stop()

    assert len(dlq_records) == 1, f"Expected 1 DLQ record, got {len(dlq_records)}"
    dlq_body, dlq_hdrs = dlq_records[0]
    assert dlq_body["status"] == "QUARANTINED_BOTTOM"
    assert dlq_body["value"] is None
    assert dlq_body["sentinel_json_ld"]["symbol"] == "⊥"
    assert dlq_hdrs["driftbridge-status"] == "QUARANTINED_BOTTOM"
    assert dlq_hdrs["driftbridge-symbol"] == "⊥"
    assert dlq_hdrs["traceparent"] == tp_val

    print(
        f"[PASS] 3/5 Live Redpanda Kafka DLQ ({bootstrap_servers}): "
        "11 clean ACTIVE on output_topic, 1 ⊥ isolated on quarantine DLQ with traceparent"
    )


def verify_live_mqtt_sparkplug_protobuf(host: str, port: int) -> None:
    import paho.mqtt.client as mqtt

    _wait_for_tcp(host, port)
    run_id = uuid.uuid4().hex[:8]
    mid = f"live:mqtt:proto:{run_id}"
    iri = f"urn:live:mqtt:proto:{run_id}"
    out_topic = f"spBv1.0/plantProto/DDATA/driftbridge/press_{run_id}"
    birth_topic = f"spBv1.0/plantProto/DBIRTH/edge01/press_{run_id}"
    data_topic = f"spBv1.0/plantProto/DDATA/edge01/press_{run_id}"

    sidecar, responder = _make_shift_to_hour_sidecar(
        mapping_id=mid, source_iri=iri, secret="live-proto-secret"
    )
    processor = SparkplugBridgeProcessor(
        target=InProcessSidecarTarget(sidecar),
        bindings=[
            SparkplugMetricBinding(
                mapping_id=mid,
                metric_name="capacity",
                source_iri=iri,
                output_topic=out_topic,
                reference_metrics={"delivered_units": "delivered_units"},
            )
        ],
    )

    received: queue.Queue[bytes] = queue.Queue()
    sub_ready = threading.Event()
    verifier = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"driftbridge-proto-ver-{run_id}",
    )

    def _on_connect(cl: Any, _ud: Any, _fl: Any, rc: Any, _pr: Any) -> None:
        if not getattr(rc, "is_failure", False):
            cl.subscribe(out_topic, qos=1)
            sub_ready.set()

    verifier.on_connect = _on_connect
    verifier.on_message = lambda _cl, _ud, msg: received.put(bytes(msg.payload))
    verifier.connect(host, port, keepalive=30)
    verifier.loop_start()

    pub = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"driftbridge-proto-pub-{run_id}",
    )
    pub_ready = threading.Event()
    pub.on_connect = lambda *_a: pub_ready.set()
    pub.connect(host, port, keepalive=30)
    pub.loop_start()

    connector = MqttSparkplugConnector(
        broker_host=host,
        broker_port=port,
        subscribe_topics=[f"spBv1.0/plantProto/+/edge01/press_{run_id}"],
        processor=processor,
        client_id=f"driftbridge-proto-bridge-{run_id}",
    )

    try:
        assert sub_ready.wait(timeout=10.0)
        assert pub_ready.wait(timeout=10.0)
        with connector:
            time.sleep(0.15)
            birth_wire = encode_sparkplug_payload(
                {
                    "timestamp": 1766664000000,
                    "metrics": [
                        {"name": "capacity", "alias": 1, "value": 800.0},
                        {"name": "delivered_units", "alias": 2, "value": 95.0},
                    ],
                }
            )
            pub.publish(birth_topic, birth_wire, qos=1).wait_for_publish()
            dec0 = decode_sparkplug_payload(received.get(timeout=10.0))
            assert dec0["metrics"][0]["is_null"] is False and dec0["metrics"][0]["value"] == 100.0

            for i in range(9):
                d_wire = encode_sparkplug_payload(
                    {
                        "timestamp": 1766664060000 + i * 60000,
                        "metrics": [
                            {"alias": 1, "value": 800.0},
                            {"alias": 2, "value": 95.0},
                        ],
                    }
                )
                pub.publish(data_topic, d_wire, qos=1).wait_for_publish()
                dec = decode_sparkplug_payload(received.get(timeout=10.0))
                assert dec["metrics"][0]["value"] == 100.0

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
            pub.publish(data_topic, drift_wire, qos=1).wait_for_publish()
            dec_drift = decode_sparkplug_payload(received.get(timeout=10.0))
            dm = dec_drift["metrics"][0]
            assert dm["is_null"] is True
            assert dm["value"] is None
            assert dm["properties"]["quality"] == "BAD_SEMANTIC_DRIFT"
            assert dm["properties"]["symbol"] == "⊥"

            pub.publish(data_topic, drift_wire, qos=1).wait_for_publish()
            dec_rec = decode_sparkplug_payload(received.get(timeout=10.0))
            rm = dec_rec["metrics"][0]
            assert rm["is_null"] is False
            assert rm["value"] == 100.0
            assert rm["properties"]["mapping_version"] == "2"
    finally:
        pub.loop_stop()
        pub.disconnect()
        verifier.loop_stop()
        verifier.disconnect()

    print(
        f"[PASS] 4/5 Live Mosquitto Binary Sparkplug B Protobuf ({host}:{port}): "
        "binary DBIRTH alias -> 10 GOOD -> binary is_null=True (⊥) -> binary v2 GOOD"
    )


async def verify_live_kafka_avro_schema_registry(
    bootstrap_servers: str, schema_registry_url: str
) -> None:
    from aiokafka import AIOKafkaProducer

    sr_host_port = schema_registry_url.replace("http://", "").replace("https://", "").split("/")[0]
    sr_host, sr_port_s = sr_host_port.split(":", 1)
    _wait_for_tcp(sr_host, int(sr_port_s))

    run_id = uuid.uuid4().hex[:8]
    raw_topic = f"supplier.capacity.avro.{run_id}"
    clean_topic = f"assembler.capacity.avro.clean.{run_id}"
    dlq_topic = f"assembler.capacity.avro.dlq.{run_id}"
    mid = f"live:kafka:avro:{run_id}"
    iri = f"urn:live:kafka:avro:{run_id}"

    avro_schema = {
        "type": "record",
        "name": "CapacityAvro",
        "namespace": "io.driftbridge.live",
        "fields": [
            {"name": "mapping_id", "type": "string"},
            {"name": "source_iri", "type": "string"},
            {"name": "raw_value", "type": "double"},
            {"name": "source_model_version", "type": "string", "default": "1.0.0"},
            {"name": "reference_signals", "type": {"type": "map", "values": "double"}},
        ],
    }

    sidecar, responder = _make_shift_to_hour_sidecar(
        mapping_id=mid, source_iri=iri, secret="live-avro-secret"
    )

    with SchemaRegistryClient(schema_registry_url) as sr:
        schema_id = sr.register_schema(f"{raw_topic}-value", avro_schema, schema_type="AVRO")

        producer = AIOKafkaProducer(bootstrap_servers=bootstrap_servers)
        await producer.start()
        try:
            for _ in range(10):
                wire = encode_confluent_wire_frame(
                    {
                        "mapping_id": mid,
                        "source_iri": iri,
                        "raw_value": 800.0,
                        "source_model_version": "1.0.0",
                        "reference_signals": {"delivered_units": 95.0},
                    },
                    schema_id=schema_id,
                    schema_type="AVRO",
                    schema=avro_schema,
                )
                await producer.send_and_wait(raw_topic, value=wire)
        finally:
            await producer.stop()

        processor = KafkaStreamProcessor(
            target=InProcessSidecarTarget(sidecar),
            output_topic=clean_topic,
            quarantine_topic=dlq_topic,
            schema_registry=sr,
        )
        bridge = AsyncKafkaDriftBridge(
            bootstrap_servers=bootstrap_servers,
            input_topic=raw_topic,
            group_id=f"driftbridge-avro-{run_id}",
            processor=processor,
        )
        async with bridge:
            warm = await bridge.run_batch(max_records=10, timeout_ms=10000)
            assert len(warm) == 10 and all(not r.quarantined for r in warm)

            responder.register_field_semantics(
                iri=iri,
                model_version="1.0.0",
                metadata={"unit": "{units}/h", "time_base": "1h"},
            )
            producer2 = AIOKafkaProducer(bootstrap_servers=bootstrap_servers)
            await producer2.start()
            try:
                for _ in range(2):
                    drift_wire = encode_confluent_wire_frame(
                        {
                            "mapping_id": mid,
                            "source_iri": iri,
                            "raw_value": 100.0,
                            "source_model_version": "1.0.0",
                            "reference_signals": {"delivered_units": 95.0},
                        },
                        schema_id=schema_id,
                        schema_type="AVRO",
                        schema=avro_schema,
                    )
                    await producer2.send_and_wait(raw_topic, value=drift_wire)
            finally:
                await producer2.stop()

            post = await bridge.run_batch(max_records=2, timeout_ms=10000)
            assert len(post) == 2
            assert post[0].quarantined is True and post[0].topic == dlq_topic
            assert dict(post[0].headers)["driftbridge-schema-id"] == str(schema_id).encode()
            assert post[1].quarantined is False and post[1].topic == clean_topic
            assert json.loads(post[1].value.decode("utf-8"))["mapping_version"] == 2

    print(
        f"[PASS] 5/5 Live Redpanda Schema Registry + 5-Byte Avro ({schema_registry_url}): "
        f"registered schema_id={schema_id}, 10 clean -> ⊥ DLQ -> v2 clean"
    )


async def main() -> None:
    mqtt_host = os.environ.get("DRIFTBRIDGE_MQTT_HOST", "127.0.0.1")
    mqtt_port = int(os.environ.get("DRIFTBRIDGE_MQTT_PORT", "1883"))
    kafka_bootstrap = os.environ.get("DRIFTBRIDGE_KAFKA_BOOTSTRAP", "127.0.0.1:19092")
    schema_registry_url = os.environ.get("DRIFTBRIDGE_SCHEMA_REGISTRY_URL", "http://127.0.0.1:18081")

    await verify_live_opcua()
    verify_live_mqtt_mosquitto(mqtt_host, mqtt_port)
    await verify_live_kafka_redpanda(kafka_bootstrap)
    verify_live_mqtt_sparkplug_protobuf(mqtt_host, mqtt_port)
    await verify_live_kafka_avro_schema_registry(kafka_bootstrap, schema_registry_url)
    print("ALL 5 LIVE INDUSTRIAL CONNECTOR E2E CHECKS PASSED!")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        print(f"[FAIL] Live connector smoke failed: {exc!r}", file=sys.stderr)
        raise
