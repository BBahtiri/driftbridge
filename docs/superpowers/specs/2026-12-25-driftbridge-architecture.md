# DriftBridge — LCIM Level 5 Runtime Semantic-Drift Repair Protocol & Federated Benchmark

**Architecture Specification** · Version 0.1.1 (Builder-Checked) · Date: 2026-12-25  
**Target Repository:** `BBahtiri/driftbridge` (private, Apache-2.0)  
**Research Anchor:** Sekar & Nezamoddini (Nov 2026, *arXiv:2611.02125*, LCIM-5 Requirements R1–R6); VLDB 2026 Structure-Boundary Rule.

---

## 1. Intent and the Problem We Are Solving

Modern federated digital twins and enterprise data integrations (Eclipse BaSyx AAS, Catena-X / Tractus-X SAMM, FIWARE NGSI-LD, W3C WoT, ERP/supply-chain feeds) validate **syntax** and **types**, not **runtime operational meaning**. Two independently owned systems can pass every schema validator while silently diverging in semantics:

| Field | Before Upstream Change | After Unannounced Change |
|---|---|---|
| Attribute | `capacity` | `capacity` |
| Data type | `int` / `float` | `int` / `float` |
| Reported value | `800` | `100` |
| Semantic meaning | Units per 8-hour shift (`{units}/(8.h)`) | Units per hour (`{units}/h`) |
| True hourly capacity | `100 units/h` | `100 units/h` |
| Downstream value (old `/8` mapping) | `100 units/h` | **`12.5 units/h` (corrupted!)** |
| Schema validation | Pass | **Pass** |

Even harder: a **genuine physical disruption** (e.g., a factory losing 87.5% of its production lines) generates the *exact same* univariate numeric drop (`800 → 100`) on `capacity`. Any detector or auto-repair agent relying on univariate statistics or unconstrained LLM guessing will either silently misplan or corrupt valid mappings during physical outages.

**DriftBridge** operationalizes all six Levels of Conceptual Interoperability Model Level 5 (**LCIM-5**) requirements (`R1–R6`) as a lightweight, standards-native Python middleware sidecar and reproducible open-source benchmark (**DriftBench-L5**).

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Trustworthy Detection & Fail-Closed Quarantine First (P0):** Detect unannounced mid-run semantic shifts across independent twins, distinguish them from genuine physical disruptions via cross-signal consistency, and quarantine untrusted mappings behind an algebraically explicit `UnknownSemanticValue` (`⊥`) sentinel.
2. **Versioned, Auditable Semantic Contracts (P0):** Persist every inter-twin mapping in **Oxigraph** (`pyoxigraph`) using **SSSOM + W3C RDF 1.2 reifiers + PROV-O** lineage with deterministic **SHACL** and **UCUM** dimensional validation.
3. **Evidence-Governed Neuro-Symbolic Repair (P1–P2):** Never auto-promote an LLM- or heuristic-proposed mapping until it passes the deterministic conjunctive gate:
   $$\text{Accept}(\hat{\phi}_{ij}) \iff \text{Valid}_{\text{sem}} \land \text{Safe}_{\text{op}} \land \text{Evidence}(\hat{\phi}_{ij}) \ge \eta$$
   backed by staged, scoped **A2A v1.2** partial-disclosure negotiation with hard **Privacy Disclosure Budget** accounting and governed human escalation.
4. **Adaptive Learner Protection (P3):** Expose a `MappingHealth` channel for Gymnasium / RL / agentic learners that masks or freezes policy updates during `SUSPECT`/`⊥` windows so policies never distort weights to compensate for unit errors.
5. **Reproducible Flagship Benchmark (P0 / R6):** Ship **DriftBench-L5** with **14 scripted scenarios** (12 unannounced semantic drift classes + 2 physical-disruption negative controls), **3 comparative baselines** (`static_mapping`, `unconstrained_llm_repair`, `driftbridge_neuro_symbolic`), one-command local execution, and a runnable Docker Compose multi-company federation.
6. **Ecosystem Composability:** Emit standardized provenance, evidence, and validation envelopes designed to plug directly into future **ForkTwin** (counterfactual replay) and **CovenantDT** (actuation gating) repositories.

### Non-Goals (v0.1 Scope Boundary)
- **No Rust core in v0.1:** Python 3.12 + Rust-backed Python wheels (`pyoxigraph`) is our MVP stack; native Rust rewrites are deferred until profiled latency bottlenecks warrant them.
- **No FMI 3.0 / WebAssembly physics engines or extra graph DBs (Neo4j/LadybugDB):** Oxigraph is the sole semantic graph store; shadow replay (`Safe_op`) runs against deterministic downstream planner/scheduler replays rather than full FMU co-simulation.
- **No prose-to-ontology LLM graph extraction:** Strictly obeys the **VLDB 2026 Structure-Boundary Rule** — RDF graphs store compact, typed mappings, provenance, shapes, and contracts, never sprawling LLM-summarized prose.
- **No external LLM API key required to run benchmarks or tests:** The repair proposer uses a deterministic neuro-symbolic hypothesis engine by default, with a clean pluggable `RepairProposer` protocol so external LLM providers can be attached optionally without breaking zero-cost reproducible CI.

### Anti-Goals (Failure Modes We Actively Prevent)
- Silently coercing `UnknownSemanticValue (⊥)` to `0`, `0.0`, `NaN`, `None`, or a cached stale value.
- Auto-promoting unverified mapping patches based solely on numeric ratio fitting without partner attestation or semantic/dimensional proof.
- Triggering mapping rewrites or transient `SUSPECT` quarantines during genuine physical plant outages or demand shifts (false-alarm corruption).
- Dumping a partner's proprietary ontology or unrelated submodels during repair negotiation (privacy leakage).
- Using `eval()` or unsandboxed code execution for mapping transformation expressions.

---

## 3. Architecture Trade-Offs & Chosen Approach

| Approach | Summary | Trade-Offs | Verdict |
|---|---|---|---|
| **A. Python-First + Rust-Backed Standards Core (Chosen)** | Python 3.12 (`pydantic`, `fastapi`, `typer`) + `pyoxigraph` (Rust RDF 1.2/SPARQL engine) + `pyshacl` + `pint`/UCUM + `basyx-python-sdk` 2.2.0 + `mcp` + A2A v1.2 JSON-RPC + Docker Compose federation. | Fastest velocity for full P0–P3 vertical slice and benchmark iteration; inherits Oxigraph's Rust graph performance with zero JVM overhead; easy `pip install` adoption for Data & AI Architects. Slightly slower SHACL validation (`pyshacl` over `rdflib`) than native Rust `rudof`, acceptable for supervisory mapping-change events (not millisecond PLC loops). | **Selected** |
| **B. Rust-First Core + PyO3 Bindings** | Build registry, SHACL (`rudof`), detector, and sidecar in Rust crates and wrap with `maturin`/PyO3. | Lower p99 latency, but slows iteration on BaSyx AAS v3.1.2, NGSI-LD, Gymnasium RL wrappers, and 14 benchmark scenarios by 3–5× before validating interfaces. | Deferred to v0.3+ for profiled bottlenecks |
| **C. Pure JSON / Lightweight Dict Registry** | Skip Oxigraph, RDF 1.2, SHACL, and BaSyx AAS; use plain JSON files and Pydantic validators. | Faster initial prototype, but forfeits W3C RDF 1.2 statement-level provenance, SSSOM interoperability, SHACL validation, Catena-X/BaSyx compatibility, and research credibility against Sekar & Nezamoddini (2026). | Rejected (user selected Full Standards Stack) |

---

## 4. High-Level System Architecture

### 4.1 End-to-End Runtime Dataflow

```mermaid
flowchart LR
    subgraph Supplier["Company A: Supplier Twin"]
        SAAS["BaSyx AAS v3.1.2 / NGSI-LD Emitter"]
        A2AR["A2A v1.2 Semantic Responder (Partial Disclosure)"]
    end

    subgraph Sidecar["DriftBridge Runtime Sidecar (LCIM-5)"]
        ADAPT["Protocol Adapters (AAS / NGSI-LD / JSON-LD)"]
        REG["R1: Oxigraph RDF 1.2 + SSSOM + PROV-O Registry"]
        MON["R3: Cross-Signal Stream Monitor & Fault Discriminator"]
        SENT["R2: Quarantine Sentinel (UnknownSemanticValue ⊥)"]
        NEG["R4: Staged A2A Negotiator + Privacy Budget"]
        GATE["R4: Neuro-Symbolic Gate (Valid_sem ∧ Safe_op ∧ Evidence ≥ η)"]
        SHACL["SHACL + UCUM Dimensional Validator"]
        SHADOW["Shadow Replay Verifier (Safe_op)"]
        MCP["MCP Server Adapter"]
        RL["R5: MappingHealth RL Protection Channel"]
    end

    subgraph Assembler["Company B: Assembler Twin & Agents"]
        SCHED["Production Scheduler / Planner"]
        AGENT["AI Agent (MCP Client) / RL Policy"]
        HUM["Human Steward Approval Queue"]
    end

    SAAS --> ADAPT
    ADAPT --> MON
    MON --> REG
    REG --> SENT
    MON -->|Drift Confirmed / Suspect| SENT
    MON -->|Drift Confirmed / Suspect| NEG
    NEG <-->|Staged Scoped Query + Signed Attestation| A2AR
    NEG --> GATE
    GATE --> SHACL
    GATE --> SHADOW
    GATE -->|PROMOTE| REG
    GATE -->|ESCALATE_HUMAN| HUM
    HUM -->|Approve / Reject| REG
    SENT -->|Translated Value or ⊥| SCHED
    SENT --> MCP
    REG --> RL
    MCP --> AGENT
    RL --> AGENT
```

### 4.2 Mapping Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: Registered & Validated (SHACL + UCUM)
    ACTIVE --> ACTIVE: PHYSICAL_DISRUPTION (Operational Alert Only; No Quarantine)
    ACTIVE --> SUSPECT: Unreferenced Statistical Anomaly
    SUSPECT --> QUARANTINED: Quarantine ⊥ & Start Staged A2A Verification
    ACTIVE --> QUARANTINED: Deterministic Metadata/IRI Break OR Cross-Signal Drift Confirmed
    QUARANTINED --> REPAIR_CANDIDATE: Scoped A2A Attestation + Proposer Hypothesis φ̂
    REPAIR_CANDIDATE --> QUARANTINED: Gate REJECT (Valid_sem=F or Safe_op=F or Evidence < η_min)
    REPAIR_CANDIDATE --> PENDING_APPROVAL: Gate ESCALATE_HUMAN (High-Impact OR η_min ≤ Evidence < η_auto)
    REPAIR_CANDIDATE --> ACTIVE: Gate PROMOTE (Low/Med-Impact ∧ Evidence ≥ η_auto)
    PENDING_APPROVAL --> ACTIVE: Human Steward Approves (Signed PROV-O Record)
    PENDING_APPROVAL --> QUARANTINED: Human Steward Rejects
    ACTIVE --> DEPRECATED: Superseded by New Versioned Mapping v{N+1}
```

---

## 5. Detailed Subsystem Design (R1–R6)

### 5.1 R1 — Versioned Semantic Mapping Registry (`registry/oxigraph_store.py`)
- **Storage Engine:** Embedded `pyoxigraph.Store` (in-memory for fast tests/benchmarks, or persistent RocksDB directory for sidecar deployments).
- **RDF 1.2 + SSSOM + PROV-O Representation (Exact W3C RDF 1.2 Compliance):**
  - Each `MappingRecord` is stored as a versioned RDF resource `db:mapping/{mapping_id}/v{version}` inside its own named graph `https://w3id.org/driftbridge/graph/mapping/{mapping_id}/v{version}` (plus a default index graph for fast latest-version lookup):
    - `sssom:subject_id` (source IRI, e.g. `urn:supplier:submodel:capacity#value`)
    - `sssom:object_id` (target IRI, e.g. `urn:assembler:planning#hourly_throughput`)
    - `sssom:predicate_id` (e.g. `skos:exactMatch` or `skos:closeMatch`)
    - `sssom:mapping_justification` (`semapv:ManualMappingCuration`, `semapv:CompositeMatching`, etc.)
    - `db:valueType` (`NUMERIC` or `CATEGORICAL`), `db:allowNegative` (`xsd:boolean`), `db:expectedContextIri` (optional IRI for NGSI-LD `@context` collision detection)
    - Source & target model versions (`db:sourceModelVersion`, `db:targetModelVersion`), UCUM units (`db:sourceUnit`, `db:targetUnit`, using `"{nominal}"` for categorical mappings), `db:boundaryDefinition`, `db:signConvention`, `db:aggregationWindow`, safe transform expression (`db:transformExpr`), `db:status`, `sssom:confidence`, and `db:impactLevel` (`LOW`, `MEDIUM`, `HIGH`).
    - Direct RDF 1.1 PROV-O properties on the `<mapping>` node (`prov:generatedAtTime`, `prov:wasAttributedTo`, `db:evidenceScore`, `db:attestationId`, `prov:wasRevisionOf`) so W3C SHACL Core validates them deterministically.
  - **W3C RDF 1.2 Reifier Annotations:** Because W3C RDF 1.2 forbids triple terms in the subject position, statement-level provenance uses standard RDF 1.2 `rdf:reifies` reifiers (`Quad(reifier_node, rdf:reifies, Triple(mapping_node, db:transformExpr, expr_lit), graph)` + `Quad(reifier_node, prov:wasGeneratedBy, activity_iri, graph)`).
  - **Dual Export Boundary (RDF 1.1 Turtle vs. RDF 1.2 TriG):**
    - `mapping_record_to_rdf11_turtle(record)` is a single canonical RDF 1.1 serializer shared by **both** `OxigraphMappingRegistry.export_turtle(...)` (which iterates the target named graph(s) excluding `rdf:reifies` triple-term quads) and `ShaclValidator.validate_mapping(record)` — guaranteeing `rdflib`/`pyshacl` never encounters RDF 1.2 `<<( ... )>>` syntax errors while validating the exact same RDF schema.
    - `export_rdf12_trig(mapping_id=None)` dumps full RDF 1.2 TriG including `rdf:reifies` statement provenance.
  - **Immutability, `get_latest()`, & Rollback:** `get_active(mapping_id)` returns the active version (or `None` when quarantined/pending); `get_latest(mapping_id)` always returns the highest version regardless of status so quarantine, escalation, and steward approval workflows can locate it. Promoting a repair creates `v{N+1}` with `prov:wasRevisionOf` pointing to `v{N}` and marks `v{N}` as `DEPRECATED`.

### 5.2 R2 — Algebraically Explicit Quarantine Sentinel (`core/sentinel.py`)
- **`UnknownSemanticValue` (`⊥`):** Frozen, strongly typed Python value object (symbol `"⊥"`, JSON-LD `@type: "https://w3id.org/driftbridge/vocab#UnknownSemanticValue"`).
- **Strict Non-Coercion Invariants:**
  - `float(⊥)` and `int(⊥)` raise `SemanticQuarantineError` (NEVER returns `0`, `0.0`, or `NaN`).
  - `bool(⊥)` raises `SemanticQuarantineError` (prevents accidental `if value:` truthiness bugs).
  - `⊥ == 0`, `⊥ == 0.0`, `⊥ == None` all evaluate to `False`.
  - Arithmetic operators (`+`, `-`, `*`, `/` and reflected variants) propagate `⊥` with appended lineage (`⊥ + 5 -> ⊥`, `10 * ⊥ -> ⊥`); ordering comparisons (`<`, `<=`, `>`, `>=`) raise `SemanticQuarantineError`.
- **Cross-Protocol Serialization:**
  - **JSON-LD / NGSI-LD:** `{"@type": "https://w3id.org/driftbridge/vocab#UnknownSemanticValue", "symbol": "⊥", "mapping_id": "...", "status": "QUARANTINED", "reason": "...", "quarantined_at": "..."}`
  - **Eclipse BaSyx AAS v3.1.2:** Injects `Qualifier(type_="https://w3id.org/driftbridge/vocab#SemanticStatus", value_type=datatypes.String, value="QUARANTINED_BOTTOM")` on the `Property` and sets `value=None` (explicitly unset in AAS rather than `0`) alongside a companion quarantine reason qualifier.
  - **MCP Tool Responses:** Sets structured `is_quarantined: true`, `semantic_value: {"@type": "...", "symbol": "⊥", ...}`, never returning a raw numeric fallback.

### 5.3 Safe Transform Evaluator (`core/transforms.py`)
- Replaces `eval()` with a strict Python `ast`-parsed evaluator permitting **only**:
  - Variable `x` (numeric input)
  - Numeric literals (`int`, `float`)
  - Unary `+`, `-` and binary `+`, `-`, `*`, `/` (with division-by-zero raising `TransformEvaluationError`)
  - All calls, imports, attribute access, lambdas, comprehensions, exponents (`**`), and unknown variables are rejected at parse time.
- Categorical mappings (`ValueType.CATEGORICAL`) only accept identity transform `"x"` and bypass arithmetic AST execution entirely.

### 5.4 SHACL + UCUM Validation (`validation/ucum.py`, `validation/shacl_gate.py`)
- **UCUM Dimensional Validator (`validation/ucum.py`):**
  - Maps industrial UCUM codes (`{units}/(8.h)`, `{units}/h`, `{units}`, `kg`, `[lb_av]`, `Cel`, `[degF]`, `%`, `1`, `d`, `h`, `kW`, `W`, `kW.h`, `USD/{unit}`, `USD/(100.{unit})`, `{nominal}`) into canonical `pint` `Quantity` / dimensionality expressions.
  - **Validation Modes (explicit handling of unit, sign, boundary, and categorical drifts):**
    1. **Categorical (`{nominal} -> {nominal}`):** Requires `transform_expr == "x"`; returns `valid=True, dimensionality_match=True, numerical_match=True`.
    2. **Standard Unit/Time-Base/Scale (`mode="exact"`):** Evaluates two probe points (`x = 10.0` and `x = 100.0`) so both linear scale AND affine temperature offsets (`°F → °C`) are verified within `rel_tol = 1e-3`. Requires `dimensionality_match=True` AND `numerical_match=True`.
    3. **Attested Sign-Convention Flip (`mode="sign_flipped"`):** When partner attests a `sign_convention` inversion (S09), verifies `actual(probe) == -expected(probe)` within `rel_tol`. Returns `valid=True, dimensionality_match=True, numerical_match=True` (`s_unit_exact = 1.0`).
    4. **Attested Boundary / Aggregation Shift (`mode="dimensionality_only"`):** When partner attests a `boundary_definition` (S05) or `aggregation_window` (S11) change while `source_unit` and `target_unit` remain dimensionally compatible, verifies `dimensionality_match=True` and finite well-formed AST transform; sets `valid=True, dimensionality_match=True, numerical_match=False` (causing `s_unit_exact = 0.0` in `AcceptanceGate`, which forces human-steward escalation!).
- **SHACL Validation Gate (`validation/shacl_gate.py`):**
  - Ships canonical W3C SHACL Core shapes in `src/driftbridge/registry/shapes/mapping_shapes.ttl` enforcing:
    - Mandatory SSSOM subject/object/predicate IRIs
    - Valid `db:status` from closed enumeration (`ACTIVE`, `SUSPECT`, `QUARANTINED`, `REPAIR_CANDIDATE`, `PENDING_APPROVAL`, `DEPRECATED`)
    - Non-empty valid `db:sourceUnit`, `db:targetUnit`, `db:sourceModelVersion`, `db:targetModelVersion`, `db:transformExpr`
    - Required PROV-O lineage (`prov:generatedAtTime`, `prov:wasAttributedTo`) on every mapping
    - Mandatory `db:evidenceScore` and `db:attestationId` on any **repaired (`db:version > 1`) `ACTIVE`** mapping (enforced via SHACL SPARQL constraint or conditional shape on `version > 1 && status == ACTIVE`).
  - Executes `pyshacl.validate()` against `mapping_record_to_rdf11_turtle(record)` or `registry.export_turtle(mapping_id)`.

### 5.5 R3 — Cross-Signal Drift Detector & Physical-Disruption Discriminator (`detection/`)
Directly addresses the **#1 technical risk**: *separating unannounced semantic drift from genuine physical disruptions*.

```mermaid
flowchart TD
    OBS["Incoming Observation (raw_value, source_iri, model_version, context_iri, reference_signals)"] --> M1{"Deterministic Metadata / Schema / IRI Check"}
    M1 -->|"model_version changed OR source_unit tag changed OR context_iri mismatch"| CONF["DRIFT_CONFIRMED (Deterministic, TTD = 0)"]
    M1 -->|"Metadata unchanged"| VT{"value_type == CATEGORICAL?"}
    VT -->|"Yes"| OK0["HEALTHY (Skip Numeric Stats)"]
    VT -->|"No (NUMERIC)"| M2{"Univariate Change-Point Check (Robust Z-Score, Ratio Shift, Sign Flip)"}
    M2 -->|"Within normal envelope"| OK["HEALTHY (Update BaselineSnapshot)"]
    M2 -->|"Significant step / scale / sign / offset anomaly"| M3{"Cross-Signal Physical Consistency Check"}
    M3 -->|"Reference signals UNCHANGED -> |r_now - r_base| / max(|r_base|, eps) > tol"| CONF2["DRIFT_CONFIRMED (Cross-Signal Semantic Drift)"]
    M3 -->|"Reference signals moved IN PROPORTION -> |r_now - r_base| / max(|r_base|, eps) <= tol"| PHYS["PHYSICAL_DISRUPTION (Keep Mapping ACTIVE; Emit Operational Alert Only)"]
    M3 -->|"No valid reference signal available"| SUSP["SUSPECT -> Quarantine ⊥ & Trigger Staged A2A Verification"]
```

- **Robust Numerical Design (eliminating edge-case traps):**
  - **Zero-MAD Scale Floor:** `robust_sigma = max(1.4826 * mad, 0.01 * abs(median), 1e-6)` so constant synthetic streams (`capacity = 800.0` × 15) neither divide by zero nor explode on minor noise, paired with an independent `ratio_shift` trigger (`|mapped - median| / max(|median|, 1e-6) >= 0.25` when `abs(median) > 1e-3`).
  - **Signed & Zero-Guarded Cross-Signal Ratios:** Uses `abs(r_base)` in the denominator (`abs(r_now - r_base) / max(abs(r_base), 1e-6)`) and skips any reference signal with `abs(ref) < 1e-6`, preventing negative-ratio sign-inversion bugs (S09) and zero-reference division bugs (S03/S13).
  - **Sign-Flip Detection:** When baseline mapped values are strictly positive (`> 0`) or strictly negative (`< 0`) and `obs` flips sign while reference signal sign does NOT flip, immediately emits `DRIFT_CONFIRMED` with `recommended_scopes = ["sign_convention", "unit"]`.
  - **Baseline Snapshot Export & Re-baselining:** Maintains a frozen `BaselineSnapshot(mapped_median, mapped_mad, mapped_min, mapped_max, ref_ratios)` per `mapping_id` (frozen upon anomaly so drift never poisons baseline stats). When a repaired mapping `v2` is promoted, `rebaseline(mapping_id, preserve_mapped_baseline=True)` clears the raw-value buffer and syncs metadata while retaining the semantic mapped baseline so `v2` does not falsely re-quarantine on step `t + 1`.
  - **No Transient `SUSPECT` on `PHYSICAL_DISRUPTION`:** On `S13`/`S14`, the mapping stays `ACTIVE`, returns the real translated float, and `MappingHealthChannel` stays `HEALTHY` (zero false RL freeze).

### 5.6 R4 — Staged A2A v1.2 Partial-Disclosure Negotiator (`negotiation/`)
- **Agent Card (`/.well-known/agent-card.json`):** A2A v1.2 card declaring `protocol_version="1.2"`, `agent_id`, `endpoint_url`, `skills=["semantic_metadata_query"]`, and `key_id`.
- **Strict Partial-Disclosure Scope & Privacy Disclosure Budget:**
  - `ALLOWED_SCOPES = {"unit", "time_base", "boundary_definition", "sign_convention", "iri_canonical", "model_version", "aggregation_window"}`
  - Unit costs: `boundary_definition = 2`, all other allowed scopes `= 1`.
  - Default session/incident cap: `max_budget = 6` units (shared across a compound incident like S12, and independently enforced on both client `PrivacyBudgetTracker` and server `PartnerSemanticResponder`).
- **Staged Querying Protocol (Minimal Disclosure):**
  - **Stage 1 (cheap core scopes, 2 units):**
    - IRI collision / context mismatch → `["iri_canonical", "model_version"]` (`2` units)
    - Version bump → `["unit", "model_version"]` (`2` units)
    - Sign flip → `["sign_convention", "unit"]` (`2` units)
    - Numeric step / shift → `["unit", "time_base"]` (`2` units)
  - **Stage 2 (only if Stage 1 disclosed no change in unit/time-base/sign/IRI):**
    - Queries `["boundary_definition"]` (`+2` units); if still unchanged, queries `["aggregation_window"]` (`+1` unit).
  - Result: `S01` spends **2 units** (`<= 3`); `S05` spends **4 units**; `S12` (compound `capacity` + `availability` sharing `max_budget = 6`) spends `2 + 3 = 5` units (`<= 6`) — using `["unit"]` (`1`) + `["boundary_definition"]` (`2`) for `availability` when `time_base` is not applicable!
- **Cryptographic Attestation:** Partner signs canonical JSON over `(attestation_id, iri, model_version, disclosed_fields, timestamp, nonce)` using `HMAC-SHA256` with pluggable `Signer` protocol.

### 5.7 R4 — Neuro-Symbolic Repair Proposer, Shadow Replay & Acceptance Gate (`repair/`)
- **Candidate Proposal (`proposer.py`):**
  - Receives `(current: MappingRecord, attestation: SignedSemanticAttestation, recent_observations: list[SignalObservation], baseline: BaselineSnapshot | None)`.
  - Handles all drift classes deterministically:
    1. **Unit / Time-Base / Cost-Basis / Version Bump (`S01–S04, S06, S08, S10`):** Synthesizes exact affine transform via `UcumValidator.synthesize_transform(new_unit, target_unit)`.
    2. **Sign-Convention Inversion (`S09`):** Synthesizes negated transform (`-x` or `-1.0 * (old_expr)`).
    3. **Conceptual Boundary / Aggregation Window (`S05, S11`):** Fits empirical correction from `baseline.ref_ratios` (or `baseline.mapped_median`) vs. recent post-drift observations (computing additive offset `x - delta` when additive variance is lower, or multiplicative factor `x * factor` otherwise).
    4. **Categorical IRI Collision (`S07`):** Updates `source_iri` and `expected_context_iri` to the partner's attested `iri_canonical` (with identity `"x"`) when the partner attests domain equivalence, or declines repair when domain-incompatible.
  - Exposes `RepairProposer` `Protocol` so any LLM-based proposer can plug into the identical deterministic gate.
- **Deterministic Conjunctive Acceptance Gate (`acceptance_gate.py`):**
  $$\text{Accept}(\hat{\phi}_{ij}) \iff \text{Valid}_{\text{sem}}(\hat{\phi}_{ij}) \land \text{Safe}_{\text{op}}(\hat{\phi}_{ij}) \land \text{Evidence}(\hat{\phi}_{ij}) \ge \eta$$
  - **Exact Order of Operations (guaranteeing SHACL `version > 1 ACTIVE` enforcement):**
    1. **Attestation Check:** Verify HMAC signature (`s_attest = 1.0` if valid else `0.0`). Invalid/tampered attestation immediately fails (`REJECT`).
    2. **UCUM / Transform Check:** Select validation mode (`categorical`, `sign_flipped`, `dimensionality_only`, or `exact`) based on attested changes; run `SafeTransformEvaluator.validate` (numeric) and `UcumValidator.validate_mapping_transform`.
    3. **Shadow Replay (`Safe_op`, `shadow_replay.py`):**
       - Numeric: Replays `recent_observations` through `candidate.transform_expr` and compares against scale-invariant expected values `baseline.ref_ratios[ref] * ref` (falling back to `baseline.mapped_median` if unreferenced). Enforces finite bounds and non-negativity **only when `candidate.allow_negative is False`** (so S03 `°C` and S09 signed net flows are handled accurately!). Computes `NRMSE` and `safe = (plan_violations == 0 and mean_relative_error <= 0.15)`.
       - Categorical (`S07`): Verifies non-empty string values and attested `iri_canonical` validity; sets `safe = True` and neutral `s_residual = 0.7`.
    4. **Evidence Score:**
       $$E(\hat{\phi}_{ij}) = 0.45 \cdot s_{\text{attest}} + 0.35 \cdot s_{\text{residual}} + 0.20 \cdot s_{\text{unit\_exact}}$$
       where `s_residual = max(0.0, 1.0 - nrmse)` (or `0.7` for attested categorical/unreferenced observations) and `s_unit_exact = 1.0` if exact/sign-flipped/categorical match else `0.0` (boundary/aggregation shift).
    5. **Prospective SHACL Gate:** Constructs a prospective `ACTIVE` copy of `proposed_record` with `status = ACTIVE`, `evidence_score = E`, and `attestation_id = attestation.attestation_id`, and validates it via `ShaclValidator.validate_mapping(prospective_active)`. `Valid_sem = ucum_result.valid and shacl_result.conforms`.
    6. **Governance Decision:**
       - `not valid_sem` OR `not safe_op` OR `s_attest == 0.0` OR `E < η_min (0.65)` → **`REJECT`**
       - `impact_level == HIGH` OR `η_min ≤ E < η_auto (0.85)` → **`ESCALATE_HUMAN`** (`PENDING_APPROVAL`)
       - `impact_level in {LOW, MEDIUM}` AND `E ≥ η_auto (0.85)` → **`PROMOTE`**

### 5.8 Step-Timing Semantics & Governance Latency
- On the drift-triggering step `t_drift` with `auto_repair=True`:
  1. `DriftBridgeSidecar.process_observation()` detects drift, transitions mapping to `QUARANTINED`, and **always returns `⊥` (`quarantined=True`, `value=None`, `sentinel_json_ld=...`) on step `t_drift`** (fail-closed — zero corrupted values leak on the detection step).
  2. In the same step (after quarantine), if `auto_repair=True`, it runs staged A2A negotiation + `RepairProposer` + `AcceptanceGate`:
     - If `PROMOTE`: atomically promotes `v{N+1}` (`ACTIVE`) and re-baselines the detector (`preserve_mapped_baseline=True`) so step `t_drift + 1` translates cleanly (`TTD = 0`, `TTR = 1`).
     - If `ESCALATE_HUMAN`: sets status `PENDING_APPROVAL` and queues the candidate; subsequent steps emit `⊥` until `approve_repair(mapping_id, steward)` promotes `v{N+1}` and re-baselines the detector.
- In offline `DriftBench-L5`, a simulated human steward reviews valid `PENDING_APPROVAL` candidates after a configurable `steward_review_delay_steps = 3` (realistic governance latency), yielding finite, realistic `TTR` on escalated scenarios (`S05`, `S11`, `S12`) while preserving `0` corrupted plans during review.

### 5.9 Industrial, Agent & RL Adapters (`adapters/`)
1. **Eclipse BaSyx AAS v3.1.2 (`aas_basyx.py`):** Uses `basyx.aas.model` (`Submodel`, `AdministrativeInformation(version=model_version)`, `Property`, `Qualifier(type_=..., value_type=datatypes.String, value=...)`, `ExternalReference`, `Key(type_=KeyTypes.GLOBAL_REFERENCE, value=...)`, selecting `datatypes.Double` for `float` and `datatypes.String` for `str`). Uses an explicit `PropertySpec(semantic_id, value, unit)` dataclass rather than untyped tuples.
2. **NGSI-LD / JSON-LD (`ngsi_ld.py`):** Expands compacted NGSI-LD entity attributes against `@context` maps, catches **IRI context collisions** (`S07`), supports both `float` and `str` attribute values, and serializes `⊥` as typed JSON-LD quarantine nodes.
3. **MCP Server Adapter (`mcp_server.py`):** Built on `mcp.server.fastmcp.FastMCP`, typed against `SidecarProtocol` (defined in `core/models.py` so Task 7 has zero circular dependency on Task 9), exposing all **7 tools** (`translate_signal`, `get_mapping_status`, `list_quarantined_mappings`, `inspect_provenance`, `request_repair`, `approve_pending_repair`, `reject_pending_repair`) and **2 resources** (`driftbridge://registry/mappings`, `driftbridge://provenance/{mapping_id}`).
4. **R5 RL / Adaptive Learner Protection (`rl_protection.py`):**
   - `MappingHealthChannel` (`HEALTHY`, `SUSPECT`, `QUARANTINED`, `RECOVERING`, with `recovery_cooldown_steps: int = 0` by default).
   - `PolicyUpdateGate` accepting `Sequence[float | str | UnknownSemanticValue]`.
   - Gymnasium-compatible `DriftProtectedEnvWrapper` emitting **both** `info["feature_mask"]` and `info["quarantined_features"]` alongside `info["mapping_health"]` and `info["update_allowed"]`, freezing learner weight updates during `SUSPECT`/`QUARANTINED` windows.

### 5.10 R6 — DriftBench-L5 Evaluation Harness & Docker Compose Federation (`benchmark/`, `docker/`)
- **Federated Simulation (`federation.py`):**
  - Simulates a 2-company supply chain over `T = 120` discrete planning steps (drift/disruption injected at `t = 40`, seeded `numpy.random.default_rng` for 100% determinism).
  - **Corrupted Plan Definition (uniform across all 14 scenarios):**
    - Numeric scenarios (`S01–S06, S08–S14`): A downstream plan is **Corrupted** if the scheduler executes using a translated signal whose normalized value deviates from ground-truth semantic target by `> 10%` (or wrong sign for `S09`). When `⊥` is returned, the scheduler executes a safe hold/fallback (counts as `quarantined_steps += 1`, **`corrupted_plans += 0`**).
    - Categorical scenario (`S07`): A plan is **Corrupted** if it routes an order using a mis-resolved/conflicting IRI context without disambiguation.
  - **Compound Scenario Aggregation (`S12`):** `ttd_steps = max` across drifted mappings, `ttr_steps = max` across drifted mappings, `corrupted_plans = sum`, `disclosure_units = sum` (checked against shared `max_budget = 6`), `quarantined_steps = max`.
  - **Adaptive RL Scheduler:** Contextual linear Q/bandit learner estimating optimal hourly buffer allocation from observed throughput; measures `rl_policy_error = ||θ_final - θ_oracle||_2`.
- **14 Scripted Benchmark Scenarios (`scenarios.py`):**

| ID | Signal / Attribute | Injected Change at `t = 40` | Reference Signals | Impact | Expected DriftBridge Action |
|---|---|---|---|---|---|
| `S01` | `capacity` (`{units}/(8.h)`) | Shift → Hour (`{units}/h`, 8× drop) | `delivered_units` | `MEDIUM` | Detect cross-signal, `⊥`, A2A (`2u`), auto-promote `x` |
| `S02` | `part_mass` (`kg`) | Metric → Imperial (`[lb_av]`, 2.2046× jump) | `pallet_load_n` | `LOW` | Detect cross-signal, `⊥`, A2A (`2u`), auto-promote `x * 0.45359237` |
| `S03` | `curing_temp` (`Cel`, `allow_negative=True`) | Celsius → Fahrenheit (`[degF]`, `1.8x + 32`) | `heater_kw` | `MEDIUM` | Detect cross-signal, `⊥`, A2A (`2u`), auto-promote `(x - 32) * 5 / 9` |
| `S04` | `oee` (`%`) | Percent `0..100` → Ratio `1` (`0..1`) | `good_units_ratio` | `LOW` | Detect cross-signal, `⊥`, A2A (`2u`), auto-promote `x * 100.0` |
| `S05` | `availability` (`%`) | Boundary shift: scheduled maintenance excluded (+15% jump) | `uptime_sensor_pct` | `MEDIUM` | Detect cross-signal, `⊥`, staged A2A (`unit`+`boundary`), `ESCALATE_HUMAN` → steward approves |
| `S06` | `lead_time` (`d`) | Days → Hours (`h`, 24× jump) | `transit_hours` | `MEDIUM` | Detect cross-signal, `⊥`, A2A (`2u`), auto-promote `x` |
| `S07` | `category` (`{nominal}`, `CATEGORICAL`, NGSI-LD) | `@context` IRI collision (Orion-LD bug) | *(none)* | `LOW` | Deterministic `TTD = 0` `⊥`, A2A `iri_canonical` (`2u`), promote repaired IRI |
| `S08` | `power_kw` (`kW`, BaSyx AAS) | Unannounced SAMM version `1.0.0→2.0.0` (`kW → W`) | `delivered_units` | `MEDIUM` | Deterministic `TTD = 0` `⊥`, A2A (`2u`), auto-promote `x / 1000.0` |
| `S09` | `net_inventory_delta` (`{units}`, `allow_negative=True`) | Sign inversion (`+export` → `+import`) | `shipped_minus_recv` | `MEDIUM` | Detect sign flip, `⊥`, A2A (`2u`), auto-promote `-x` |
| `S10` | `unit_cost` (`USD/{unit}`) | Cost basis `USD/{unit}` → `USD/(100.{unit})` (100× jump) | `invoice_total_per_unit` | `HIGH` | Detect cross-signal, `⊥`, A2A (`2u`), `ESCALATE_HUMAN` (HIGH impact) → steward approves |
| `S11` | `peak_load` (`kW`) | Aggregation shift: `15min_mean` → `instantaneous_peak` (+35%) | `mean_power_kw` | `MEDIUM` | Detect cross-signal, `⊥`, staged A2A (`aggregation_window`), `ESCALATE_HUMAN` → steward approves |
| `S12` | `capacity` + `availability` (Compound) | Simultaneous S01 unit shift + S05 boundary shift | `delivered_units`, `uptime_sensor_pct` | `MEDIUM` | Quarantine both, shared Privacy Budget `<= 6`, auto-promote `capacity`, steward-approve `availability` |
| `S13` | `capacity` (**Negative Control 1**) | **Physical outage:** 87.5% drop in BOTH `capacity` AND `delivered_units` | `delivered_units` | `MEDIUM` | **`PHYSICAL_DISRUPTION`** — zero quarantine, zero rewrite, operational alert only |
| `S14` | `capacity` (**Negative Control 2**) | **Physical ramp:** +40% correlated ramp across `capacity`, `delivered_units`, `power_kw` | `delivered_units`, `power_kw` | `MEDIUM` | **`PHYSICAL_DISRUPTION` / `HEALTHY`** — zero quarantine, zero rewrite |

- **3 Comparative Baselines (`baselines.py`):**
  1. `static_mapping` (LCIM L3/L4): Never detects drift; accumulates corrupted plans (`t = 40..120`) and degrades RL policy.
  2. `unconstrained_llm_repair` (Naive Auto-Repair): Fits numeric ratios on univariate shifts without cross-signal fault discrimination, SHACL/UCUM validation, or A2A attestation — **falsely rewrites mappings on S13/S14 physical disruptions** (`false_alarm_rate = 1.0`), cannot disambiguate S07 IRI collisions, and risks unsafe promotions.
  3. `driftbridge_neuro_symbolic` (LCIM L5): Fail-closed `⊥` quarantine (`0` or near-zero corrupted plans), low TTD/TTR, `0%` false-alarm rate on S13/S14, strict Privacy Disclosure Budget compliance (`<= 6`), and protected RL policy stability.

- **Docker Compose Multi-Company Federation (`docker/docker-compose.yml`):**
  - 3 isolated containers on a bridge network:
    - `supplier-aas` (`:8001`): Serves BaSyx AAS v3.1.2 submodels, NGSI-LD telemetry, `POST /inject-drift`, and A2A v1.2 `/.well-known/agent-card.json` + `POST /a2a` Responder.
    - `driftbridge-sidecar` (`:8000`): Runs Oxigraph registry, drift monitor, `⊥` quarantine proxy, A2A negotiator, SHACL+UCUM gate, and REST/MCP APIs.
    - `assembler-scheduler` (`:8002`): Polls translated values through `driftbridge-sidecar`, executes plans (halting safely on `⊥`), and exposes live metrics.

---

## 6. Ecosystem Shared Contracts (CovenantDT & ForkTwin Ready)

All emitted receipts (`DriftAlert`, `RepairDecision`, `QuarantineReceipt`, `ProvenanceRecord`) wrap a shared `EcosystemEnvelope` (`schema_version: "driftbridge.ecosystem.v1"`, `event_id`, `traceparent`, `provenance_iri`, `producer: "driftbridge"`, `evidence_hash`, `created_at`, `payload`) so future **ForkTwin** counterfactual branches and **CovenantDT** actuation gates can ingest DriftBridge trust verdicts without glue rewrites.

---

## 7. Builder Decisions (Defaults Settled in This Spec)

1. **Signing Primitive for A2A Attestations:** Deterministic `HMAC-SHA256` (`hmac` + `hashlib`) behind a pluggable `Signer` protocol (zero native C-crypto build friction, Ed25519-extensible).
2. **SHACL Engine:** `pyshacl` over canonical RDF 1.1 Turtle (`mapping_record_to_rdf11_turtle`), paired with native W3C RDF 1.2 `rdf:reifies` reifiers inside `pyoxigraph`.
3. **RL Protection Wrapper:** Implements Gymnasium `reset()` / `step()` contract with `numpy` (`recovery_cooldown_steps = 0` by default) without requiring heavy `gymnasium` / `torch` installs.
4. **GitHub Repository Setup:** Uses `create_github_repository` to create private `BBahtiri/driftbridge` (initializing an Antigravity project first if this conversation is not yet attached to one) once you approve this spec and plan.
