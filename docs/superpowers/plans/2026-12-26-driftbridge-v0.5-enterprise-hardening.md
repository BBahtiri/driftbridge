# DriftBridge v0.5 Enterprise Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver binary Sparkplug B Protobuf wire framing, Confluent Kafka Schema Registry 5-byte wire decoding (JSON Schema + optional Avro), `driftbridge mcp serve` + live MCP 2.x agent demo, and a validated Kubernetes Helm chart for DriftBridge v0.5.0.

**Architecture:** Extend `src/driftbridge/connectors/` with focused pure-Python wire codecs (`sparkplug_proto.py`, `schema_registry.py`) plugged into existing `SparkplugBridgeProcessor` and `KafkaStreamProcessor`; add `src/driftbridge/adapters/mcp_demo.py` and `driftbridge mcp serve` / `driftbridge demo mcp` in `cli.py`; place Kubernetes manifests under `deploy/helm/driftbridge/`.

**Tech Stack:** Python 3.12, pure-Python Protobuf wire encoding, `httpx`, optional `fastavro>=1.9.0` (in `.[connectors]`), `mcp>=2.0.0`, `typer`, Helm v3 templates, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-26-driftbridge-v0.5-enterprise-hardening-design.md`

## Global Constraints

- Base `pip install driftbridge` stays lightweight; `fastavro>=1.9.0` lives in `[project.optional-dependencies] connectors`.
- Quarantined `⊥` signals MUST emit `is_null=True` + `BAD_SEMANTIC_DRIFT` in both JSON and binary Sparkplug B Protobuf, and MUST route ONLY to `quarantine_topic` in Kafka even with Schema Registry wire framing.
- Credentials (`SchemaRegistryClient` Basic Auth password/token, Helm Secret placeholders) MUST NEVER leak in `repr`, `str`, or error messages.
- LinkedIn showcase artifacts stay strictly in the local conversation artifact directory (NEVER committed to git).

## Review Focus

1. **Truncated / malformed binary Sparkplug B Protobuf frames:** Truncated varints or unknown wire types raise clean `SparkplugProtobufError` (never hang or crash the MQTT network thread).
2. **Binary Sparkplug B negative/IEEE-754 doubles & `is_null=True` round-trip:** `double_value` (wire type 1, 8-byte little-endian IEEE-754) and `PropertySet` strings round-trip losslessly; `is_null=True` never encodes `0.0` in the numeric value field.
3. **Kafka Schema Registry unknown magic byte / invalid Avro schema / auth leak:** Non-`0x00` payloads fall back cleanly to JSON; missing/invalid schema IDs fail closed with `SchemaRegistryError` (never leaking Basic Auth credentials); Avro without `fastavro` raises `OptionalDependencyError`.
4. **MCP agent safety on `⊥`:** The live MCP agent demo uses real MCP JSON-RPC `call_tool` calls and strictly refuses actuation whenever `is_quarantined is True`.
5. **Helm chart StatefulSet persistence & RBAC safety:** `StatefulSet` mounts `/data` via `volumeClaimTemplates`, sets non-root `securityContext`, avoids hardcoded default production secrets when `auth.mode=required`, and parses as valid YAML when rendered.

---

### Task 1: Binary Sparkplug B Protobuf Wire Codec & Auto-Detection
- **Files:** Create `src/driftbridge/connectors/sparkplug_proto.py`, modify `src/driftbridge/connectors/mqtt_sparkplug.py`, `src/driftbridge/connectors/__init__.py`, create `tests/unit/test_sparkplug_protobuf.py`.
- [ ] Write failing TDD tests for binary Sparkplug B `Payload`/`Metric`/`PropertySet` encoding/decoding, truncated-frame errors, `is_null=True` quarantine round-trip without `0.0`, and `SparkplugBridgeProcessor` auto-detecting binary `DBIRTH` + alias-only binary `DDATA` -> binary `⊥` output -> binary v2 `GOOD`.
- [ ] Implement `sparkplug_proto.py` (`SparkplugDataType`, `SparkplugProtobufError`, `encode_sparkplug_payload`, `decode_sparkplug_payload`) and integrate auto-detect + `output_format` into `SparkplugBridgeProcessor`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 2: Confluent Kafka Schema Registry Client & 5-Byte Wire-Frame Codec
- **Files:** Modify `pyproject.toml`, create `src/driftbridge/connectors/schema_registry.py`, modify `src/driftbridge/connectors/kafka.py`, `src/driftbridge/connectors/__init__.py`, create `tests/integration/test_kafka_schema_registry.py`.
- [ ] Add `fastavro>=1.9.0` to `[project.optional-dependencies] connectors` in `pyproject.toml` and install via `uv pip install --python .venv/bin/python -q -e ".[connectors,dev]"`.
- [ ] Write failing TDD tests against an in-process FastAPI Confluent Schema Registry v1 server testing 5-byte JSON Schema wire framing, 5-byte Avro binary wire framing, schema ID caching, Basic Auth redaction, fail-closed unknown schema ID, and `KafkaStreamProcessor` routing drifted Schema-Registry records exclusively to `quarantine_topic` with `traceparent` preserved.
- [ ] Implement `schema_registry.py` (`RegisteredSchema`, `SchemaRegistryError`, `SchemaRegistryClient`, `encode_confluent_wire_frame`, `decode_confluent_wire_frame`) and integrate optional `schema_registry` into `KafkaStreamProcessor`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 3: Live MCP 2.x Server CLI (`driftbridge mcp serve`) & Live Agent Demo (`driftbridge demo mcp`)
- **Files:** Create `src/driftbridge/adapters/mcp_demo.py`, modify `src/driftbridge/cli.py`, create `tests/integration/test_mcp_live_demo.py`.
- [ ] Write failing TDD tests exercising a real MCP 2.x client↔server session (`run_mcp_agent_demo`) proving `list_tools`, `translate_signal`, `⊥` actuation halt, `list_quarantined_mappings`, `request_repair`, `inspect_provenance`, and v2 resumption, plus CLI `driftbridge mcp serve --help` and `driftbridge demo-mcp` / `driftbridge mcp demo`.
- [ ] Implement `mcp_demo.py` and add `mcp` CLI subcommand group (`driftbridge mcp serve`, `driftbridge mcp demo`) to `src/driftbridge/cli.py`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 4: Production Kubernetes Helm Chart (`deploy/helm/driftbridge/`)
- **Files:** Create `deploy/helm/driftbridge/{Chart.yaml,values.yaml,.helmignore}`, `deploy/helm/driftbridge/templates/{_helpers.tpl,statefulset.yaml,service.yaml,secret.yaml,servicemonitor.yaml,NOTES.txt}`, create `tests/unit/test_helm_chart.py`.
- [ ] Write failing chart validation tests checking required chart metadata, `StatefulSet` PVC `/data` mount, `/health` probes, non-root `securityContext`, `ServiceMonitor` `/metrics` target, Secret templating, and `helm lint`/`helm template` when available.
- [ ] Create Helm v3 chart files.
- [ ] Verify GREEN + `ruff`, commit.

### Task 5: Live Broker Smoke Extension, Audit, Version Bump `0.5.0`, `README.md`, & PR #5
- **Files:** Modify `docker/smoke_connectors.py`, `pyproject.toml`, `src/driftbridge/__init__.py`, `README.md`.
- [ ] Extend `docker/smoke_connectors.py` to also verify **binary Sparkplug B Protobuf** over live Mosquitto and **5-byte Confluent Schema Registry framing** over live Redpanda.
- [ ] Audit full diff (`245102a..HEAD`), fix any findings via TDD, bump to `0.5.0`, update `README.md`.
- [ ] Run fresh `ruff check src tests docker`, full `pytest -v`, and live `smoke_connectors.py` (with `down -v` cleanup).
- [ ] Push branch and open **PR #5** with `.url.json` bookmark.

### Task 6: Private LinkedIn Showcase Pack (Conversation Artifacts ONLY — Zero Git Touches)
- **Files (Artifact Directory ONLY):**
  - `driftbench_linkedin_hero.png` (via `generate_image`, 16:9 — single crisp high-res visual)
  - `DriftBench_LinkedIn_Showcase.md` (2 ready-to-post LinkedIn drafts + first comment + verified metrics)
  - `DriftBench_LinkedIn_Demo.html` (standalone interactive `generative_ui` DriftBench-L5 explorer & live `800 → 100` shift-vs-outage simulator)
- [ ] Confirm `git status` inside `/home/antigravity/driftbridge` remains completely clean (zero LinkedIn files in repo).
