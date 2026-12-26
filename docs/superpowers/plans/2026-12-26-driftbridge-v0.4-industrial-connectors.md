# DriftBridge v0.4 Industrial Connectors & Brick/BATS Telemetry Pilot Plan

**Goal:** Deliver real OPC UA, MQTT/Sparkplug B, Kafka (Quarantine DLQ), and Catena-X EDC v3 connectors, a W3C Brick-ontology plant-historian benchmark harness, unified `driftbridge connect` / `driftbridge bench historian` CLIs, and live-verified broker smoke tests.

**Architecture:** Place all protocol codecs and live transport clients under `src/driftbridge/connectors/` on top of a unified `SidecarTarget` (in-process or authenticated HTTP v0.3 sidecar with `traceparent`), keep broker SDKs under `[project.optional-dependencies] connectors`, and add `src/driftbridge/benchmark/historian_harness.py` using `rdflib` for Brick `.ttl` graphs.

**Tech Stack:** Python 3.12, `asyncua`, `paho-mqtt`, `aiokafka`, `httpx`, `rdflib`, `typer`, `eclipse-mosquitto`, `redpanda`, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-26-driftbridge-v0.4-industrial-connectors-design.md`

## Global Constraints

- Base `pip install driftbridge` stays lightweight; `asyncua`, `paho-mqtt`, `aiokafka` live in `.[connectors]`.
- Quarantined `⊥` signals MUST NEVER write `0.0` to OPC UA target nodes, MUST NEVER set `is_null=false` on MQTT Sparkplug, and MUST NEVER be published to Kafka `output_topic`.
- Apache-2.0 license cleanliness: never commit CC-BY-NC datasets.
- All offline `pytest` suites pass without external brokers running.

## Review Focus

1. **OPC UA `⊥` write safety**: quarantined step writes `StatusCodes.BadDataUnavailable` without overwriting the numeric consumer register with `0.0`.
2. **Sparkplug B alias resolution**: numeric-alias `DDATA` payloads resolve metric names & units from cached `DBIRTH`/`NBIRTH` certificates without losing unit tags.
3. **Kafka Quarantine DLQ isolation**: quarantined messages publish ONLY to `quarantine_topic`, never `output_topic`, and preserve W3C `traceparent` headers.
4. **EDC v3 auth & error hygiene**: EDR auth codes (`authCode`) are never leaked in repr/logs/errors; failed negotiations fail closed.
5. **Brick `.ttl` QUDT unit mapping & CSV safety**: unknown QUDT units or non-finite CSV values degrade cleanly without crashing the historian harness.

---

### Task 1: Packaging (`.[connectors]`), Connector Base (`SidecarTarget`), & OPC UA Connector
- **Files:** Modify `pyproject.toml`, create `src/driftbridge/connectors/__init__.py`, `src/driftbridge/connectors/base.py`, `src/driftbridge/connectors/opcua.py`, `tests/integration/test_opcua_connector.py`.
- [ ] Add `connectors` extra to `pyproject.toml` and install `.[connectors,dev]`.
- [ ] Write failing live embedded `asyncua.Server` test (`tests/integration/test_opcua_connector.py`), verify RED.
- [ ] Implement `base.py` (`SidecarTarget`, `InProcessSidecarTarget`, `HttpSidecarTarget`, `ConnectorOutcome`) and `opcua.py` (`OpcUaConnector`, `OpcUaNodeBinding`, `map_opcua_eu_to_ucum`, `EmbeddedOpcUaPlantServer`).
- [ ] Verify GREEN + `ruff`, commit.

### Task 2: MQTT / Sparkplug B & Apache Kafka Quarantine-DLQ Connectors
- **Files:** Create `src/driftbridge/connectors/mqtt_sparkplug.py`, `src/driftbridge/connectors/kafka.py`, `tests/unit/test_mqtt_sparkplug.py`, `tests/unit/test_kafka_connector.py`.
- [ ] Write failing unit tests for Sparkplug B birth-alias codec, `⊥` quality payload, Kafka DLQ isolation, and `traceparent` header preservation, verify RED.
- [ ] Implement `mqtt_sparkplug.py` (`SparkplugBirthCache`, `SparkplugBridgeProcessor`, `MqttSparkplugConnector`) and `kafka.py` (`KafkaStreamProcessor`, `AsyncKafkaDriftBridge`).
- [ ] Verify GREEN + `ruff`, commit.

### Task 3: Catena-X EDC v3 Dataspace Connector
- **Files:** Create `src/driftbridge/connectors/catenax_edc.py`, `tests/integration/test_catenax_edc_connector.py`.
- [ ] Write failing E2E test against an in-process FastAPI EDC v3 Control+Data Plane server (`Catalog -> Negotiation -> EDR -> SAMM v2->v3 drift -> ⊥ -> A2A promote`), verify RED.
- [ ] Implement `CatenaXEdcConnector`, `EndpointDataReference`, and `EdcAssetBinding` in `catenax_edc.py`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 4: Brick Ontology & Plant-Historian / BATS Benchmark Harness + CLI (`connect` & `bench historian`)
- **Files:** Create `src/driftbridge/benchmark/historian_harness.py`, modify `src/driftbridge/cli.py`, `src/driftbridge/connectors/__init__.py`, create `tests/unit/test_brick_historian_harness.py`.
- [ ] Write failing tests for Brick `.ttl` RDF graph parsing, auto-discovered reference pairs, local CSV replay + synthetic Brick fallback, and `driftbridge bench historian` CLI, verify RED.
- [ ] Implement `historian_harness.py` and add `driftbridge connect {opcua,mqtt,kafka,edc}` + `driftbridge bench historian` CLI subcommands.
- [ ] Verify GREEN + `ruff`, commit.

### Task 5: Live Broker Docker Compose Overlay (`Mosquitto` + `Redpanda`) & Live E2E Verification
- **Files:** Create `docker/docker-compose.connectors.yml`, `docker/mosquitto.conf`, `docker/smoke_connectors.py`.
- [ ] Boot real `eclipse-mosquitto` + `redpanda` containers via `docker compose -f docker/docker-compose.connectors.yml up -d`.
- [ ] Run `docker/smoke_connectors.py` verifying REAL live MQTT Sparkplug B + REAL live Kafka Quarantine-DLQ + REAL live embedded OPC UA end-to-end against DriftBridge, then tear down cleanly (`down -v`).
- [ ] Commit overlay & smoke script.

### Task 6: Final Audit, Bump `0.4.0`, Update `README.md`, & Open PR #4
- **Files:** Modify `pyproject.toml`, `src/driftbridge/__init__.py`, `README.md`.
- [ ] Audit full diff (`219e311..HEAD`), fix any issues via TDD, bump `0.4.0`, update `README.md`.
- [ ] Run fresh `ruff check src tests docker`, full `pytest -v`, `driftbridge bench historian`, and live `smoke_connectors.py`.
- [ ] Push `feat/driftbridge-v0.4-industrial-connectors` and open PR #4 with `.url.json` bookmark.
