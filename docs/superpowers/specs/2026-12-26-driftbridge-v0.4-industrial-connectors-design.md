# DriftBridge v0.4 — Real-World Industrial Connectors & Brick/BATS Telemetry Pilot Design

**Date:** 2026-12-26  
**Branch:** `feat/driftbridge-v0.4-industrial-connectors`  
**Status:** Approved by user

## 1. Intent & Why

Bridge DriftBridge's v0.3 production sidecar directly to real OT/IT industrial protocols (**OPC UA**, **MQTT/Sparkplug B**, **Apache Kafka**, **Catena-X EDC v3**) and add a W3C **Brick Schema** + plant-historian/BATS telemetry benchmark harness—keeping core `driftbridge` lightweight via an optional `.[connectors]` extra and preserving Apache-2.0 license cleanliness.

## 2. Goals, Non-Goals & Anti-Goals

- **Goals:**
  1. Unified `SidecarTarget` abstraction (`InProcessSidecarTarget` + `HttpSidecarTarget` with RBAC `X-API-Key` and W3C `traceparent`).
  2. Real **OPC UA** connector (`asyncua`) reading engineering units/reference nodes and writing explicit OPC UA `BadDataUnavailable` status (never `0.0`) on `⊥` quarantine, verified live against an embedded `asyncua.Server`.
  3. Real **MQTT / Sparkplug B** connector (`paho-mqtt`) with pure-Python Sparkplug topic/birth-alias codec publishing explicit `is_null=true`, `quality="BAD_SEMANTIC_DRIFT"`, `symbol="⊥"` on quarantine.
  4. Real **Apache Kafka** stream bridge (`aiokafka`) enforcing **Quarantine Dead-Letter Routing**: healthy translated records go exclusively to `output_topic`, while `⊥` quarantined records go exclusively to `quarantine_topic` with `driftbridge-status: QUARANTINED_BOTTOM` and `traceparent` headers.
  5. Real **Catena-X EDC v3** client (`httpx`) executing Catalog → Contract Negotiation → EDR DataAddress → Catena-X SAMM 2.2.0 Aspect fetch → DriftBridge sidecar translation/quarantine.
  6. W3C **Brick Schema `.ttl`** RDF graph parser (`rdflib`) auto-discovering `brick:Point` units and physical co-located reference points, paired with a license-clean local CSV / seeded HVAC plant-historian benchmark harness (`driftbridge bench historian`).
  7. CLI `driftbridge connect {opcua,mqtt,kafka,edc}` + `docker/docker-compose.connectors.yml` overlay (`eclipse-mosquitto` + `redpanda`) with automated live-broker verification (`docker/smoke_connectors.py`).
- **Non-Goals:** Vendoring CC-BY-NC datasets (e.g. BATS v1.0) in the repository, binary Protobuf schema-registry deployments, or mandatory heavy OT packages in base `dependencies`.
- **Anti-Goals:** Coercing `⊥` to `0.0` or `""` on OPC UA/MQTT/Kafka outputs, leaking quarantined values onto clean Kafka output topics, or breaking offline CI when brokers/optional extras are absent.

## 3. Packaging & Constraints

- Optional dependency extra in `pyproject.toml`:
  `connectors = ["asyncua>=1.1.5", "paho-mqtt>=2.1.0", "aiokafka>=0.12.0"]`
- Pure-Python codecs (`sparkplug`, `kafka`, `catenax_edc`, `brick_historian`) work with zero optional dependencies installed; live broker clients raise an actionable `OptionalDependencyError` if `.[connectors]` is missing.
