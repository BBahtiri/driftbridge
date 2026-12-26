"""Apache Kafka stream connector (`aiokafka`) with strict Quarantine Dead-Letter Topic routing."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from driftbridge.connectors.base import OptionalDependencyError, SidecarTarget
from driftbridge.connectors.schema_registry import (
    CONFLUENT_MAGIC_BYTE,
    SchemaRegistryClient,
    decode_confluent_wire_frame,
)
from driftbridge.core.models import SignalObservation, utc_now


@dataclass(frozen=True)
class KafkaInboundRecord:
    """Normalized Kafka consumer record (decoupled from aiokafka for offline testing)."""

    topic: str
    value: bytes
    key: bytes | None = None
    headers: list[tuple[str, bytes]] = field(default_factory=list)


@dataclass(frozen=True)
class KafkaOutboundRecord:
    """Routed Kafka producer record targeting either `output_topic` (ACTIVE) or `quarantine_topic` (⊥ DLQ)."""

    topic: str
    value: bytes
    key: bytes | None = None
    headers: list[tuple[str, bytes]] = field(default_factory=list)
    quarantined: bool = False


def _extract_header(headers: list[tuple[str, bytes]], name: str) -> str | None:
    target = name.lower()
    for k, v in headers:
        if k.lower() == target:
            try:
                return v.decode("utf-8")
            except UnicodeDecodeError:
                return None
    return None


class KafkaStreamProcessor:
    """Pure-Python Kafka record processor enforcing strict Quarantine Dead-Letter Topic isolation."""

    def __init__(
        self,
        *,
        target: SidecarTarget,
        output_topic: str,
        quarantine_topic: str,
        default_mapping_id: str | None = None,
        default_source_iri: str | None = None,
        schema_registry: SchemaRegistryClient | None = None,
    ) -> None:
        if output_topic == quarantine_topic:
            raise ValueError("output_topic and quarantine_topic must be distinct to enforce ⊥ isolation.")
        self.target = target
        self.output_topic = output_topic
        self.quarantine_topic = quarantine_topic
        self.default_mapping_id = default_mapping_id
        self.default_source_iri = default_source_iri
        self.schema_registry = schema_registry

    def process_record(
        self,
        record: KafkaInboundRecord,
        *,
        auto_repair: bool = True,
    ) -> KafkaOutboundRecord:
        schema_id: int | None = None
        if len(record.value) >= 5 and record.value[0] == CONFLUENT_MAGIC_BYTE:
            if self.schema_registry is None:
                raise ValueError(
                    "Kafka record uses Confluent 5-byte wire framing (0x00) but no schema_registry is configured."
                )
            schema_id, doc = decode_confluent_wire_frame(
                record.value, registry=self.schema_registry
            )
        else:
            doc = json.loads(record.value.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("Kafka record payload must be a JSON object.")

        # Support CloudEvents `data` envelope cleanly alongside plain SignalObservation JSON
        body = doc["data"] if ("specversion" in doc and isinstance(doc.get("data"), dict)) else doc
        mapping_id = str(body.get("mapping_id") or self.default_mapping_id or "")
        source_iri = str(body.get("source_iri") or self.default_source_iri or "")
        if not mapping_id or not source_iri:
            raise ValueError("Kafka record missing required mapping_id or source_iri.")
        if "raw_value" not in body or body["raw_value"] is None or isinstance(body["raw_value"], bool):
            raise ValueError("Kafka record missing valid non-boolean raw_value.")

        obs = SignalObservation(
            mapping_id=mapping_id,
            timestamp=body.get("timestamp") or utc_now(),
            raw_value=body["raw_value"],
            source_iri=source_iri,
            source_model_version=str(body.get("source_model_version", "1.0.0")),
            source_unit=body.get("source_unit"),
            context_iri=body.get("context_iri"),
            reference_signals=dict(body.get("reference_signals") or {}),
        )
        incoming_tp = _extract_header(record.headers, "traceparent") or (
            doc.get("traceparent") if isinstance(doc.get("traceparent"), str) else None
        )
        outcome = self.target.translate(obs, auto_repair=auto_repair, traceparent=incoming_tp)
        tp_bytes = (outcome.traceparent or "").encode("utf-8")
        schema_hdr: list[tuple[str, bytes]] = (
            [("driftbridge-schema-id", str(schema_id).encode("utf-8"))]
            if schema_id is not None
            else []
        )

        if outcome.quarantined or outcome.value is None:
            dlq_payload: dict[str, Any] = {
                "mapping_id": outcome.mapping_id,
                "mapping_version": outcome.mapping_version,
                "status": "QUARANTINED_BOTTOM",
                "quarantined": True,
                "value": None,
                "sentinel_json_ld": outcome.sentinel_json_ld,
                "source_topic": record.topic,
                "traceparent": outcome.traceparent,
                "provenance_envelope": outcome.provenance_envelope,
            }
            if schema_id is not None:
                dlq_payload["schema_id"] = schema_id
            return KafkaOutboundRecord(
                topic=self.quarantine_topic,
                key=record.key,
                value=json.dumps(dlq_payload).encode("utf-8"),
                headers=[
                    ("driftbridge-status", b"QUARANTINED_BOTTOM"),
                    ("driftbridge-symbol", "⊥".encode()),
                    ("driftbridge-mapping-id", outcome.mapping_id.encode("utf-8")),
                    ("driftbridge-version", str(outcome.mapping_version).encode("utf-8")),
                    ("traceparent", tp_bytes),
                    *schema_hdr,
                ],
                quarantined=True,
            )

        clean_payload: dict[str, Any] = {
            "mapping_id": outcome.mapping_id,
            "mapping_version": outcome.mapping_version,
            "status": outcome.status.value,
            "quarantined": False,
            "value": outcome.value,
            "source_topic": record.topic,
            "traceparent": outcome.traceparent,
            "provenance_envelope": outcome.provenance_envelope,
        }
        if schema_id is not None:
            clean_payload["schema_id"] = schema_id
        return KafkaOutboundRecord(
            topic=self.output_topic,
            key=record.key,
            value=json.dumps(clean_payload).encode("utf-8"),
            headers=[
                ("driftbridge-status", b"ACTIVE"),
                ("driftbridge-mapping-id", outcome.mapping_id.encode("utf-8")),
                ("driftbridge-version", str(outcome.mapping_version).encode("utf-8")),
                ("traceparent", tp_bytes),
                *schema_hdr,
            ],
            quarantined=False,
        )


class AsyncKafkaDriftBridge:
    """Live `aiokafka` consumer/producer bridge routing healthy records to output_topic and ⊥ to DLQ."""

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        input_topic: str,
        group_id: str,
        processor: KafkaStreamProcessor,
        auto_offset_reset: str = "earliest",
        auto_repair: bool = True,
    ) -> None:
        self.bootstrap_servers = bootstrap_servers
        self.input_topic = input_topic
        self.group_id = group_id
        self.processor = processor
        self.auto_offset_reset = auto_offset_reset
        self.auto_repair = auto_repair
        self._consumer: Any = None
        self._producer: Any = None

    async def start(self) -> None:
        try:
            from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
        except ImportError as exc:
            raise OptionalDependencyError("aiokafka", "AsyncKafkaDriftBridge") from exc

        self._consumer = AIOKafkaConsumer(
            self.input_topic,
            bootstrap_servers=self.bootstrap_servers,
            group_id=self.group_id,
            auto_offset_reset=self.auto_offset_reset,
        )
        self._producer = AIOKafkaProducer(bootstrap_servers=self.bootstrap_servers)
        await self._consumer.start()
        await self._producer.start()

    async def stop(self) -> None:
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def __aenter__(self) -> AsyncKafkaDriftBridge:
        await self.start()
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.stop()

    async def run_batch(
        self,
        *,
        max_records: int,
        timeout_ms: int = 5000,
    ) -> list[KafkaOutboundRecord]:
        """Consume up to `max_records` Kafka messages, translate/quarantine them, and publish to routed topics."""
        if self._consumer is None or self._producer is None:
            raise RuntimeError("AsyncKafkaDriftBridge is not started.")

        routed: list[KafkaOutboundRecord] = []
        while len(routed) < max_records:
            batches = await self._consumer.getmany(
                timeout_ms=timeout_ms,
                max_records=max_records - len(routed),
            )
            if not batches:
                break
            for _tp, msgs in batches.items():
                for msg in msgs:
                    hdrs = [
                        (str(k), bytes(v) if v is not None else b"")
                        for k, v in (msg.headers or [])
                    ]
                    inbound = KafkaInboundRecord(
                        topic=str(msg.topic),
                        key=bytes(msg.key) if msg.key is not None else None,
                        value=bytes(msg.value),
                        headers=hdrs,
                    )
                    out = self.processor.process_record(inbound, auto_repair=self.auto_repair)
                    await self._producer.send_and_wait(
                        out.topic,
                        value=out.value,
                        key=out.key,
                        headers=out.headers,
                    )
                    routed.append(out)
        return routed
