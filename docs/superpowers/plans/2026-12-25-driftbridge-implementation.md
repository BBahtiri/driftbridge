# DriftBridge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and verify **DriftBridge v0.1** — an LCIM Level 5 runtime semantic-drift detection, `⊥` quarantine, staged partial-disclosure A2A repair, RL protection, and **DriftBench-L5** 14-scenario benchmark platform — and publish it to the private GitHub repository `BBahtiri/driftbridge`.

**Architecture:** Python 3.12 standards-native sidecar backed by `pyoxigraph` (W3C RDF 1.2 reifiers + SSSOM + PROV-O, with shared RDF 1.1 Turtle export for `pyshacl`), `pint` UCUM dimensional validation (supporting exact, sign-flipped, boundary/aggregation dimensionality-only, and categorical modes), cross-signal drift vs. physical-disruption discrimination with `BaselineSnapshot` persistence, staged HMAC-signed A2A v1.2 negotiation with Privacy Disclosure Budget accounting, a conjunctive neuro-symbolic acceptance gate ($\text{Valid}_{\text{sem}} \land \text{Safe}_{\text{op}} \land \text{Evidence} \ge \eta$), Eclipse BaSyx AAS v3.1.2 / NGSI-LD / MCP / RL adapters, and a dual-mode (in-process + Docker Compose) DriftBench-L5 benchmark harness.

**Tech Stack:** Python 3.12, `pydantic>=2.9`, `pyoxigraph>=0.5`, `pyshacl>=0.30`, `rdflib>=7.0`, `pint>=0.24`, `basyx-python-sdk>=2.2`, `mcp>=2.0`, `fastapi>=0.115`, `uvicorn`, `httpx>=0.27`, `numpy>=2.0`, `typer>=0.15`, `rich>=13.0`, `pytest`, `ruff`, Docker Compose.

**Spec:** [architecture_spec.md](file:///home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/e27bec11-040a-4dba-8fc0-414bf5213701/architecture_spec.md)

---

## Global Constraints

- **Python floor:** Python `>=3.12`, managed via `pyproject.toml` with `src/` layout (`src/driftbridge/`).
- **License:** Apache-2.0 (`LICENSE`); never vendor CC-BY-NC datasets into the repository.
- **VLDB 2026 Structure-Boundary Rule:** RDF graphs in Oxigraph hold strictly typed mappings, SHACL shapes, and PROV-O receipts — never LLM-extracted prose graphs.
- **Zero-API-key reproducibility:** All unit tests, integration tests, and the full 14-scenario × 3-baseline `DriftBench-L5` run must succeed deterministically offline without external LLM keys.
- **Fail-closed safety:** `UnknownSemanticValue (⊥)` must never coerce to `0`, `0.0`, `None`, `NaN`, or `bool`; `eval()` is strictly forbidden in transform execution.
- **RDF 1.2 / 1.1 boundary:** Store statement-level provenance in `pyoxigraph` using W3C RDF 1.2 `rdf:reifies` (triple term in **object** position only); validate SHACL over RDF 1.1 Turtle produced by the single shared `mapping_record_to_rdf11_turtle()` serializer so `rdflib`/`pyshacl` never crashes on `<<( ... )>>`.
- **Ecosystem envelope:** Every alert, quarantine receipt, and repair decision must be serializable inside `EcosystemEnvelope(schema_version="driftbridge.ecosystem.v1", ...)` for downstream CovenantDT/ForkTwin interop.
- **Native 2026 standards only:** No deprecated SSE-only MCP, no pre-1.2 RDF-star subject-position syntax, no archived `aas-core3.0-python`, no KuzuDB, no NGSI v2.

## Review Focus

1. **Coercion / truthiness leak on `UnknownSemanticValue (⊥)`:** Downstream code calling `float(v)`, `int(v)`, `bool(v)`, `v == 0`, `v == None`, or `v < 50` must never silently treat quarantined values as zero or falsy — pinned in **Task 1** (`test_sentinel_rejects_coercion_and_ordering`).
2. **Unsafe or crashing `transform_expr`:** LLM-proposed or malicious expressions (`__import__('os')`, attribute access, huge powers `10**10**10`, or division by zero) must raise `TransformEvaluationError` without executing arbitrary code — pinned in **Task 1** (`test_transform_rejects_unsafe_ast_and_divzero`).
3. **False-alarm mapping corruption on genuine physical factory outages & negative-ratio sign traps:** An 87.5% drop in BOTH `capacity` and `delivered_units` must classify as `PHYSICAL_DISRUPTION` (keeping mapping `ACTIVE` and RL unfrozen), and negative baseline ratios must use `abs(r_base)` so sign flips are never misclassified — pinned in **Task 4** (`test_physical_outage_does_not_trigger_semantic_drift`, `test_sign_inversion_and_no_reference_signal_fail_closed`).
4. **Privacy-budget over-disclosure, staged querying, & forged A2A partner attestations:** Unscoped ontology dumps or budget-exceeding queries must be blocked on both client and responder, staged querying must keep S01 `<= 3` units and compound S12 `<= 6` units, and tampered HMAC signatures must cause `AcceptanceGate` rejection even when residual fit is 1.0 — pinned in **Task 5** (`test_privacy_budget_blocks_overdisclosure`) and **Task 6** (`test_gate_rejects_tampered_attestation`).
5. **NGSI-LD `@context` IRI collision on string `category` & RL policy contamination during `⊥` windows:** Categorical string observations must flow end-to-end without numeric type crashes, conflicting `@context` IRIs must trigger `TTD = 0` quarantine, and the RL wrapper must freeze updates strictly during `SUSPECT`/`QUARANTINED` windows — pinned in **Task 7** (`test_ngsi_ld_detects_iri_context_collision`) and **Task 8** (`test_rl_wrapper_freezes_updates_during_quarantine`).

---

### Task 1: Project Scaffolding, Core Domain Models, Safe Transforms, and `UnknownSemanticValue (⊥)` Sentinel

**Files:**
- Create: `pyproject.toml`, `LICENSE`, `.gitignore`, `src/driftbridge/__init__.py`
- Create: `src/driftbridge/core/__init__.py`
- Create: `src/driftbridge/core/models.py`
- Create: `src/driftbridge/core/transforms.py`
- Create: `src/driftbridge/core/sentinel.py`
- Test: `tests/conftest.py`, `tests/unit/test_transforms.py`, `tests/unit/test_sentinel.py`

**Interfaces:**
- Consumes: standard library (`ast`, `datetime`, `hashlib`, `enum`, `typing`), `pydantic>=2.9`.
- Produces (single source of truth in `driftbridge.core.models` — zero duplicate or circular models):
  - `MappingStatus(StrEnum)`: `ACTIVE`, `SUSPECT`, `QUARANTINED`, `REPAIR_CANDIDATE`, `PENDING_APPROVAL`, `DEPRECATED`
  - `ValueType(StrEnum)`: `NUMERIC`, `CATEGORICAL`
  - `ImpactLevel(StrEnum)`: `LOW`, `MEDIUM`, `HIGH`
  - `DriftClassification(StrEnum)`: `HEALTHY`, `SUSPECT`, `DRIFT_CONFIRMED`, `PHYSICAL_DISRUPTION`
  - `MappingRecord(BaseModel)`: `mapping_id: str`, `version: int`, `source_iri: str`, `target_iri: str`, `predicate_iri: str`, `source_model_version: str`, `target_model_version: str`, `source_unit: str`, `target_unit: str`, `transform_expr: str`, `value_type: ValueType = ValueType.NUMERIC`, `allow_negative: bool = False`, `expected_context_iri: str | None = None`, `boundary_definition: str = "default"`, `sign_convention: str = "positive_outflow"`, `aggregation_window: str = "instantaneous"`, `status: MappingStatus = MappingStatus.ACTIVE`, `confidence: float = 1.0`, `impact_level: ImpactLevel = ImpactLevel.MEDIUM`, `justification: str = "semapv:ManualMappingCuration"`, `evidence_score: float | None = None`, `attestation_id: str | None = None`, `created_at: datetime`, `created_by: str = "system"`, `previous_version_iri: str | None = None`
  - `SignalObservation(BaseModel)`: `mapping_id: str`, `timestamp: datetime`, `raw_value: float | str`, `source_iri: str`, `source_model_version: str`, `source_unit: str | None = None`, `context_iri: str | None = None`, `reference_signals: dict[str, float] = {}`
  - `BaselineSnapshot(BaseModel)`: `mapping_id: str`, `sample_count: int`, `mapped_median: float`, `mapped_mad: float`, `mapped_min: float`, `mapped_max: float`, `ref_ratios: dict[str, float]`, `baseline_sign: int | None` (`+1`, `-1`, or `None` if mixed)
  - `DriftAlert(BaseModel)`: `alert_id: str`, `mapping_id: str`, `classification: DriftClassification`, `reasons: list[str]`, `recommended_scopes: list[str]`, `timestamp: datetime`
  - `QuarantineReceipt(BaseModel)`: `mapping_id: str`, `mapping_version: int`, `status: MappingStatus`, `reason: str`, `quarantined_at: datetime`, `symbol: Literal["⊥"] = "⊥"`
  - `EvidenceBundle(BaseModel)`: `attestation_valid: bool`, `attestation_id: str | None`, `residual_score: float`, `unit_exact_score: float`, `composite_score: float`
  - `EcosystemEnvelope(BaseModel)`: `schema_version: Literal["driftbridge.ecosystem.v1"]`, `event_id: str`, `traceparent: str | None`, `producer: Literal["driftbridge"]`, `provenance_iri: str`, `evidence_hash: str`, `created_at: datetime`, `payload: dict[str, Any]`
  - `SidecarProtocol(Protocol)`: shared interface for Task 7 (`mcp_server.py`) & Task 9 (`DriftBridgeSidecar`) declaring `process_observation`, `get_mapping_status`, `list_mappings`, `list_quarantined_mappings`, `inspect_provenance`, `request_repair`, `approve_repair`, `reject_repair`.
  - `SafeTransformEvaluator`: `validate(expr: str, value_type: ValueType = ValueType.NUMERIC) -> None`, `evaluate(expr: str, x: float | str, value_type: ValueType = ValueType.NUMERIC) -> float | str`, `TransformEvaluationError(ValueError)`
  - `UnknownSemanticValue`: frozen sentinel (`symbol="⊥"`, `mapping_id`, `status`, `reason`, `quarantined_at`, `lineage: tuple[str, ...]`), `to_json_ld() -> dict[str, Any]`, `to_mcp_payload() -> dict[str, Any]`, `SemanticQuarantineError(RuntimeError)`, `is_unknown(value: Any) -> TypeGuard[UnknownSemanticValue]`

- [ ] **Step 1: Initialize repository scaffolding and install editable package**
  Create `pyproject.toml`, Apache-2.0 `LICENSE`, `.gitignore`, copy spec/plan into `docs/superpowers/`, and run `pip install -e ".[dev]"`.

- [ ] **Step 2: Write failing tests for safe transforms and `⊥` sentinel**
  In `tests/unit/test_transforms.py`:
  - `test_affine_and_categorical_transforms_evaluate_accurately`: checks `x / 8.0` on `800.0 -> 100.0`, `(x - 32.0) * 5.0 / 9.0` on `212.0 -> 100.0`, `-x` on `15.0 -> -15.0`, and categorical identity `"x"` on `"CNC_MILLING" -> "CNC_MILLING"`.
  - `test_transform_rejects_unsafe_ast_and_divzero` *(Review Focus #2)*: asserts `TransformEvaluationError` for `__import__('os').system('echo hi')`, `x.__class__`, `10 ** 1000`, `x / 0`, unknown variable `y + 1`, and non-identity transform on `ValueType.CATEGORICAL`.
  In `tests/unit/test_sentinel.py`:
  - `test_sentinel_rejects_coercion_and_ordering` *(Review Focus #1)*: asserts `float(u)`, `int(u)`, `bool(u)`, `u < 50`, `u >= 0` all raise `SemanticQuarantineError`, while `u == 0`, `u == 0.0`, `u == None` are `False` and `is_unknown(u)` is `True`.
  - `test_sentinel_algebraic_propagation_and_serialization`: asserts `u + 10`, `10 * u`, `u / 2` return `UnknownSemanticValue` with extended `lineage`, and `to_json_ld()["@type"] == "https://w3id.org/driftbridge/vocab#UnknownSemanticValue"` with `"symbol": "⊥"`.

- [ ] **Step 3: Run tests to verify failure**
  Run: `pytest tests/unit/test_transforms.py tests/unit/test_sentinel.py -v`
  Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 4: Implement `models.py`, `transforms.py`, and `sentinel.py`**
  Implement all Pydantic v2 models, `SidecarProtocol`, AST-whitelisted `SafeTransformEvaluator`, and `UnknownSemanticValue` with full binary/reflected propagation and strict coercion/ordering rejection.

- [ ] **Step 5: Run tests to verify pass and commit**
  Run: `pytest tests/unit/test_transforms.py tests/unit/test_sentinel.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(core): add domain models, AST-safe transforms, and UnknownSemanticValue sentinel"`

---

### Task 2: PROV-O Provenance Builder & Oxigraph RDF 1.2 + SSSOM Mapping Registry (R1)

**Files:**
- Create: `src/driftbridge/core/provenance.py`
- Create: `src/driftbridge/registry/__init__.py`
- Create: `src/driftbridge/registry/rdf_serializer.py`
- Create: `src/driftbridge/registry/oxigraph_store.py`
- Test: `tests/unit/test_oxigraph_registry.py`

**Interfaces:**
- Consumes: `MappingRecord`, `MappingStatus`, `EcosystemEnvelope` from `driftbridge.core.models`.
- Produces:
  - `ProvenanceRecord(BaseModel)`: `activity_iri: str`, `entity_iri: str`, `agent_iri: str`, `action: str`, `was_derived_from: list[str]`, `evidence_hash: str`, `timestamp: datetime`, `details: dict[str, Any]`
  - `ProvenanceLogger`: `record_event(...) -> ProvenanceRecord`, `to_rdf_turtle(record: ProvenanceRecord) -> str`, `to_envelope(record: ProvenanceRecord) -> EcosystemEnvelope`, `list_events(entity_prefix: str | None = None) -> list[ProvenanceRecord]`
  - `mapping_record_to_rdf11_turtle(record: MappingRecord) -> str` (single canonical RDF 1.1 Turtle serializer shared with Task 3 `ShaclValidator`!)
  - `OxigraphMappingRegistry`:
    - `__init__(self, store_path: str | None = None)`
    - `register(self, record: MappingRecord, actor: str = "system") -> MappingRecord`
    - `get_active(self, mapping_id: str) -> MappingRecord | None`
    - `get_latest(self, mapping_id: str) -> MappingRecord | None`
    - `get_version(self, mapping_id: str, version: int) -> MappingRecord | None`
    - `list_mappings(self, status: MappingStatus | None = None) -> list[MappingRecord]`
    - `transition_status(self, mapping_id: str, new_status: MappingStatus, reason: str, actor: str) -> MappingRecord`
    - `promote_new_version(self, mapping_id: str, updated: MappingRecord, actor: str, reason: str) -> MappingRecord`
    - `history(self, mapping_id: str) -> list[MappingRecord]`
    - `sparql_query(self, query: str) -> list[dict[str, str]]`
    - `export_turtle(self, mapping_id: str | None = None) -> str` (RDF 1.1 Turtle iterating target named graphs cleanly for `rdflib`/`pyshacl`)
    - `export_rdf12_trig(self, mapping_id: str | None = None) -> str` (Full RDF 1.2 TriG including `rdf:reifies` statement provenance)
    - `export_sssom_tsv(self) -> str`

- [ ] **Step 1: Write failing tests in `tests/unit/test_oxigraph_registry.py`**
  - `test_register_and_query_mapping_with_rdf12_reifier_provenance`: registers `capacity` mapping (`units/8h -> units/h`, `x / 8.0`), verifies `get_active` and `get_latest`, verifies SPARQL query returns `sssom:subject_id`, `prov:wasAttributedTo`, AND an `rdf:reifies` statement-level reifier pointing to `Triple(mapping, db:transformExpr, "x / 8.0")`, and verifies `export_turtle()` parses cleanly in `rdflib.Graph().parse(..., format="turtle")`.
  - `test_versioned_promotion_from_quarantined_preserves_history`: transitions `v1` to `QUARANTINED`, asserts `get_active()` is `None` while `get_latest()` returns `v1` (`QUARANTINED`), promotes `v2` (`x`), verifies `get_active()` returns `v2`, `get_version(..., 1).status == DEPRECATED`, `v2.previous_version_iri` links to `v1`, and `history()` returns `[v1, v2]`.
  - `test_sssom_tsv_export_contains_standard_columns`: verifies exported TSV contains `subject_id`, `predicate_id`, `object_id`, `mapping_justification`, `confidence`.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_oxigraph_registry.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `provenance.py`, `rdf_serializer.py`, and `oxigraph_store.py`**
  Store each version's RDF 1.1 triples + RDF 1.2 `rdf:reifies` reifier quads (triple term in **object** position only) in named graph `https://w3id.org/driftbridge/graph/mapping/{id}/v{ver}` inside `pyoxigraph.Store`. Mirror `prov:generatedAtTime`, `prov:wasAttributedTo`, `db:evidenceScore`, and `db:attestationId` directly on `<mapping>` so `mapping_record_to_rdf11_turtle()` and `export_turtle()` are 100% compatible with `rdflib`/`pyshacl`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_oxigraph_registry.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(registry): add Oxigraph RDF 1.2 + SSSOM + PROV-O versioned mapping registry"`

---

### Task 3: UCUM Dimensional Analyzer & Deterministic W3C SHACL Validation Gate (P0)

**Files:**
- Create: `src/driftbridge/registry/shapes/mapping_shapes.ttl`
- Create: `src/driftbridge/validation/__init__.py`
- Create: `src/driftbridge/validation/ucum.py`
- Create: `src/driftbridge/validation/shacl_gate.py`
- Test: `tests/unit/test_ucum_shacl.py`

**Interfaces:**
- Consumes: `MappingRecord`, `ValueType`, `SafeTransformEvaluator`, `mapping_record_to_rdf11_turtle`.
- Produces:
  - `UcumValidationMode(StrEnum)`: `EXACT`, `SIGN_FLIPPED`, `DIMENSIONALITY_ONLY`, `CATEGORICAL`
  - `UcumValidationResult(BaseModel)`: `valid: bool`, `mode: UcumValidationMode`, `source_unit: str`, `target_unit: str`, `dimensionality_match: bool`, `numerical_match: bool`, `expected_converted_probe: float | None`, `actual_converted_probe: float | None`, `message: str`
  - `UcumValidator`:
    - `is_known_unit(self, ucum_code: str) -> bool`
    - `validate_mapping_transform(self, source_unit: str, target_unit: str, transform_expr: str, mode: UcumValidationMode = UcumValidationMode.EXACT, rel_tol: float = 1e-3) -> UcumValidationResult`
    - `synthesize_transform(self, source_unit: str, target_unit: str) -> str | None`
  - `ShaclValidationResult(BaseModel)`: `conforms: bool`, `violation_count: int`, `violations: list[str]`, `report_text: str`
  - `ShaclValidator`:
    - `validate_turtle(self, data_turtle: str) -> ShaclValidationResult`
    - `validate_mapping(self, record: MappingRecord) -> ShaclValidationResult`

- [ ] **Step 1: Write failing tests in `tests/unit/test_ucum_shacl.py`**
  - `test_ucum_validates_exact_unit_and_affine_transforms`: verifies `{units}/(8.h) -> {units}/h` (`x / 8.0`), `[lb_av] -> kg` (`x * 0.45359237`), `[degF] -> Cel` (`(x - 32.0) * 5.0 / 9.0`), `1 -> %` (`x * 100.0`), `d -> h` (`x * 24.0`), `W -> kW` (`x / 1000.0`), `USD/(100.{unit}) -> USD/{unit}` (`x / 100.0`), and `synthesize_transform` for each pair.
  - `test_ucum_supports_sign_flipped_dimensionality_only_and_categorical_modes`: verifies `{units} -> {units}` with `-x` passes in `SIGN_FLIPPED` mode (and fails `EXACT`); `% -> %` with `x - 15.0` passes in `DIMENSIONALITY_ONLY` mode (`numerical_match=False`); `{nominal} -> {nominal}` with `x` passes in `CATEGORICAL` mode.
  - `test_ucum_rejects_dimensional_mismatch_and_wrong_factor`: asserts `kg -> h` fails (`dimensionality_match=False`) and `{units}/(8.h) -> {units}/h` with `x / 4.0` fails `EXACT`.
  - `test_shacl_accepts_valid_mapping_and_rejects_repaired_active_without_evidence`: verifies valid `v1 ACTIVE` conforms; verifies `v2 ACTIVE` with `evidence_score=0.92, attestation_id="att-1"` conforms; verifies `v2 ACTIVE` missing `attestation_id` or `evidence_score` fails SHACL.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_ucum_shacl.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `mapping_shapes.ttl`, `ucum.py`, and `shacl_gate.py`**
  Build `UcumValidator` using `pint.UnitRegistry` augmented with industrial UCUM definitions (`unit_item = [count]`, `shift8h = 8 * hour`, `lot100 = 100 * unit_item`, `USD = [currency]`) and 2-point affine probing (`x=10.0, 100.0`). Build `mapping_shapes.ttl` (including SHACL-SPARQL constraint enforcing `db:evidenceScore` and `db:attestationId` on `version > 1 && status == "ACTIVE"`) and `ShaclValidator` calling `pyshacl.validate(..., advanced=True)` over `mapping_record_to_rdf11_turtle()`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_ucum_shacl.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(validation): add UCUM dimensional analyzer and W3C SHACL validation gate"`

---

### Task 4: Cross-Signal Stream Monitor & Physical-Disruption Discriminator (R3)

**Files:**
- Create: `src/driftbridge/detection/__init__.py`
- Create: `src/driftbridge/detection/stream_monitor.py`
- Create: `src/driftbridge/detection/discriminator.py`
- Test: `tests/unit/test_drift_detection.py`

**Interfaces:**
- Consumes: `MappingRecord`, `SignalObservation`, `BaselineSnapshot`, `DriftClassification`, `ValueType`, `SafeTransformEvaluator`.
- Produces:
  - `DetectionResult(BaseModel)`: `classification: DriftClassification`, `mapping_id: str`, `reasons: list[str]`, `z_score: float`, `ratio_shift: float`, `cross_signal_divergence: float | None`, `deterministic_trigger: bool`, `recommended_scopes: list[str]`
  - `CrossSignalDriftDetector`:
    - `__init__(self, window_size: int = 20, z_threshold: float = 4.0, ratio_divergence_tol: float = 0.25, min_baseline_points: int = 8)`
    - `observe(self, mapping: MappingRecord, obs: SignalObservation) -> DetectionResult`
    - `get_baseline_snapshot(self, mapping_id: str) -> BaselineSnapshot | None`
    - `rebaseline(self, mapping_id: str, preserve_mapped_baseline: bool = True) -> None`

- [ ] **Step 1: Write failing tests in `tests/unit/test_drift_detection.py`**
  - `test_detects_shift_to_hour_capacity_drift_within_2_steps`: feeds 15 steady observations (`capacity=800`, `delivered_units=95`), then `capacity=100` with `delivered_units=95`; asserts `DRIFT_CONFIRMED`, `cross_signal_divergence > 0.5`, and `recommended_scopes` contains `"unit"`.
  - `test_physical_outage_does_not_trigger_semantic_drift` *(Review Focus #3a)*: feeds 15 steady observations (`capacity=800`, `delivered_units=95`), then drops BOTH `capacity=100` AND `delivered_units=11.875`; asserts `classification == DriftClassification.PHYSICAL_DISRUPTION`.
  - `test_seasonal_correlated_ramp_does_not_false_alarm`: feeds 15 steady points followed by +40% correlated ramp across `capacity`, `delivered_units`, and `power_kw`; asserts `HEALTHY` or `PHYSICAL_DISRUPTION`.
  - `test_deterministic_metadata_version_and_iri_collision_triggers_at_ttd_zero`: tests `source_model_version` bump (`1.0.0 -> 2.0.0`) and `context_iri` collision on string `ValueType.CATEGORICAL` observation; asserts `DRIFT_CONFIRMED`, `deterministic_trigger is True`, and categorical healthy observations never raise `TypeError`.
  - `test_sign_inversion_and_no_reference_signal_fail_closed` *(Review Focus #3b)*: feeds sign-inverted observations (`+50 -> -50` with positive reference, AND `-50 -> +50` testing negative baseline ratio `abs(r_base)` safety) plus an unreferenced 10× jump; asserts `DRIFT_CONFIRMED` (`"sign_convention"` in scopes) for sign flips and `SUSPECT` for unreferenced jump.
  - `test_rebaseline_after_promotion_prevents_re_quarantine_loop`: detects drift on `v1`, calls `rebaseline(mapping_id, preserve_mapped_baseline=True)`, feeds `v2` (`raw=100`, `transform="x"`, `delivered_units=95`), and asserts `HEALTHY`.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_drift_detection.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `stream_monitor.py` and `discriminator.py`**
  Implement per-mapping rolling baseline windows with zero-MAD floor (`max(1.4826 * mad, 0.01 * abs(median), 1e-6)`), `abs(r_base)` + zero-guarded cross-signal ratio divergence, categorical bypass for numeric stats, `get_baseline_snapshot()`, and `rebaseline(preserve_mapped_baseline=True)`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_drift_detection.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(detection): add cross-signal stream monitor and physical-fault discriminator"`

---

### Task 5: Staged Scoped A2A v1.2 Partial-Disclosure Negotiator & Privacy Budget (R4 Part 1)

**Files:**
- Create: `src/driftbridge/negotiation/__init__.py`
- Create: `src/driftbridge/negotiation/privacy_budget.py`
- Create: `src/driftbridge/negotiation/a2a_protocol.py`
- Create: `src/driftbridge/negotiation/responder.py`
- Test: `tests/unit/test_a2a_negotiation.py`

**Interfaces:**
- Consumes: `MappingRecord`, `pydantic`, `hmac`, `hashlib`, `fastapi`, `httpx`.
- Produces:
  - `ALLOWED_SCOPES`: `frozenset({"unit", "time_base", "boundary_definition", "sign_convention", "iri_canonical", "model_version", "aggregation_window"})`
  - `SCOPE_COSTS`: `dict[str, int]` (`boundary_definition: 2`, all others: `1`)
  - `PrivacyBudgetTracker`: `max_budget: int = 6`, `spent: int`, `remaining: int`, `consume(scopes: list[str]) -> int`, `ScopeViolationError`, `PrivacyBudgetExceededError`
  - `AgentCard(BaseModel)`: A2A v1.2 (`protocol_version="1.2"`, `agent_id`, `name`, `endpoint_url`, `skills`, `key_id`)
  - `SignedSemanticAttestation(BaseModel)` with `sign_attestation(...)` and `verify_attestation(att, secret) -> bool`
  - `PartnerSemanticResponder`: in-process responder + FastAPI router (`GET /.well-known/agent-card.json`, `POST /a2a` JSON-RPC 2.0 `driftbridge/semantic.query`) enforcing scope allow-list and optional server-side session budget
  - `A2ASemanticNegotiator`:
    - `discover_agent_card() -> AgentCard`
    - `query_semantics(iri: str, scopes: list[str], budget: PrivacyBudgetTracker, session_id: str | None = None) -> SignedSemanticAttestation`
    - `negotiate_staged(current: MappingRecord, initial_scopes: list[str], budget: PrivacyBudgetTracker, session_id: str | None = None) -> SignedSemanticAttestation` (Stage 1 cheap core scopes; Stage 2 `boundary_definition`/`aggregation_window` only if Stage 1 showed no change!)

- [ ] **Step 1: Write failing tests in `tests/unit/test_a2a_negotiation.py`**
  - `test_scoped_a2a_query_returns_valid_signed_attestation`: queries `["unit", "time_base"]` on `urn:supplier:capacity`, verifies `verify_attestation` is `True`, `budget.spent == 2`, and ONLY requested keys are disclosed.
  - `test_staged_negotiation_stops_early_on_unit_drift_and_escalates_scope_on_boundary_drift`: asserts S01-like unit shift stops at Stage 1 (`budget.spent == 2`), while S05-like boundary shift (unit unchanged) proceeds to Stage 2 and discovers `boundary_definition` (`budget.spent <= 4`).
  - `test_privacy_budget_blocks_overdisclosure` *(Review Focus #4a)*: asserts requesting `"full_ontology"` raises `ScopeViolationError` on both client and responder, and exceeding `max_budget=3` raises `PrivacyBudgetExceededError`.
  - `test_http_a2a_jsonrpc_and_agent_card_roundtrip`: mounts `PartnerSemanticResponder.create_router()` on FastAPI `TestClient`, fetches `/.well-known/agent-card.json` (`protocol_version == "1.2"`), and runs JSON-RPC 2.0 `driftbridge/semantic.query`.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_a2a_negotiation.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `privacy_budget.py`, `a2a_protocol.py`, and `responder.py`**
  Implement canonical JSON HMAC-SHA256 signing, client & responder scope/budget enforcement, A2A v1.2 Agent Card, JSON-RPC 2.0 transport (in-process + `httpx` HTTP), and `negotiate_staged()` returning a merged signed attestation when Stage 2 runs (each stage signed and re-signed or returning the latest full disclosed set from responder).

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_a2a_negotiation.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(negotiation): add staged A2A v1.2 partial-disclosure negotiator and privacy budget"`

---

### Task 6: Neuro-Symbolic Repair Proposer, `Safe_op` Shadow Replay, and Acceptance Gate (R4 Part 2)

**Files:**
- Create: `src/driftbridge/repair/__init__.py`
- Create: `src/driftbridge/repair/proposer.py`
- Create: `src/driftbridge/repair/shadow_replay.py`
- Create: `src/driftbridge/repair/acceptance_gate.py`
- Test: `tests/unit/test_repair_gate.py`

**Interfaces:**
- Consumes: `MappingRecord`, `SignalObservation`, `BaselineSnapshot`, `ValueType`, `ImpactLevel`, `EvidenceBundle`, `SignedSemanticAttestation`, `UcumValidator`, `UcumValidationMode`, `ShaclValidator`, `SafeTransformEvaluator`, `verify_attestation`.
- Produces:
  - `RepairCandidate(BaseModel)`: `mapping_id: str`, `proposed_record: MappingRecord`, `proposer_name: str`, `validation_mode: UcumValidationMode`, `rationale: str`, `attestation: SignedSemanticAttestation | None`
  - `RepairProposer(Protocol)`: `propose(current: MappingRecord, attestation: SignedSemanticAttestation, recent_observations: list[SignalObservation], baseline: BaselineSnapshot | None = None) -> RepairCandidate`
  - `NeuroSymbolicRepairProposer`: implements `RepairProposer` for exact unit/time-base/cost/version shifts (`EXACT`), sign inversions (`SIGN_FLIPPED`), boundary/aggregation shifts fitted via `baseline` (`DIMENSIONALITY_ONLY`), and categorical IRI collisions (`CATEGORICAL`).
  - `ShadowReplayResult(BaseModel)`: `safe: bool`, `plan_violations: int`, `mean_relative_error: float`, `max_relative_error: float`, `nrmse: float`, `details: str`
  - `ShadowReplayVerifier`: `verify(candidate: MappingRecord, recent_observations: list[SignalObservation], baseline: BaselineSnapshot | None = None, planner_fn: Callable[[float], float] | None = None) -> ShadowReplayResult`
  - `GateVerdict(StrEnum)`: `PROMOTE`, `ESCALATE_HUMAN`, `REJECT`
  - `RepairDecision(BaseModel)`: `verdict: GateVerdict`, `valid_sem: bool`, `safe_op: bool`, `evidence: EvidenceBundle`, `threshold_auto: float`, `threshold_min: float`, `shacl_result: ShaclValidationResult`, `ucum_result: UcumValidationResult`, `shadow_result: ShadowReplayResult`, `prospective_record: MappingRecord | None`, `reasons: list[str]`
  - `AcceptanceGate`: `evaluate(candidate: RepairCandidate, recent_observations: list[SignalObservation], partner_secret: str, baseline: BaselineSnapshot | None = None) -> RepairDecision`

- [ ] **Step 1: Write failing tests in `tests/unit/test_repair_gate.py`**
  - `test_gate_promotes_valid_attested_unit_and_sign_and_categorical_repairs`: tests S01 (`{units}/h -> {units}/h`, `x`), S09 (`net_inventory_delta`, `-x` with `allow_negative=True`), and S07 (`category` `CATEGORICAL` IRI repair); asserts `verdict == GateVerdict.PROMOTE`, `valid_sem is True`, `safe_op is True`, `evidence.composite_score >= 0.85`, and `prospective_record` passes `ShaclValidator`.
  - `test_gate_escalates_boundary_shift_and_high_impact_repairs`: tests S05 (`boundary_definition` changed → `DIMENSIONALITY_ONLY`, `s_unit_exact == 0.0`, `E <= 0.80`) and S10 (`HIGH` impact); asserts `verdict == GateVerdict.ESCALATE_HUMAN` (`valid_sem is True`, `safe_op is True`).
  - `test_gate_rejects_tampered_attestation` *(Review Focus #4b)*: mutates `attestation.disclosed_fields` after signing; asserts `verdict == GateVerdict.REJECT` and `"attestation"` in reasons.
  - `test_gate_rejects_ucum_incompatible_or_unsafe_shadow_replay`: feeds candidate with `transform_expr="x * 100.0"` violating scale-invariant shadow baseline; asserts `verdict == GateVerdict.REJECT`.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_repair_gate.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `proposer.py`, `shadow_replay.py`, and `acceptance_gate.py`**
  Implement exact order of operations in `AcceptanceGate`: (1) HMAC attestation verification, (2) AST + `UcumValidator` using `candidate.validation_mode`, (3) `ShadowReplayVerifier` using `baseline.ref_ratios` (respecting `allow_negative` and `ValueType.CATEGORICAL`), (4) composite evidence score `E = 0.45*s_attest + 0.35*s_residual + 0.20*s_unit_exact`, (5) build prospective `ACTIVE` record populated with `evidence_score=E` and `attestation_id`, validate via `ShaclValidator.validate_mapping()`, (6) issue `PROMOTE` / `ESCALATE_HUMAN` / `REJECT`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_repair_gate.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(repair): add neuro-symbolic proposer, shadow replay verifier, and acceptance gate"`

---

### Task 7: Industrial & Agent Protocol Adapters — Eclipse BaSyx AAS v3.1.2, NGSI-LD, and MCP Server

**Files:**
- Create: `src/driftbridge/adapters/__init__.py`
- Create: `src/driftbridge/adapters/aas_basyx.py`
- Create: `src/driftbridge/adapters/ngsi_ld.py`
- Create: `src/driftbridge/adapters/mcp_server.py`
- Test: `tests/unit/test_adapters.py`

**Interfaces:**
- Consumes: `basyx.aas.model`, `mcp.server.fastmcp`, `UnknownSemanticValue`, `SignalObservation`, `SidecarProtocol`.
- Produces:
  - `PropertySpec(BaseModel)`: `semantic_id: str`, `value: float | str`, `unit: str`
  - `BaSyxAASAdapter`:
    - `build_supplier_submodel(asset_id: str, properties: dict[str, PropertySpec], model_version: str) -> Submodel`
    - `extract_observation(submodel: Submodel, property_id_short: str, mapping_id: str, reference_signals: dict[str, float] | None = None) -> SignalObservation`
    - `apply_translation_to_submodel(target_submodel: Submodel, property_id_short: str, value: float | str | UnknownSemanticValue) -> Property` (uses `Qualifier(type_="https://w3id.org/driftbridge/vocab#SemanticStatus", value_type=datatypes.String, value="QUARANTINED_BOTTOM")` and `value=None` on `⊥`)
  - `NgsiLdAdapter`:
    - `expand_attribute_iri(entity: dict[str, Any], attribute: str) -> str`
    - `extract_observation(entity: dict[str, Any], attribute: str, mapping_id: str, reference_signals: dict[str, float] | None = None) -> SignalObservation`
    - `wrap_translated_entity(entity_id: str, attribute: str, value: float | str | UnknownSemanticValue) -> dict[str, Any]`
  - `create_mcp_server(sidecar: SidecarProtocol) -> FastMCP`: registers all 7 tools (`translate_signal`, `get_mapping_status`, `list_quarantined_mappings`, `inspect_provenance`, `request_repair`, `approve_pending_repair`, `reject_pending_repair`) and 2 resources (`driftbridge://registry/mappings`, `driftbridge://provenance/{mapping_id}`).

- [ ] **Step 1: Write failing tests in `tests/unit/test_adapters.py`**
  - `test_basyx_aas_roundtrip_and_quarantine_qualifier`: builds a real `basyx.aas.model.Submodel` (`capacity=800.0`, `model_version="1.0.0"`), extracts `SignalObservation`, writes a healthy float (`100.0`), then writes `UnknownSemanticValue` (`⊥`) and asserts `prop.value is None` and `SemanticStatus == "QUARANTINED_BOTTOM"` qualifier exists.
  - `test_ngsi_ld_detects_iri_context_collision` *(Review Focus #5a)*: builds two NGSI-LD entities with identical key `"category"` and string value `"CNC_MILLING"` under conflicting `@context` URIs; asserts `expand_attribute_iri` resolves distinct canonical IRIs, healthy wrap preserves `"CNC_MILLING"`, and quarantined wrap emits `@type: https://w3id.org/driftbridge/vocab#UnknownSemanticValue`.
  - `test_mcp_server_exposes_all_7_tools_and_handles_quarantine`: creates `FastMCP` server bound to a stub conforming to `SidecarProtocol`, verifies all 7 tool names & 2 resource URIs are registered, and verifies quarantined tool output returns `"is_quarantined": True` with `"symbol": "⊥"`.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_adapters.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `aas_basyx.py`, `ngsi_ld.py`, and `mcp_server.py`**
  Use real `basyx.aas.model` v3.1.2 classes (`Submodel`, `AdministrativeInformation(version=model_version)`, `Property`, `Qualifier(type_=..., value_type=datatypes.String, ...)`, `ExternalReference`, `Key(type_=KeyTypes.GLOBAL_REFERENCE, ...)`, picking `datatypes.String` vs `datatypes.Double`), JSON-LD `@context` expansion in `ngsi_ld.py`, and `mcp.server.fastmcp.FastMCP` in `mcp_server.py`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_adapters.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(adapters): add BaSyx AAS v3.1.2, NGSI-LD, and MCP FastMCP adapters"`

---

### Task 8: R5 Adaptive Learner Protection Adapter (`MappingHealth` & RL Wrapper)

**Files:**
- Create: `src/driftbridge/adapters/rl_protection.py`
- Test: `tests/unit/test_rl_protection.py`

**Interfaces:**
- Consumes: `MappingStatus`, `UnknownSemanticValue`, `is_unknown`, `numpy`.
- Produces:
  - `MappingHealthState(StrEnum)`: `HEALTHY`, `SUSPECT`, `QUARANTINED`, `RECOVERING`
  - `MappingHealthChannel`: `__init__(self, recovery_cooldown_steps: int = 0)`, `update_status(mapping_id: str, status: MappingStatus) -> None`, `get_health(mapping_id: str) -> MappingHealthState`, `is_update_allowed(mapping_ids: Sequence[str]) -> bool`, `feature_mask(mapping_ids: Sequence[str]) -> np.ndarray`, `quarantined_features(mapping_ids: Sequence[str]) -> list[str]`
  - `PolicyUpdateGate`: `should_update(health_channel: MappingHealthChannel, mapping_ids: Sequence[str], observation_values: Sequence[float | str | UnknownSemanticValue]) -> bool`, tracks `blocked_updates: int` and `allowed_updates: int`
  - `DriftProtectedEnvWrapper`: Gymnasium-compatible `reset()` / `step(action)` wrapper injecting `info["mapping_health"]`, `info["update_allowed"]`, `info["feature_mask"]`, and `info["quarantined_features"]`, replacing `⊥` entries with safe masked observation slots while freezing policy updates.

- [ ] **Step 1: Write failing tests in `tests/unit/test_rl_protection.py`**
  - `test_rl_wrapper_freezes_updates_during_quarantine` *(Review Focus #5b)*: runs a contextual linear learner for 60 steps with `QUARANTINED` window at steps `20..30` inclusive (11 steps, default `recovery_cooldown_steps=0`); asserts `PolicyUpdateGate.blocked_updates == 11`, learner weights remain bitwise identical across steps `20..30`, both `info["feature_mask"]` and `info["quarantined_features"]` are populated, and final policy error vs. oracle is strictly lower than an unprotected learner.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/unit/test_rl_protection.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `rl_protection.py`**
  Implement `MappingHealthChannel` (`recovery_cooldown_steps=0` default), `PolicyUpdateGate`, and `DriftProtectedEnvWrapper`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/unit/test_rl_protection.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(rl): add R5 MappingHealth channel and PolicyUpdateGate protection wrapper"`

---

### Task 9: Unified `DriftBridgeSidecar` Runtime, FastAPI HTTP Server, and Typer CLI

**Files:**
- Create: `src/driftbridge/runtime/__init__.py`
- Create: `src/driftbridge/runtime/sidecar.py`
- Create: `src/driftbridge/runtime/api.py`
- Create: `src/driftbridge/cli.py`
- Test: `tests/integration/test_sidecar_e2e.py`, `tests/integration/test_cli_and_api.py`

**Interfaces:**
- Consumes: `OxigraphMappingRegistry`, `CrossSignalDriftDetector`, `A2ASemanticNegotiator`, `PrivacyBudgetTracker`, `NeuroSymbolicRepairProposer`, `AcceptanceGate`, `MappingHealthChannel`, `ProvenanceLogger`, `UnknownSemanticValue`, `SidecarProtocol`.
- Produces:
  - `TranslationResponse(BaseModel)`: `mapping_id: str`, `mapping_version: int`, `status: MappingStatus`, `value: float | str | None`, `quarantined: bool`, `sentinel_json_ld: dict[str, Any] | None`, `detection: DetectionResult`, `repair_decision: RepairDecision | None`, `disclosure_units_used: int`, `provenance_envelope: EcosystemEnvelope`
  - `DriftBridgeSidecar` (implements `SidecarProtocol`):
    - `__init__(self, registry: OxigraphMappingRegistry | None = None, detector: CrossSignalDriftDetector | None = None, negotiator: A2ASemanticNegotiator | None = None, proposer: RepairProposer | None = None, acceptance_gate: AcceptanceGate | None = None, partner_secret: str = "driftbridge-shared-secret", max_privacy_budget: int = 6)`
    - `register_mapping(record: MappingRecord, actor: str = "system") -> MappingRecord`
    - `process_observation(obs: SignalObservation, auto_repair: bool = True, budget: PrivacyBudgetTracker | None = None) -> TranslationResponse`
    - `request_repair(mapping_id: str, budget: PrivacyBudgetTracker | None = None) -> RepairDecision`
    - `approve_repair(mapping_id: str, steward: str) -> MappingRecord`
    - `reject_repair(mapping_id: str, steward: str, reason: str) -> MappingRecord`
    - `get_mapping_status(mapping_id: str) -> MappingRecord | None`
    - `list_mappings(status: MappingStatus | None = None) -> list[MappingRecord]`
    - `list_quarantined_mappings() -> list[MappingRecord]`
    - `inspect_provenance(mapping_id: str) -> list[ProvenanceRecord]`
    - `get_health_channel() -> MappingHealthChannel`
  - `create_sidecar_app(sidecar: DriftBridgeSidecar) -> FastAPI`: `GET /health`, `GET /mappings`, `POST /mappings`, `POST /translate`, `GET /quarantined`, `POST /repairs/{mapping_id}/request`, `POST /repairs/{mapping_id}/approve`, `POST /repairs/{mapping_id}/reject`, `GET /provenance/{mapping_id}`
  - Typer CLI (`driftbridge`): `driftbridge bench run`, `driftbridge sidecar serve`, `driftbridge validate`, `driftbridge demo`.

- [ ] **Step 1: Write failing integration tests**
  In `tests/integration/test_sidecar_e2e.py`:
  - `test_end_to_end_shift_to_hour_detect_quarantine_negotiate_repair`: runs full R1–R5 cycle on Supplier `capacity` (`800/8h → 100/h`), verifies `⊥` emission on drift step `t`, `disclosure_units_used == 2` (`<= 3`), SHACL+UCUM+Shadow promotion `v1 -> v2`, detector re-baseline, and restored `100.0` hourly translation on step `t + 1`.
  - `test_end_to_end_high_impact_escalation_and_steward_approval`: runs `HIGH`-impact drift, verifies `PENDING_APPROVAL` emits `⊥` until `approve_repair("steward-alice")` promotes `v2` and restores clean translation.
  - `test_end_to_end_physical_outage_stays_active_without_quarantine`: runs 87.5% correlated drop on `capacity` + `delivered_units`, verifies `status == ACTIVE`, `quarantined is False`, `health_channel.get_health() == HEALTHY`.
  In `tests/integration/test_cli_and_api.py`:
  - `test_fastapi_sidecar_endpoints`: exercises `/health`, `/mappings`, `/translate`, `/quarantined`, `/provenance/{id}` via `TestClient`.

- [ ] **Step 2: Run tests to verify failure**
  Run: `pytest tests/integration/test_sidecar_e2e.py tests/integration/test_cli_and_api.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `sidecar.py`, `api.py`, and `cli.py`**
  Wire R1–R5 cleanly inside `DriftBridgeSidecar`, enforce fail-closed `⊥` on detection step `t` before promoting `v{N+1}` for `t + 1`, call `detector.rebaseline(..., preserve_mapped_baseline=True)` on promotion/approval, keep `ACTIVE` untouched on `PHYSICAL_DISRUPTION`, and expose REST API + Typer CLI.

- [ ] **Step 4: Run tests to verify pass and commit**
  Run: `pytest tests/integration/test_sidecar_e2e.py tests/integration/test_cli_and_api.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(runtime): add unified DriftBridgeSidecar orchestrator, FastAPI API, and CLI"`

---

### Task 10: `DriftBench-L5` 14-Scenario Benchmark Harness, Baselines & Leaderboard (R6)

**Files:**
- Create: `src/driftbridge/benchmark/__init__.py`
- Create: `src/driftbridge/benchmark/federation.py`
- Create: `src/driftbridge/benchmark/scenarios.py`
- Create: `src/driftbridge/benchmark/baselines.py`
- Create: `src/driftbridge/benchmark/metrics.py`
- Create: `src/driftbridge/benchmark/runner.py`
- Test: `tests/integration/test_driftbench_l5.py`

**Interfaces:**
- Consumes: `DriftBridgeSidecar`, `PartnerSemanticResponder`, `BaSyxAASAdapter`, `NgsiLdAdapter`, `DriftProtectedEnvWrapper`, `PolicyUpdateGate`.
- Produces:
  - `DriftScenario(BaseModel)`: all 14 deterministic scenarios (`S01`–`S14`, 12 drift + 2 physical negative controls, `drift_step=40`, `total_steps=120`, `steward_review_delay_steps=3`, reproducible seed)
  - `ScenarioMetrics(BaseModel)`: `scenario_id`, `strategy`, `is_negative_control`, `ttd_steps: int | None`, `ttr_steps: int | None`, `corrupted_plans: int`, `total_post_drift_steps: int`, `false_alarm: bool`, `disclosure_units: int`, `rl_policy_error: float`, `quarantined_steps: int`
  - `StrategySummary(BaseModel)` & `LeaderboardReport(BaseModel)`
  - `DriftBenchRunner`: `run_all(strategies: list[str] | None = None) -> LeaderboardReport`, `render_markdown(report: LeaderboardReport) -> str`, `render_rich_table(report: LeaderboardReport) -> Table`

- [ ] **Step 1: Write failing tests in `tests/integration/test_driftbench_l5.py`**
  - `test_driftbench_has_14_scenarios_including_2_negative_controls`: verifies `len(ALL_SCENARIOS) == 14`, 12 drift scenarios and 2 physical negative controls (`S13`, `S14`).
  - `test_driftbridge_beats_static_and_unconstrained_baselines`: runs full 14-scenario × 3-baseline benchmark and asserts:
    - `driftbridge_neuro_symbolic` has `corrupted_plans == 0` (or strictly fewer than `static_mapping` by >90%) across all 12 drift scenarios
    - `driftbridge_neuro_symbolic` repairs all 12 drift scenarios (`ttr_steps is not None` for S01–S12, including S05/S10/S11/S12 via simulated steward approval)
    - `driftbridge_neuro_symbolic` has `false_alarm_rate == 0.0` on `S13` and `S14`, whereas `unconstrained_llm_repair` triggers false alarms on physical disruption
    - `driftbridge_neuro_symbolic` keeps `disclosure_units <= 6` on every scenario including compound `S12`
    - `driftbridge_neuro_symbolic` has lower mean `rl_policy_error` than `static_mapping`
  - `test_cli_bench_run_exports_json_and_markdown`: invokes `driftbridge bench run --json-out ... --md-out ...` via `CliRunner` and verifies non-empty artifacts.

- [ ] **Step 2: Run test to verify failure**
  Run: `pytest tests/integration/test_driftbench_l5.py -v`
  Expected: FAIL.

- [ ] **Step 3: Implement `federation.py`, `scenarios.py`, `baselines.py`, `metrics.py`, and `runner.py`**
  Implement all 14 scenarios from `architecture_spec.md` §5.10 with seeded simulation, real `BaSyxAASAdapter` (S08) & `NgsiLdAdapter` (S07) encoding, uniform normalized corrupted-plan scoring, simulated steward approval (`steward_review_delay_steps=3`), compound S12 metric aggregation (`max` TTD/TTR, `sum` corrupted plans & shared budget `<= 6`), contextual RL policy tracker, and all 3 baseline runners. Wire `driftbridge bench run` and `driftbridge demo` in `cli.py`.

- [ ] **Step 4: Run test to verify pass and commit**
  Run: `pytest tests/integration/test_driftbench_l5.py -v`
  Expected: PASS.
  Commit: `git commit -m "feat(benchmark): implement DriftBench-L5 14-scenario federation harness and leaderboard"`

---

### Task 11: Docker Compose Multi-Company Federation, CI, README, Verification & GitHub Push

**Files:**
- Create: `docker/Dockerfile`
- Create: `docker/docker-compose.yml`
- Create: `docker/supplier_app.py`
- Create: `docker/assembler_app.py`
- Create: `.github/workflows/ci.yml`
- Create: `README.md`

**Interfaces:**
- Consumes: `DriftBridgeSidecar`, `create_sidecar_app`, `PartnerSemanticResponder`, `BaSyxAASAdapter`, `NgsiLdAdapter`, `DriftBenchRunner`.
- Produces:
  - 3-container `docker/docker-compose.yml` (`supplier-aas:8001`, `driftbridge-sidecar:8000`, `assembler-scheduler:8002`) with live `POST /inject-drift` endpoint and healthchecks.
  - GitHub Actions CI running `ruff check`, `pytest`, and `driftbridge bench run`.
  - Complete `README.md` with architecture diagram, quickstart, reproduced `DriftBench-L5` leaderboard table, and Docker Compose walkthrough.

- [ ] **Step 1: Write Docker federation services, Compose file, CI workflow, and `README.md`**
  Implement `docker/supplier_app.py`, `docker/assembler_app.py`, `docker/Dockerfile`, `docker/docker-compose.yml`, `.github/workflows/ci.yml`, and `README.md`.

- [ ] **Step 2: Validate Docker Compose syntax & run full verification suite**
  Run:
  - `ruff check src tests docker`
  - `pytest -v`
  - `driftbridge bench run --md-out results/leaderboard.md --json-out results/leaderboard.json`
  - `docker compose -f docker/docker-compose.yml config`
  Expected: Zero lint errors, 100% test pass, verified leaderboard metrics, valid Compose config.

- [ ] **Step 3: Create private GitHub repository `BBahtiri/driftbridge` and push**
  Create the private repository (`BBahtiri/driftbridge`) via `create_github_repository` (creating an Antigravity project first if needed), push `main`, and verify remote commit visibility.

---

## Execution Handoff

Please review [architecture_spec.md](file:///home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/e27bec11-040a-4dba-8fc0-414bf5213701/architecture_spec.md) and this plan. Which Superpowers execution approach would you prefer?

- **Subagent-driven (`superpowers:subagent-driven-development`)** — A fresh subagent implements each task with TDD and a fresh reviewer checks spec compliance and code quality before the next task starts, then a whole-branch review at the end. Most thorough; costs a fresh context per task and per review.
- **Native (`superpowers:executing-plans`)** — I implement every task myself in this session with strict TDD and frequent commits, then one fresh reviewer checks the whole branch at the end. Fastest and most cohesive across tightly coupled Python/RDF/SHACL interfaces.

**Recommendation:** **Native (`executing-plans`)** with an independent end-of-branch reviewer, because Tasks 1–10 share tightly coupled Pydantic, Oxigraph RDF 1.2, SHACL, and A2A interfaces across one greenfield codebase and executing inline avoids redundant context loading while keeping strict Red-Green-Commit TDD and a full independent review before pushing to `BBahtiri/driftbridge`.
