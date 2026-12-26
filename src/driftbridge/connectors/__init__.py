"""Industrial OT/IT transport connectors for DriftBridge v0.4 (OPC UA, MQTT/Sparkplug B, Kafka, Catena-X EDC)."""

from driftbridge.connectors.base import (
    ConnectorOutcome,
    HttpSidecarTarget,
    InProcessSidecarTarget,
    OptionalDependencyError,
    SidecarTarget,
)
from driftbridge.connectors.catenax_edc import (
    CatenaXEdcConnector,
    EdcAssetBinding,
    EdcNegotiationError,
    EndpointDataReference,
)
from driftbridge.connectors.kafka import (
    AsyncKafkaDriftBridge,
    KafkaInboundRecord,
    KafkaOutboundRecord,
    KafkaStreamProcessor,
)
from driftbridge.connectors.mqtt_sparkplug import (
    MqttOutboundMessage,
    MqttSparkplugConnector,
    SparkplugAliasEntry,
    SparkplugBirthCache,
    SparkplugBridgeProcessor,
    SparkplugMetricBinding,
    SparkplugTopic,
    parse_sparkplug_topic,
)
from driftbridge.connectors.opcua import (
    EmbeddedOpcUaPlantServer,
    OpcUaConnector,
    OpcUaNodeBinding,
    map_opcua_eu_to_ucum,
)
from driftbridge.connectors.sparkplug_proto import (
    SparkplugDataType,
    SparkplugProtobufError,
    decode_sparkplug_payload,
    encode_sparkplug_payload,
)

__all__ = [
    "AsyncKafkaDriftBridge",
    "CatenaXEdcConnector",
    "ConnectorOutcome",
    "EdcAssetBinding",
    "EdcNegotiationError",
    "EmbeddedOpcUaPlantServer",
    "EndpointDataReference",
    "HttpSidecarTarget",
    "InProcessSidecarTarget",
    "KafkaInboundRecord",
    "KafkaOutboundRecord",
    "KafkaStreamProcessor",
    "MqttOutboundMessage",
    "MqttSparkplugConnector",
    "OpcUaConnector",
    "OpcUaNodeBinding",
    "OptionalDependencyError",
    "SidecarTarget",
    "SparkplugAliasEntry",
    "SparkplugBirthCache",
    "SparkplugBridgeProcessor",
    "SparkplugDataType",
    "SparkplugMetricBinding",
    "SparkplugProtobufError",
    "SparkplugTopic",
    "decode_sparkplug_payload",
    "encode_sparkplug_payload",
    "map_opcua_eu_to_ucum",
    "parse_sparkplug_topic",
]
