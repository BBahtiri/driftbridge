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

# Run the complete offline unit & integration test suite (82 tests, zero API keys required)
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

### 2. Live Anthropic API Ablation (`claude-haiku-5-5`, 22 Scenarios)

Reproduced live via `driftbridge bench run --live-anthropic --anthropic-model claude-haiku-5-5`, comparing live `claude-haiku-5-5` (adaptive thinking enabled) running **unconstrained** (`anthropic_llm_unconstrained`) vs. plugged **inside** DriftBridge's deterministic gate (`anthropic_llm_with_driftbridge_gate`) vs. zero-token deterministic `driftbridge_neuro_symbolic`:

| Strategy | Detected | Repaired | Safe Holds (`⊥`) | Mean TTD | Mean TTR | Corrupted Plans | False-Alarm Rate | Unsafe Promotions | Max Disclosure | p50 Step (ms) | p99 Step (ms) | Mean RL Error | LLM Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `static_mapping` | 0/18 | 0/16 | 0/2 | — | — | 1512 (82.2%) | 0.0% | 0 | 0u | 0.054 | 1.809 | 0.1901 | 0 |
| `unconstrained_llm_repair` (heuristic) | 16/18 | 14/16 | 0/2 | 0.00 | 1.00 | 406 (22.1%) | 75.0% | 5 | 0u | 0.055 | 1.984 | 0.0783 | 0 |
| `anthropic_llm_unconstrained` (`claude-haiku-5-5`) | 17/18 | 14/16 | 0/2 | 0.24 | 1.14 | 154 (8.4%) | 0.0% | 2 | 0u | 0.057 | 2,480.851 | 0.0178 | 27,952 |
| `anthropic_llm_with_driftbridge_gate` (`claude-haiku-5-5`) | **18/18** | 15/16 | **2/2** | **0.33** | 1.93 | **1 (0.1%)\*** | **0.0%** | **0** | **5u** | 0.429 | 5,546.120 | 0.0166 | 42,041 |
| `driftbridge_neuro_symbolic` (zero-token) | **18/18** | **16/16** | **2/2** | **0.33** | **2.00** | **1 (0.1%)\*** | **0.0%** | **0** | **5u** | **0.428** | **28.865** | **0.0164** | **0** |

**Key Ablation Takeaways:**
- **Why LLMs alone are not enough:** Even a frontier thinking model (`claude-haiku-5-5`) running unconstrained still suffered **154 corrupted plans (8.4%)** (`80` on `S05` conceptual boundary shift without A2A disclosure, `71` on `S16` creeping drift missed without CUSUM, `2` on `S12` during unquarantined TTD) and **2 unsafe promotions** on quarantine-hold scenarios (`S15` Byzantine lying partner, `S19` partner offline).
- **Why DriftBridge's deterministic gate works with LLMs:** Plugging live `claude-haiku-5-5` into `AnthropicLLMRepairProposer` behind DriftBridge's `AcceptanceGate` (`Valid_sem ∧ Safe_op ∧ Evidence ≥ η`) cut semantic corruptions from **154 → 0**, eliminated all unsafe promotions (**2 → 0**), rejected the Byzantine `{units}/(4.h)` lie on `S15` and an imprecise LLM empirical fit on `S11` safely into `⊥`, and spent **0 LLM tokens** on all 4 negative controls and `S19`.
- **VLDB 2026 Structure-Boundary Rule in practice:** Deterministic `driftbridge_neuro_symbolic` achieves **16/16** repaired, **2/2** safe holds, **0** unsafe promotions, and **0.0%** false alarms at **192× lower p99 step latency** (`28.87 ms` vs `5,546.12 ms`) and **0 LLM tokens**.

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

## External Telemetry Datasets (License Cleanliness)

DriftBridge is licensed under **Apache-2.0** and never vendors non-commercial research datasets (such as BATS v1.0, CC-BY-NC-4.0). Use `driftbridge.benchmark.datasets.load_telemetry_csv_or_synthetic(csv_path=...)` to benchmark against local CSV exports from Brick/BATS/plant historians at runtime with an automatic seeded synthetic fallback.

---

## Ecosystem Compatibility (`driftbridge.ecosystem.v1`)

All DriftBridge provenance events, quarantine receipts, and repair decisions are wrapped in a standardized `EcosystemEnvelope` (`schema_version: "driftbridge.ecosystem.v1"`, `provenance_iri`, `evidence_hash`, `traceparent`, `payload`) designed for direct composition with **ForkTwin** counterfactual replay and **CovenantDT** actuation gating.

---

## License

Apache License 2.0 — see [LICENSE](LICENSE).
