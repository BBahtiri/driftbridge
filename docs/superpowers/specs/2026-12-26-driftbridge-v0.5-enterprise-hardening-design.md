# DriftBridge v0.5 — Enterprise Hardening (Binary Sparkplug B, Kafka Schema Registry, Live MCP Agent Demo, Helm Chart)

**Date:** 2026-12-26  
**Branch:** `feat/driftbridge-v0.5-enterprise-hardening`  
**Status:** Approved by user

## 1. Intent & Why

Close the final enterprise adoption gaps on top of DriftBridge v0.4:
1. Real industrial PLCs and Ignition/Eclipse Tahu brokers emit **binary Sparkplug B Protobuf** wire frames, not only JSON.
2. Production Kafka estates wrap payloads in **Confluent Schema Registry 5-byte wire framing** (`0x00` magic + 4-byte schema ID, JSON Schema or Avro).
3. AI agent teams need a turnkey **`driftbridge mcp serve`** CLI and runnable live **MCP 2.x agent demo** proving an agent halts actuation on `⊥` (`is_quarantined: true`), triggers `request_repair`, and safely resumes on v2.
4. Platform teams deploying the v0.3 persistent sidecar need a **production Kubernetes Helm chart** (`StatefulSet` + PVC for Oxigraph & SQLite WAL, RBAC Secret wiring, `/health` probes, Prometheus `ServiceMonitor`).

Separately, generate a **private LinkedIn showcase pack** (1 high-resolution image + ready-to-post copy + interactive standalone HTML demo) exclusively in the local conversation artifact directory — **never committed to GitHub**.

## 2. Goals, Non-Goals & Anti-Goals

- **Goals:**
  1. Pure-Python binary Eclipse Sparkplug B v1.0 Protobuf wire codec (`sparkplug_proto.py`) with zero `protoc`/C build friction, auto-detected in `SparkplugBridgeProcessor` alongside JSON, preserving `is_null=True`, `quality="BAD_SEMANTIC_DRIFT"`, `symbol="⊥"` on quarantine.
  2. Confluent Schema Registry v1 HTTP client (`schema_registry.py`) with schema ID caching, Basic Auth secret redaction, and 5-byte wire-frame decoding (`0x00` + 4-byte big-endian `schema_id`) for both JSON Schema (pure Python) and Avro (optional `fastavro` extra in `.[connectors]`), integrated into `KafkaStreamProcessor` with strict Quarantine DLQ isolation.
  3. CLI `driftbridge mcp serve` (`stdio` / `streamable-http`) + live end-to-end MCP 2.x client↔server agent demo (`driftbridge demo mcp` / `mcp_demo.py`).
  4. Production Kubernetes Helm v3 chart (`deploy/helm/driftbridge/`) with `StatefulSet` + PVC, RBAC Secret, non-root `securityContext`, `/health` probes, optional `ServiceMonitor`, and automated pytest validation.
  5. Extended live broker verification (`docker/smoke_connectors.py`) proving binary Sparkplug B Protobuf on live Eclipse Mosquitto and 5-byte Schema Registry wire frames on live Redpanda.
- **Non-Goals:** Vendoring LinkedIn showcase materials in git, compiling `.proto` files via system `protoc`, or deploying a real Kubernetes cluster in CI.
- **Anti-Goals:** Coercing `⊥` to `0.0`/`""` in binary Protobuf or Kafka outputs, leaking Schema Registry Basic Auth credentials in `repr`/errors, or breaking base `pip install -e ".[dev]"` offline tests.

## 3. Approaches Considered

- **Binary Sparkplug B:** Pure-Python Protobuf wire encoder/decoder following official Eclipse Sparkplug B v1.0 field numbers (**Chosen** — zero `protoc` dependency, 100% pure Python, zero extra install burden for base package) vs `protobuf` generated stubs (requires `protoc` toolchain and runtime version coupling).
- **Schema Registry Avro:** Pure-Python 5-byte framing + JSON Schema in base, optional `fastavro>=1.9.0` in `.[connectors]` (**Chosen** — keeps base install lightweight while supporting real binary Avro payloads cleanly).
- **MCP Agent Demo:** Real MCP 2.x client↔server session (`mcp.shared.memory.create_connected_server_and_client_session`) executing real MCP JSON-RPC tool calls (**Chosen** — proves real protocol wire safety without needing external LLM keys).
