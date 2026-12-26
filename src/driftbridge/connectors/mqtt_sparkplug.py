"""MQTT / Sparkplug B industrial connector (`paho-mqtt`) with birth-alias caching and ⊥ null-quality encoding."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from driftbridge.connectors.base import OptionalDependencyError, SidecarTarget
from driftbridge.connectors.sparkplug_proto import (
    decode_sparkplug_payload,
    encode_sparkplug_payload,
)
from driftbridge.core.models import SignalObservation, utc_now


@dataclass(frozen=True)
class SparkplugTopic:
    """Parsed Eclipse Sparkplug B MQTT topic (`spBv1.0/<group>/<type>/<edge>[/<device>]`)."""

    namespace: str
    group_id: str
    message_type: str
    edge_node_id: str
    device_id: str | None = None

    @property
    def entity_key(self) -> str:
        return (
            f"{self.group_id}/{self.edge_node_id}/{self.device_id}"
            if self.device_id
            else f"{self.group_id}/{self.edge_node_id}"
        )


def parse_sparkplug_topic(topic: str) -> SparkplugTopic:
    """Parse a Sparkplug B topic string; falls back cleanly for plain custom MQTT telemetry topics."""
    parts = [p for p in topic.strip().split("/") if p]
    if len(parts) >= 4 and parts[0] == "spBv1.0":
        return SparkplugTopic(
            namespace=parts[0],
            group_id=parts[1],
            message_type=parts[2].upper(),
            edge_node_id=parts[3],
            device_id=parts[4] if len(parts) >= 5 else None,
        )
    if len(parts) >= 2:
        return SparkplugTopic(
            namespace="mqtt",
            group_id=parts[0],
            message_type="DDATA",
            edge_node_id=parts[1],
            device_id="/".join(parts[2:]) if len(parts) > 2 else None,
        )
    raise ValueError(f"Unsupported MQTT/Sparkplug topic format: {topic!r}")


@dataclass(frozen=True)
class SparkplugAliasEntry:
    """Cached metric identity and optional engineering unit learned from NBIRTH/DBIRTH."""

    name: str
    unit: str | None = None


class SparkplugBirthCache:
    """Caches Sparkplug B numeric metric aliases and birth units per edge node / device."""

    def __init__(self) -> None:
        self._by_entity: dict[str, dict[int, SparkplugAliasEntry]] = {}
        self._units_by_name: dict[str, dict[str, str]] = {}

    def record_birth(self, entity_key: str, metrics: list[dict[str, Any]]) -> None:
        alias_map = self._by_entity.setdefault(entity_key, {})
        unit_map = self._units_by_name.setdefault(entity_key, {})
        for m in metrics:
            name = m.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            cleaned_name = name.strip()
            props = m.get("properties") if isinstance(m.get("properties"), dict) else {}
            unit = props.get("unit") if isinstance(props.get("unit"), str) else None
            if unit:
                unit_map[cleaned_name] = unit
            alias = m.get("alias")
            if isinstance(alias, int) and not isinstance(alias, bool):
                alias_map[alias] = SparkplugAliasEntry(name=cleaned_name, unit=unit)

    def resolve_metric(
        self,
        entity_key: str,
        metric: dict[str, Any],
    ) -> tuple[str | None, str | None]:
        props = metric.get("properties") if isinstance(metric.get("properties"), dict) else {}
        inline_unit = props.get("unit") if isinstance(props.get("unit"), str) else None
        name = metric.get("name")
        if isinstance(name, str) and name.strip():
            cleaned = name.strip()
            unit = inline_unit or self._units_by_name.get(entity_key, {}).get(cleaned)
            return cleaned, unit
        alias = metric.get("alias")
        if isinstance(alias, int) and not isinstance(alias, bool):
            entry = self._by_entity.get(entity_key, {}).get(alias)
            if entry is not None:
                return entry.name, inline_unit or entry.unit
        return None, inline_unit


class SparkplugMetricBinding(BaseModel):
    """Maps a named Sparkplug metric (and optional reference metrics) to a DriftBridge mapping & outbound topic."""

    mapping_id: str
    metric_name: str
    source_iri: str
    output_topic: str
    model_version: str = "1.0.0"
    reference_metrics: dict[str, str] = Field(default_factory=dict)
    include_unit_tag: bool = False


@dataclass(frozen=True)
class MqttOutboundMessage:
    """Encoded outbound MQTT publish ready for paho-mqtt or offline inspection."""

    topic: str
    payload: bytes
    qos: int = 1
    retain: bool = False
    quarantined: bool = False


class SparkplugBridgeProcessor:
    """Pure-Python Sparkplug B codec & processor (JSON & binary Protobuf) translating MQTT payloads through DriftBridge."""

    def __init__(
        self,
        *,
        target: SidecarTarget,
        bindings: list[SparkplugMetricBinding],
        birth_cache: SparkplugBirthCache | None = None,
        output_format: Literal["auto", "json", "protobuf"] = "auto",
    ) -> None:
        self.target = target
        self.bindings = list(bindings)
        self.birth_cache = birth_cache or SparkplugBirthCache()
        self.output_format = output_format

    def process_message(
        self,
        topic: str,
        payload: bytes,
        *,
        auto_repair: bool = True,
    ) -> list[MqttOutboundMessage]:
        parsed_topic = parse_sparkplug_topic(topic)
        is_json_wire = payload.lstrip()[:1] == b"{"
        doc = json.loads(payload.decode("utf-8")) if is_json_wire else decode_sparkplug_payload(payload)
        if not isinstance(doc, dict):
            return []

        raw_metrics = doc.get("metrics")
        if not isinstance(raw_metrics, list):
            return []

        if parsed_topic.message_type in ("NBIRTH", "DBIRTH"):
            self.birth_cache.record_birth(parsed_topic.entity_key, raw_metrics)

        ts_ms = doc.get("timestamp")
        obs_ts = (
            datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=UTC)
            if isinstance(ts_ms, (int, float)) and not isinstance(ts_ms, bool)
            else utc_now()
        )
        traceparent = (
            doc.get("traceparent")
            if isinstance(doc.get("traceparent"), str)
            else (doc.get("uuid") if isinstance(doc.get("uuid"), str) else None)
        )

        resolved_values: dict[str, float | str] = {}
        resolved_units: dict[str, str | None] = {}
        for m in raw_metrics:
            if not isinstance(m, dict) or m.get("is_null"):
                continue
            name, unit = self.birth_cache.resolve_metric(parsed_topic.entity_key, m)
            if name is None or "value" not in m or m["value"] is None:
                continue
            val = m["value"]
            if isinstance(val, bool):
                continue
            resolved_values[name] = val if isinstance(val, str) else float(val)
            resolved_units[name] = unit

        emit_protobuf = (
            self.output_format == "protobuf"
            or (self.output_format == "auto" and not is_json_wire)
        )

        outbound: list[MqttOutboundMessage] = []
        for binding in self.bindings:
            if binding.metric_name not in resolved_values:
                continue
            refs: dict[str, float] = {}
            for ref_key, metric_ref_name in binding.reference_metrics.items():
                ref_val = resolved_values.get(metric_ref_name)
                if isinstance(ref_val, (int, float)) and not isinstance(ref_val, bool):
                    refs[ref_key] = float(ref_val)

            obs = SignalObservation(
                mapping_id=binding.mapping_id,
                timestamp=obs_ts,
                raw_value=resolved_values[binding.metric_name],
                source_iri=binding.source_iri,
                source_model_version=binding.model_version,
                source_unit=resolved_units.get(binding.metric_name) if binding.include_unit_tag else None,
                reference_signals=refs,
            )
            outcome = self.target.translate(obs, auto_repair=auto_repair, traceparent=traceparent)
            if emit_protobuf:
                if outcome.quarantined or outcome.value is None:
                    proto_metric: dict[str, Any] = {
                        "name": binding.metric_name,
                        "timestamp": int(obs_ts.timestamp() * 1000),
                        "is_null": True,
                        "value": None,
                        "properties": {
                            "quality": "BAD_SEMANTIC_DRIFT",
                            "semantic_status": "QUARANTINED_BOTTOM",
                            "symbol": "⊥",
                            "mapping_id": outcome.mapping_id,
                            "mapping_version": str(outcome.mapping_version),
                            "traceparent": outcome.traceparent or "",
                        },
                    }
                else:
                    proto_metric = {
                        "name": binding.metric_name,
                        "timestamp": int(obs_ts.timestamp() * 1000),
                        "is_null": False,
                        "value": outcome.value,
                        "properties": {
                            "quality": "GOOD",
                            "semantic_status": outcome.status.value,
                            "mapping_id": outcome.mapping_id,
                            "mapping_version": str(outcome.mapping_version),
                            "traceparent": outcome.traceparent or "",
                        },
                    }
                encoded_payload = encode_sparkplug_payload(
                    {
                        "timestamp": int(obs_ts.timestamp() * 1000),
                        "uuid": outcome.traceparent,
                        "metrics": [proto_metric],
                    }
                )
            else:
                if outcome.quarantined or outcome.value is None:
                    metric_out: dict[str, Any] = {
                        "name": binding.metric_name,
                        "value": None,
                        "is_null": True,
                        "quality": "BAD_SEMANTIC_DRIFT",
                        "properties": {
                            "semantic_status": "QUARANTINED_BOTTOM",
                            "symbol": "⊥",
                            "mapping_id": outcome.mapping_id,
                            "mapping_version": outcome.mapping_version,
                            "sentinel": outcome.sentinel_json_ld,
                        },
                    }
                else:
                    metric_out = {
                        "name": binding.metric_name,
                        "value": outcome.value,
                        "is_null": False,
                        "quality": "GOOD",
                        "properties": {
                            "semantic_status": outcome.status.value,
                            "mapping_id": outcome.mapping_id,
                            "mapping_version": outcome.mapping_version,
                        },
                    }

                out_doc = {
                    "timestamp": int(obs_ts.timestamp() * 1000),
                    "traceparent": outcome.traceparent,
                    "source_topic": topic,
                    "metrics": [metric_out],
                }
                encoded_payload = json.dumps(out_doc).encode("utf-8")

            outbound.append(
                MqttOutboundMessage(
                    topic=binding.output_topic,
                    payload=encoded_payload,
                    quarantined=outcome.quarantined,
                )
            )
        return outbound


class MqttSparkplugConnector:
    """Live `paho-mqtt` bridge subscribing to Sparkplug B topics and publishing translated / ⊥ outputs."""

    def __init__(
        self,
        *,
        broker_host: str,
        broker_port: int = 1883,
        subscribe_topics: list[str],
        processor: SparkplugBridgeProcessor,
        client_id: str = "driftbridge-sparkplug-bridge",
        username: str | None = None,
        password: str | None = None,
        auto_repair: bool = True,
    ) -> None:
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.subscribe_topics = list(subscribe_topics)
        self.processor = processor
        self.client_id = client_id
        self._username = username
        self._password = password
        self.auto_repair = auto_repair
        self._client: Any = None
        self._connected = threading.Event()
        self.messages_processed: int = 0

    def __repr__(self) -> str:
        return (
            f"MqttSparkplugConnector(broker={self.broker_host!r}:{self.broker_port}, "
            f"topics={self.subscribe_topics!r})"
        )

    def start(self, *, connect_timeout_s: float = 10.0) -> None:
        try:
            import paho.mqtt.client as mqtt
        except ImportError as exc:
            raise OptionalDependencyError("paho-mqtt", "MqttSparkplugConnector") from exc

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
        )
        if self._username is not None:
            client.username_pw_set(self._username, self._password)

        def _on_connect(cl: Any, _userdata: Any, _flags: Any, reason_code: Any, _props: Any) -> None:
            if not getattr(reason_code, "is_failure", False):
                for topic in self.subscribe_topics:
                    cl.subscribe(topic, qos=1)
                self._connected.set()

        def _on_message(cl: Any, _userdata: Any, msg: Any) -> None:
            try:
                outbound = self.processor.process_message(
                    msg.topic,
                    bytes(msg.payload),
                    auto_repair=self.auto_repair,
                )
                for out_msg in outbound:
                    cl.publish(out_msg.topic, out_msg.payload, qos=out_msg.qos, retain=out_msg.retain)
                self.messages_processed += 1
            except Exception:
                # Never crash the paho network thread on malformed wire frames
                pass

        client.on_connect = _on_connect
        client.on_message = _on_message
        self._connected.clear()
        client.connect(self.broker_host, self.broker_port, keepalive=30)
        client.loop_start()
        self._client = client
        if not self._connected.wait(timeout=connect_timeout_s):
            self.stop()
            raise TimeoutError(
                f"Timed out connecting to MQTT broker at {self.broker_host}:{self.broker_port}."
            )
        # Brief settle so subscriptions are acknowledged on the broker
        time.sleep(0.05)

    def stop(self) -> None:
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
            self._connected.clear()

    def __enter__(self) -> MqttSparkplugConnector:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()
