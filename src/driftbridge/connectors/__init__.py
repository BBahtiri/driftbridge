"""Industrial OT/IT transport connectors for DriftBridge v0.4 (OPC UA, MQTT/Sparkplug B, Kafka, Catena-X EDC)."""

from driftbridge.connectors.base import (
    ConnectorOutcome,
    HttpSidecarTarget,
    InProcessSidecarTarget,
    OptionalDependencyError,
    SidecarTarget,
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

__all__ = [
    "AsyncKafkaDriftBridge",
    "ConnectorOutcome",
    "EmbeddedOpcUaPlantServer",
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
    "SparkplugMetricBinding",
    "SparkplugTopic",
    "map_opcua_eu_to_ucum",
    "parse_sparkplug_topic",
]
