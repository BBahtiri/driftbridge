# DriftBridge

**LCIM Level 5 Runtime Semantic-Drift Detection, Quarantine (`⊥`), Partial-Disclosure A2A Repair, RL Protection, and the `DriftBench-L5` Federated Benchmark**

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)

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

Even harder: a **genuine 87.5% physical factory outage** produces the *exact same* univariate numeric drop (`800 → 100`). Naive statistical auto-repair agents falsely rewrite valid mappings during real physical outages.

**DriftBridge** operationalizes all six Levels of Conceptual Interoperability Model Level 5 (**LCIM-5**) requirements (`R1–R6`) from Sekar & Nezamoddini (*arXiv:2611.02125*, Nov 2026) while obeying the VLDB 2026 Structure-Boundary Rule (compact, deterministic operational graphs rather than sprawling LLM-extracted prose graphs).

---

## Architecture Overview (`R1–R6`)

```mermaid
flowchart LR
    subgraph Supplier["Company A: Supplier Twin"]
        SAAS["BaSyx AAS v3.1.2 / NGSI-LD Emitter"]
        A2AR["A2A v1.2 Semantic Responder (Partial Disclosure)"]
    end

    subgraph Sidecar["DriftBridge Sidecar (LCIM-5)"]
        ADAPT["Adapters (AAS / NGSI-LD / JSON-LD)"]
        REG["R1: Oxigraph RDF 1.2 + SSSOM + PROV-O Registry"]
        MON["R3: Cross-Signal Monitor & Fault Discriminator"]
        SENT["R2: Quarantine Sentinel (UnknownSemanticValue ⊥)"]
        NEG["R4: Staged A2A Negotiator + Privacy Budget"]
        GATE["R4: Conjunctive Gate (Valid_sem ∧ Safe_op ∧ Evidence ≥ η)"]
        MCP["MCP 2.x Server Adapter"]
        RL["R5: MappingHealth RL Protection Channel"]
    end

    subgraph Assembler["Company B: Assembler Twin & Agents"]
        SCHED["Production Scheduler"]
        AGENT["AI Agent / RL Policy"]
        HUM["Steward Approval Queue"]
    end

    SAAS --> ADAPT --> MON --> REG --> SENT
    MON -->|Drift Confirmed / Suspect| SENT
    MON -->|Drift Confirmed / Suspect| NEG
    NEG <-->|Scoped Query + HMAC Attestation| A2AR
    NEG --> GATE
    GATE -->|PROMOTE| REG
    GATE -->|ESCALATE_HUMAN| HUM -->|Approve / Reject| REG
    SENT -->|Translated Value or ⊥| SCHED
    SENT --> MCP --> AGENT
    REG --> RL --> AGENT
```

### Modules & Standards Stack

| LCIM-5 Requirement | DriftBridge Module | Standards & Libraries |
|---|---|---|
| **R1: Explicit Mapping** | `driftbridge.registry.OxigraphMappingRegistry` | `pyoxigraph` (W3C RDF 1.2 `rdf:reifies` + SPARQL 1.2), SSSOM TSV, PROV-O, shared RDF 1.1 Turtle export |
| **R2: Representable Non-Translation** | `driftbridge.core.UnknownSemanticValue` (`⊥`) | Algebraically explicit sentinel strictly distinct from `0`, `0.0`, `None`, `bool`; JSON-LD, BaSyx AAS `QUARANTINED_BOTTOM` qualifier, MCP structured payloads |
| **R3: Drift Detection** | `driftbridge.detection.CrossSignalDriftDetector` | Deterministic SAMM/AAS version & NGSI-LD `@context` IRI watches + robust MAD change-points + cross-signal physical consistency discrimination |
| **R4: Repair Under Partial Disclosure** | `driftbridge.negotiation` + `driftbridge.repair` | Staged A2A v1.2 Agent Card & JSON-RPC 2.0, HMAC-SHA256 attestations, Privacy Disclosure Budget (`≤ 6u`), W3C SHACL (`pyshacl`) + UCUM (`pint`), `Safe_op` shadow replay, conjunctive acceptance gate with human-steward escalation |
| **R5: Separated Credit Assignment** | `driftbridge.adapters.rl_protection` | `MappingHealthChannel`, `PolicyUpdateGate`, Gymnasium-compatible `DriftProtectedEnvWrapper` |
| **R6: Interoperability Evaluation** | `driftbridge.benchmark` (`DriftBench-L5`) | 14 deterministic scenarios (12 unannounced semantic drifts + 2 physical-disruption negative controls), 3 baselines, CLI + 3-container Docker Compose federation |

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

# Run the full 14-scenario x 3-baseline DriftBench-L5 benchmark
driftbridge bench run --json-out results/leaderboard.json --md-out results/leaderboard.md

# Run the complete unit & integration test suite
pytest -v
```

---

## `DriftBench-L5` v0.1.0 Verified Leaderboard

Reproduced directly via `driftbridge bench run` across **14 deterministic scenarios** (12 semantic drift classes + 2 physical-disruption negative controls, `T = 120` steps, drift injected at `t = 40`):

| Strategy | Detected | Repaired | Mean TTD (steps) | Mean TTR (steps) | Corrupted Plans | False-Alarm Rate | Max Disclosure | Mean RL Policy Error |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `static_mapping` | 0/12 | 0/12 | — | — | 1040 (86.7%) | 0.0% | 0u | 0.2379 |
| `unconstrained_llm_repair` | 11/12 | 11/12 | 0.00 | 1.00 | 171 (14.2%) | 50.0% | 0u | 0.0746 |
| `driftbridge_neuro_symbolic` | **12/12** | **12/12** | **0.00** | **1.67** | **0 (0.0%)** | **0.0%** | **5u** | **0.0160** |

### Per-Scenario Breakdown (`driftbridge_neuro_symbolic`)

| Scenario | Category | Neg Control | TTD | TTR | Corrupted Plans | Quarantined (`⊥`) | False Alarm | Disclosure |
|---|---|---|---:|---:|---:|---:|---|---:|
| `S01_shift_to_hour_capacity` | `time_base_rate` | No | 0 | 1 | 0 | 1 | No | 2u |
| `S02_metric_to_imperial_mass` | `unit_system` | No | 0 | 1 | 0 | 1 | No | 1u |
| `S03_celsius_to_fahrenheit_temp` | `affine_unit` | No | 0 | 1 | 0 | 1 | No | 1u |
| `S04_percent_to_ratio_oee` | `scale_normalization` | No | 0 | 1 | 0 | 1 | No | 1u |
| `S05_availability_maintenance_boundary` | `conceptual_boundary` | No | 0 | 3 | 0 | 3 | No | 3u |
| `S06_lead_time_days_to_hours` | `time_base` | No | 0 | 1 | 0 | 1 | No | 2u |
| `S07_iri_context_collision_category` | `iri_collision` | No | 0 | 1 | 0 | 1 | No | 2u |
| `S08_samm_silent_version_bump` | `samm_version_bump` | No | 0 | 1 | 0 | 1 | No | 3u |
| `S09_sign_convention_net_flow` | `sign_inversion` | No | 0 | 1 | 0 | 1 | No | 2u |
| `S10_cost_basis_unit_to_lot` | `cost_basis_high_impact` | No | 0 | 3 | 0 | 3 | No | 2u |
| `S11_aggregation_window_shift` | `aggregation_window` | No | 0 | 3 | 0 | 3 | No | 4u |
| `S12_compound_unit_and_boundary_drift` | `compound_multi_attribute` | No | 0 | 3 | 0 | 3 | No | 5u |
| `S13_neg_physical_factory_outage` | `negative_control_outage` | Yes | — | — | 0 | 0 | No | 0u |
| `S14_neg_seasonal_demand_regime_shift` | `negative_control_ramp` | Yes | — | — | 0 | 0 | No | 0u |

---

## Multi-Company Docker Compose Federation

Launch the 3-container federation (`supplier-aas:8001`, `driftbridge-sidecar:8000`, `assembler-scheduler:8002`):

```bash
docker compose -f docker/docker-compose.yml up --build -d

# 1. Bootstrap initial shift-based capacity mapping
curl -X POST http://localhost:8002/bootstrap

# 2. Warm baseline with 10 normal ticks
for i in $(seq 1 10); do curl -s -X POST http://localhost:8002/tick | jq .action,.scheduled_units; done

# 3. Inject unannounced shift-to-hour semantic drift on Company A Supplier
curl -X POST http://localhost:8001/inject-drift -H "Content-Type: application/json" -d '{"mode":"shift_to_hour"}'

# 4. Next tick fails closed with ⊥ (SAFE_HOLD_ON_BOTTOM), negotiates via A2A, validates SHACL+UCUM, promotes v2!
curl -s -X POST http://localhost:8002/tick | jq .

# 5. Following tick resumes normal planning on v2 (80.0 scheduled units)!
curl -s -X POST http://localhost:8002/tick | jq .
```

---

## Ecosystem Compatibility (`driftbridge.ecosystem.v1`)

All DriftBridge provenance events, quarantine receipts, and repair decisions are wrapped in a standardized `EcosystemEnvelope` (`schema_version: "driftbridge.ecosystem.v1"`, `provenance_iri`, `evidence_hash`, `traceparent`, `payload`) designed for direct composition with **ForkTwin** counterfactual replay and **CovenantDT** actuation gating.

---

## License

Apache License 2.0 — see [LICENSE](LICENSE).
