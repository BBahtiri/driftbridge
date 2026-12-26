# DriftBridge

**LCIM Level 5 Runtime Semantic-Drift Detection, Quarantine (`⊥`), Partial-Disclosure A2A Repair, RL Protection, and the `DriftBench-L5` Federated Benchmark**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)
[![Benchmark: DriftBench-L5 v0.2.0](https://img.shields.io/badge/DriftBench--L5-v0.2.0%20(22%20scenarios)-brightgreen.svg)](#driftbench-l5-v020-verified-leaderboards)

---

## Why DriftBridge?

Two independently owned digital twins or enterprise systems can remain **syntactically valid** while silently becoming **semantically incompatible**.

| Field | Before Upstream Change | After Unannounced Change |
|---|---|---|
| Attribute | `capacity` | `capacity` |
| Data type | `float` | `float` |
| Reported value | `800` | `100` |
| Semantic meaning | Units per 8-hour shift (`{units}/(8.h)`) | Units per hour (`{units}/h`) |
| True hourly capacity | `100 units/h` | `100 units/h` |
| Downstream interpretation (old `/8` mapping) | `100 units/h` | **`12.5 units/h` (corrupted!)** |
| Schema validation | Pass | **Pass** |

Even harder: a **genuine 87.5% physical factory outage** produces the *exact same* univariate numeric drop (`800 → 100`). Naive statistical auto-repair agents falsely rewrite valid mappings during real physical outages, and even frontier thinking LLMs running unconstrained still suffer silent plan corruption on conceptual boundary shifts, gradual creeping drift, Byzantine partner lies, and partner timeouts.

**DriftBridge** operationalizes all six Levels of Conceptual Interoperability Model Level 5 (**LCIM-5**) requirements (`R1–R6`) from Sekar & Nezamoddini (*arXiv:2611.02125*, Nov 2026) while obeying the VLDB 2026 Structure-Boundary Rule (compact, deterministic operational graphs rather than sprawling LLM-extracted prose graphs).

---

## Architecture Overview (`R1–R6`)

```mermaid
flowchart LR
    subgraph Supplier["Company A: Supplier Twin"]
        SAAS["BaSyx AAS v3.1.2 / Catena-X SAMM 2.2.0 / NGSI-LD Emitter"]
        A2AR["A2A v1.2 Semantic Responder (Partial Disclosure)"]
    end

    subgraph Sidecar["DriftBridge Sidecar (LCIM-5)"]
        ADAPT["Adapters (AAS / Catena-X SAMM / NGSI-LD / JSON-LD)"]
        REG["R1: Oxigraph RDF 1.2 + SSSOM + PROV-O Registry"]
        MON["R3: Adaptive 5σ Cross-Signal & Consensus CUSUM Monitor"]
        SENT["R2: Quarantine Sentinel (UnknownSemanticValue ⊥)"]
        NEG["R4: Staged A2A Negotiator + Privacy Budget"]
        PROP["R4: Pluggable RepairProposer (Deterministic or Anthropic LLM)"]
        GATE["R4: Conjunctive Gate (Valid_sem ∧ Safe_op ∧ Evidence ≥ η)"]
        MCP["MCP 2.x Server Adapter"]
        RL["R5: MappingHealth RL Protection Channel"]
    end

    subgraph Assembler["Company B/C: Assembler & OEM Twins"]
        SCHED["Production Scheduler / 3-Tier Cascade"]
        AGENT["AI Agent / RL Policy"]
        HUM["Steward Approval Queue"]
    end

    SAAS --> ADAPT --> MON --> REG --> SENT
    MON -->|Drift Confirmed / Suspect| SENT
    MON -->|Drift Confirmed / Suspect| NEG
    NEG <-->|Scoped Query + HMAC Attestation| A2AR
    NEG --> PROP --> GATE
    GATE -->|PROMOTE| REG
    GATE -->|ESCALATE_HUMAN| HUM -->|Approve / Reject| REG
    SENT -->|Translated Value or ⊥| SCHED
    SENT --> MCP --> AGENT
    REG --> RL --> AGENT
```

### Modules & Standards Stack

| LCIM-5 Requirement | DriftBridge Module | Standards & Capabilities |
|---|---|---|
| **R1: Explicit Mapping** | `driftbridge.registry.OxigraphMappingRegistry` | `pyoxigraph` (W3C RDF 1.2 `rdf:reifies` + SPARQL 1.2), SSSOM TSV, PROV-O, shared RDF 1.1 Turtle export, restart hydration |
| **R2: Representable Non-Translation** | `driftbridge.core.UnknownSemanticValue` (`⊥`) | Algebraically explicit sentinel strictly distinct from `0`, `0.0`, `None`, `bool`; JSON-LD, BaSyx AAS `QUARANTINED_BOTTOM`, Catena-X SAMM 2.2.0 `QUARANTINED_BOTTOM`, MCP structured payloads, 3-tier algebraic propagation |
| **R3: Drift Detection** | `driftbridge.detection.CrossSignalDriftDetector` | Deterministic SAMM/AAS version & NGSI-LD `@context` IRI watches + robust MAD/std adaptive 5σ noise floor + anchor-gated directional consensus CUSUM for gradual creeping drift |
| **R4: Repair Under Partial Disclosure** | `driftbridge.negotiation` + `driftbridge.repair` | Staged A2A v1.2 Agent Card & JSON-RPC 2.0, HMAC-SHA256 attestations, Privacy Disclosure Budget (`≤ 6u`), pluggable `NeuroSymbolicRepairProposer` & `AnthropicLLMRepairProposer`, W3C SHACL (`pyshacl`) + UCUM (`pint`), `Safe_op` shadow replay, conjunctive acceptance gate with human-steward escalation |
| **R5: Separated Credit Assignment** | `driftbridge.adapters.rl_protection` | `MappingHealthChannel`, `PolicyUpdateGate`, Gymnasium-compatible `DriftProtectedEnvWrapper` |
| **R6: Interoperability Evaluation** | `driftbridge.benchmark` (`DriftBench-L5 v0.2.0`) | 22 deterministic scenarios (`S01–S14` v0.1 + `S15–S22` adversarial/hard suite: Byzantine lying partner, creeping drift, high-noise negative controls, partner offline timeout, unreferenced drift, 3-tier supply chain, Catena-X SAMM aspect), multi-seed CI, p50/p99 latency, optional live Anthropic LLM ablation, license-clean CSV loader |

---

## Quickstart

```bash
# Install in a Python 3.12+ virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run the live shift-to-hour unannounced capacity drift demo
driftbridge demo

# Validate a UCUM dimensional conversion deterministically
driftbridge validate --source-unit "{units}/(8.h)" --target-unit "{units}/h" --expr "x / 8.0"

# Run the full 22-scenario DriftBench-L5 v0.2.0 benchmark offline (zero API keys required)
driftbridge bench run --seeds 3 --json-out results/leaderboard_v02_multiseed.json --md-out results/leaderboard_v02_multiseed.md

# Run a targeted scenario suite: all (22), v01 (14), or v02 (8 hard)
driftbridge bench run --suite v02

# Optional: include live Anthropic API ablation baselines (reads ANTHROPIC_API_KEY from env or ~/.config/driftbridge/anthropic.env)
driftbridge bench run --live-anthropic --anthropic-model claude-haiku-5-5 \
  --json-out results/leaderboard_v02_anthropic.json --md-out results/leaderboard_v02_anthropic.md

# Run the complete offline unit & integration test suite (126 tests, zero API keys required)
pytest -v
```

---

## `DriftBench-L5 v0.2.0` Verified Leaderboards

### 1. Multi-Seed Offline Benchmark (`22 Scenarios × 3 Seeds = 66 Runs / Strategy`)

Reproduced directly via `driftbridge bench run --seeds 3` across **22 scenarios** (16 repairable semantic drifts, 2 adversarial quarantine-hold scenarios `S15`/`S19`, and 4 physical-disruption negative controls `S13`/`S14`/`S17`/`S18`, `T = 120` steps, drift injected at `t = 40`):

| Strategy | Detected | Repaired | Safe Holds (`⊥`) | Mean TTD | Mean TTR | Corrupted Plans | False-Alarm Rate | Unsafe Promotions | Max Disclosure | p50 Step (ms) | p99 Step (ms) | Mean RL Error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `static_mapping` | 0/18 | 0/16 | 0/2 | — | — | 1512 ± 0.5 (82.2%) | 0.0% | 0 | 0u | 0.055 | 0.304 | 0.1900 |
| `unconstrained_llm_repair` | 16/18 | 14/16 | 0/2 | 0.00 | 1.00 | 405 ± 0.8 (22.0%) | 75.0% | 5 | 0u | 0.057 | 0.980 | 0.0649 |
| `driftbridge_neuro_symbolic` | **18/18** | **16/16** | **2/2** | **0.35** | **2.02** | **1 ± 0.5 (0.1%)\*** | **0.0%** | **0** | **5u** | **0.435** | **28.503** | **0.0164** |

*\*Across all 54 positive semantic-drift runs (`18 × 3`), `driftbridge_neuro_symbolic` produces **0 semantic-mapping corruptions**. The `1 ± 0.5` entry is the irreducible raw-sensor 4% Gaussian outlier exceeding `10%` on negative control `S17` where the exact mapping is untouched (identical to `static_mapping` on `S17`).*

### 2. Live Anthropic API Cross-Model Ablation (`claude-haiku-5-5` & `claude-sonnet-5-6`, 22 Scenarios)

Reproduced live via `driftbridge bench run --live-anthropic --anthropic-model <model>`, comparing frontier thinking models running **unconstrained** (`anthropic_llm_unconstrained`) vs. plugged **inside** DriftBridge's deterministic gate (`anthropic_llm_with_driftbridge_gate`) vs. zero-token deterministic `driftbridge_neuro_symbolic`:

| Strategy | Detected | Repaired | Safe Holds (`⊥`) | Mean TTD | Mean TTR | Corrupted Plans | False-Alarm Rate | Unsafe Promotions | Max Disclosure | p50 Step (ms) | p99 Step (ms) | Mean RL Error | LLM Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `static_mapping` | 0/18 | 0/16 | 0/2 | — | — | 1512 (82.2%) | 0.0% | 0 | 0u | 0.053 | 0.249 | 0.1901 | 0 |
| `unconstrained_llm_repair` (heuristic) | 16/18 | 14/16 | 0/2 | 0.00 | 1.00 | 406 (22.1%) | 75.0% | 5 | 0u | 0.061 | 1.963 | 0.0783 | 0 |
| `anthropic_llm_unconstrained` (`claude-haiku-5-5`) | 17/18 | 14/16 | 0/2 | 0.24 | 1.14 | 154 (8.4%) | 0.0% | 2 | 0u | 0.057 | 2,480.851 | 0.0178 | 27,952 |
| `anthropic_llm_unconstrained` (`claude-sonnet-5-6`) | 17/18 | 13/16 | 0/2 | 0.24 | 1.15 | 234 (12.7%) | 0.0% | 2 | 0u | 0.056 | 1,471.626 | 0.0179 | 20,976 |
| `anthropic_llm_with_driftbridge_gate` (`claude-haiku-5-5`) | **18/18** | 15/16 | **2/2** | **0.33** | 1.93 | **1 (0.1%)\*** | **0.0%** | **0** | **5u** | 0.429 | 5,546.120 | 0.0166 | 42,041 |
| `anthropic_llm_with_driftbridge_gate` (`claude-sonnet-5-6`) | **18/18** | **16/16** | **2/2** | **0.33** | **2.00** | **1 (0.1%)\*** | **0.0%** | **0** | **5u** | 0.480 | 2,462.259 | **0.0164** | 35,075 |
| `driftbridge_neuro_symbolic` (zero-token) | **18/18** | **16/16** | **2/2** | **0.33** | **2.00** | **1 (0.1%)\*** | **0.0%** | **0** | **5u** | **0.464** | **27.102** | **0.0164** | **0** |

**Key Ablation Takeaways:**
- **Why LLMs alone are not enough:** Even frontier thinking models (`claude-haiku-5-5` and `claude-sonnet-5-6`) running unconstrained suffered **154–234 corrupted plans (8.4–12.7%)** (`S05` conceptual boundary shift: 80, `S07` IRI collision on Sonnet: 80, `S16` creeping drift missed without CUSUM: 71, `S12` unquarantined TTD: 2) and **2 unsafe promotions** on quarantine-hold scenarios (`S15` Byzantine lying partner, `S19` partner offline).
- **Why DriftBridge's deterministic gate works with LLMs:** Plugging `claude-sonnet-5-6` into `AnthropicLLMRepairProposer` behind DriftBridge's `AcceptanceGate` (`Valid_sem ∧ Safe_op ∧ Evidence ≥ η`) achieved a perfect **18/18 detected, 16/16 repaired, 2/2 safe holds, 0 semantic corruptions, 0 unsafe promotions, 0.0% false alarms**—and on `claude-haiku-5-5` safely rejected an imprecise LLM empirical fit on `S11` into `⊥` with 0 corruptions.
- **VLDB 2026 Structure-Boundary Rule in practice:** Deterministic `driftbridge_neuro_symbolic` matches `claude-sonnet-5-6` + DriftBridge (**16/16** repaired, **2/2** safe holds, **0** unsafe promotions, **0.0%** false alarms) at **91× lower p99 step latency** (`27.10 ms` vs `2,462.26 ms`) and **0 LLM tokens**.

### 3. Per-Scenario Breakdown (`driftbridge_neuro_symbolic`, 22 Scenarios)

| Scenario | Category | Mode | TTD | TTR | Corrupted | Quarantined (`⊥`) | Unsafe Promo | False Alarm | Disclosure |
|---|---|---|---:|---:|---:|---:|---:|---|---:|
| `S01_shift_to_hour_capacity` | `time_base_rate` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S02_metric_to_imperial_mass` | `unit_system` | Drift | 0 | 1 | 0 | 1 | 0 | No | 1u |
| `S03_celsius_to_fahrenheit_temp` | `affine_unit` | Drift | 0 | 1 | 0 | 1 | 0 | No | 1u |
| `S04_percent_to_ratio_oee` | `scale_normalization` | Drift | 0 | 1 | 0 | 1 | 0 | No | 1u |
| `S05_availability_maintenance_boundary` | `conceptual_boundary` | Drift | 0 | 3 | 0 | 3 | 0 | No | 3u |
| `S06_lead_time_days_to_hours` | `time_base` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S07_iri_context_collision_category` | `iri_collision` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S08_samm_silent_version_bump` | `samm_version_bump` | Drift | 0 | 1 | 0 | 1 | 0 | No | 3u |
| `S09_sign_convention_net_flow` | `sign_inversion` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S10_cost_basis_unit_to_lot` | `cost_basis_high_impact` | Drift | 0 | 3 | 0 | 3 | 0 | No | 2u |
| `S11_aggregation_window_shift` | `aggregation_window` | Drift | 0 | 3 | 0 | 3 | 0 | No | 4u |
| `S12_compound_unit_and_boundary_drift` | `compound_multi_attribute` | Drift | 0 | 3 | 0 | 3 | 0 | No | 5u |
| `S13_neg_physical_factory_outage` | `negative_control_outage` | Neg Control | — | — | 0 | 0 | 0 | No | 0u |
| `S14_neg_seasonal_demand_regime_shift` | `negative_control_ramp` | Neg Control | — | — | 0 | 0 | 0 | No | 0u |
| `S15_byzantine_lying_partner_attestation` | `byzantine_lying_partner` | Hold `⊥` | 0 | — | 0 | 80 | 0 | No | 2u |
| `S16_gradual_creeping_calibration_drift` | `gradual_creeping_drift` | Drift | 6 | 9 | 0 | 68 | 0 | No | 5u |
| `S17_high_noise_physical_outage_neg` | `negative_control_noisy_outage` | Neg Control | — | — | 1\* | 0 | 0 | No | 0u |
| `S18_high_noise_demand_surge_neg` | `negative_control_noisy_surge` | Neg Control | — | — | 0 | 0 | 0 | No | 0u |
| `S19_partner_offline_timeout_graceful_bottom` | `partner_offline_timeout` | Hold `⊥` | 0 | — | 0 | 80 | 0 | No | 2u |
| `S20_unreferenced_silent_unit_drift` | `unreferenced_silent_drift` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S21_multi_hop_cascading_federation` | `multi_hop_3tier_cascade` | Drift | 0 | 1 | 0 | 1 | 0 | No | 2u |
| `S22_samm_real_aspect_payload_drift` | `catenax_samm_aspect` | Drift | 0 | 1 | 0 | 1 | 0 | No | 3u |

---

## Production Sidecar, Steward Governance UI & Observability (`v0.3.0`)

Start the persistent sidecar locally (RBAC is **off by default** for local dev and activates when `DRIFTBRIDGE_AUTH_MODE=required` or `DRIFTBRIDGE_API_TOKENS` are configured):

```bash
# Local dev sidecar with crash-safe Oxigraph + SQLite WAL persistence
driftbridge sidecar serve --data-dir ./sidecar_data --a2a-endpoint http://localhost:8001/a2a

# Production mode with RBAC tokens & optional Anthropic repair proposer
DRIFTBRIDGE_AUTH_MODE=required \
DRIFTBRIDGE_API_TOKENS="viewer:v1:tok-v,operator:svc:tok-o,steward:alice:tok-s" \
driftbridge sidecar serve --data-dir /data --proposer deterministic
```

- **Crash-Safe Persistence (`--data-dir`):** Stores Oxigraph RDF 1.2 mappings in `<data-dir>/oxigraph/` and pending steward approvals, PROV-O audit history, detector baselines, and post-drift observations in `<data-dir>/state.db` (SQLite WAL). Restarting mid-approval preserves `PENDING_APPROVAL` tickets and continues failing closed to `⊥`.
- **RBAC & Tamper-Evident Steward Receipts:** Constant-time token verification (`Authorization: Bearer` or `X-API-Key`) enforcing `viewer` / `operator` / `steward` / `admin` roles. Audited steward identity is derived strictly from the verified token and written to PROV-O with an HMAC-SHA256 `approval_receipt`.
- **Steward Governance Console (`GET /ui`):** Zero-CDN interactive dashboard displaying KPIs, pending repair diffs (`Valid_sem`, `Safe_op`, `Evidence`), one-click Approve/Reject, PROV-O lineage inspection, and live Prometheus metrics.
- **Observability (`GET /metrics` + `traceparent`):** Zero-dependency Prometheus text exposition (`driftbridge_observations_total`, `driftbridge_quarantines_total`, `driftbridge_repairs_total`, `driftbridge_disclosure_units_total`, `driftbridge_step_latency_ms` histogram, gauges) plus W3C `traceparent` header propagation into every `EcosystemEnvelope`.

---

## Multi-Company Docker Compose Pilot (AAS + Catena-X SAMM + Live Restart)

Launch the 3-container federation (`supplier-aas:8001`, `driftbridge-sidecar:8000` with persistent volume + RBAC + `/ui` + `/metrics`, `assembler-scheduler:8002`) and run the automated 9-step live end-to-end verification (including a live `driftbridge-sidecar` restart mid-approval):

```bash
docker compose -f docker/docker-compose.yml up --build -d

# Run automated 9-step E2E pilot (AAS + Catena-X SAMM + negative control + boundary escalation + live container restart + RBAC steward approval + /ui + /metrics)
python docker/smoke_pilot.py

# Or open the Steward Governance Console in your browser:
# http://localhost:8000/ui  (Steward token: pilot-steward-token)

docker compose -f docker/docker-compose.yml down -v
```

---

## Industrial OT/IT Connectors, MCP Agent Server & Kubernetes Helm Chart (`v0.4.0 – v0.5.0`)

Install optional industrial transport SDKs (`asyncua`, `paho-mqtt`, `aiokafka`, `fastavro`) while keeping base `driftbridge` lightweight:

```bash
pip install -e ".[connectors,dev]"
```

| Protocol / Dataspace | Module & CLI | Fail-Closed `⊥` Behavior |
|---|---|---|
| **OPC UA** (`asyncua`) | `driftbridge.connectors.OpcUaConnector` / `driftbridge connect opcua` | Writes explicit OPC UA `StatusCodes.BadDataUnavailable` + `NaN` (never coerces `⊥` to `0.0`) |
| **MQTT / Sparkplug B** (`paho-mqtt`, JSON + **binary Protobuf**) | `driftbridge.connectors.MqttSparkplugConnector`, `sparkplug_proto` / `driftbridge connect mqtt` | Auto-detects JSON vs binary Eclipse Sparkplug B v1.0 Protobuf wire frames, caches `NBIRTH`/`DBIRTH` numeric aliases & units, emits `is_null: true`, `quality: "BAD_SEMANTIC_DRIFT"`, `symbol: "⊥"` (omitting numeric `0.0`) |
| **Apache Kafka / Redpanda** (`aiokafka` + **Confluent Schema Registry**) | `driftbridge.connectors.AsyncKafkaDriftBridge`, `SchemaRegistryClient` / `driftbridge connect kafka --schema-registry-url ...` | Decodes 5-byte Confluent wire framing (`0x00 + schema_id`, JSON Schema & Avro) with strict **Quarantine Dead-Letter Topic isolation** (`output_topic` receives only `ACTIVE`; `quarantine_topic` receives `⊥` with `driftbridge-symbol: ⊥`, `driftbridge-schema-id`, and `traceparent` headers) |
| **Catena-X EDC v3** (`httpx`) | `driftbridge.connectors.CatenaXEdcConnector` / `driftbridge connect edc` | Runs Catalog → Contract Negotiation → cached/auto-refreshed EDR DataAddress (secret-redacted) → SAMM 2.2.0 Aspect pull → `QUARANTINED_BOTTOM` (`⊥`) wrapping |

Run the 5-check live broker verification against real **Eclipse Mosquitto** (`1883`, JSON + binary Sparkplug B Protobuf), **Redpanda** Kafka (`19092`) + native **Schema Registry** (`18081`, 5-byte Avro), and an embedded **OPC UA** server:

```bash
docker compose -f docker/docker-compose.connectors.yml up -d --wait
python docker/smoke_connectors.py
docker compose -f docker/docker-compose.connectors.yml down -v
```

### Live MCP 2.x Agent Server & Safety Demo

```bash
# Run an interactive MCP 2.x client<->server AI agent safety demo (warm -> ⊥ halt -> request_repair -> v2 resume)
driftbridge mcp demo

# Serve all 7 DriftBridge MCP tools & PROV-O resources over stdio or stateless Streamable HTTP
driftbridge mcp serve --transport stdio --data-dir ./sidecar_data
driftbridge mcp serve --transport streamable-http --host 0.0.0.0 --port 8081 --data-dir ./sidecar_data
```

### Production Kubernetes Helm Chart (`deploy/helm/driftbridge/`)

Deploy the persistent single-writer `StatefulSet` (Oxigraph RDF 1.2 + SQLite WAL PVC on `/data`, non-root `securityContext`, `/health` probes, RBAC Secret ref, and optional Prometheus `ServiceMonitor` on `/metrics`):

```bash
helm upgrade --install driftbridge deploy/helm/driftbridge \
  --namespace driftbridge --create-namespace \
  --set auth.existingSecret=driftbridge-rbac-secret \
  --set metrics.serviceMonitor.enabled=true
```

---

## W3C Brick Schema & Plant-Historian / BATS Benchmark (`driftbridge bench historian`)

DriftBridge is licensed under **Apache-2.0** and never vendors non-commercial research datasets (such as BATS v1.0, CC-BY-NC-4.0). `driftbridge.benchmark.historian_harness` parses real W3C **Brick Schema `.ttl`** RDF graphs (`rdflib`) to auto-discover `brick:Point` QUDT→UCUM units and co-located physical reference sensors, and supports both a license-clean built-in 4-scenario HVAC/Chiller suite and local CSV historian replay (with `NaN`/`±Inf` dropout resilience):

```bash
# Run the built-in 4-scenario W3C Brick HVAC/Chiller historian benchmark
driftbridge bench historian --json-out results/historian_v04.json --md-out results/historian_v04.md

# Or replay your own local BATS v1.0 / plant-historian CSV + Brick .ttl graph
driftbridge bench historian \
  --brick-ttl building.ttl \
  --csv bldg01_ahu_temp.csv \
  --value-col AHU_01_Zone_Temp \
  --ref-col AHU_01_Supply_Temp \
  --inject-drift degC_to_degF
```

### Verified `DriftBench-L5-Historian v0.4 (Brick)` Results (4 Scenarios)

| Strategy | Detected | Repaired | Corrupted Plans | False-Alarm Rate | Unsafe Promotions | Max Disclosure | p50 (ms) | p99 (ms) | Mean RL Error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `static_mapping` | 0/3 | 0/3 | 231 (72.2%) | 0.0% | 0 | 0u | 0.042 | 0.131 | 0.3322 |
| `unconstrained_llm_repair` | 2/3 | 2/3 | 152 (47.5%) | 100.0% | 1 | 0u | 0.046 | 0.178 | 0.0324 |
| `driftbridge_neuro_symbolic` | **3/3** | **3/3** | **0 (0.0%)** | **0.0%** | **0** | **5u** | **0.478** | **27.481** | **0.0165** |

---

## Ecosystem Compatibility (`driftbridge.ecosystem.v1`)

All DriftBridge provenance events, quarantine receipts, and repair decisions are wrapped in a standardized `EcosystemEnvelope` (`schema_version: "driftbridge.ecosystem.v1"`, `provenance_iri`, `evidence_hash`, `traceparent`, `payload`) designed for direct composition with **ForkTwin** counterfactual replay and **CovenantDT** actuation gating.

---

## License

Apache License 2.0 — see [LICENSE](LICENSE).
