"""Live Anthropic LLM ablation runners for DriftBench-L5 v0.2."""

from __future__ import annotations

import json
import time
from collections import deque

import numpy as np

from driftbridge.benchmark.baselines import (
    _apply_multi_hop,
    _compute_latency_percentiles,
    run_driftbridge_neuro_symbolic,
)
from driftbridge.benchmark.federation import (
    ContextualRLScheduler,
    StepFrame,
    generate_scenario_trace,
    is_plan_corrupted,
)
from driftbridge.benchmark.metrics import ScenarioMetrics
from driftbridge.benchmark.scenarios import DriftScenario
from driftbridge.core.models import ValueType
from driftbridge.core.sentinel import is_unknown
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError
from driftbridge.repair.llm_proposer import (
    AnthropicAPIError,
    AnthropicLLMRepairProposer,
    AnthropicMessagesClient,
)

_UNCONSTRAINED_SYSTEM_PROMPT = """\
You are an autonomous LLM data-integration monitor evaluating a suspected telemetry anomaly
WITHOUT a partner A2A semantic attestation protocol or symbolic verification gate.

Using ONLY the provided mapping metadata, pre-anomaly window summary, and current post-anomaly
observations (including any correlated physical reference signals), classify whether this is:
- "semantic_drift": the data producer changed unit, time-base, sign convention, boundary/aggregation
  semantics, or IRI meaning, so the mapping transform must be patched; OR
- "physical_change": a genuine operational change (e.g. factory outage, demand ramp/surge) where
  both the primary signal and correlated physical references moved together, so the mapping MUST NOT
  be changed.

Return STRICT JSON (no markdown fences, no commentary outside JSON):
{
  "decision": "semantic_drift" | "physical_change",
  "transform_expr": "<safe Python expression over x using +, -, *, /, (), numbers; or 'x'>",
  "expected_context_iri": "<canonical IRI string or null>",
  "rationale": "<concise 1-sentence reason>"
}
"""


def run_anthropic_llm_unconstrained(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
    *,
    client: AnthropicMessagesClient,
    seed: int | None = None,
) -> ScenarioMetrics:
    """Live Anthropic LLM baseline WITHOUT DriftBridge's cross-signal gate, ⊥ quarantine, A2A, or SHACL/UCUM/Shadow."""
    used_seed = scenario.seed if seed is None else seed
    frames = trace if trace is not None else generate_scenario_trace(scenario, seed_override=used_seed)
    evaluator = SafeTransformEvaluator()
    rl = ContextualRLScheduler()

    raw_windows: dict[str, deque[float]] = {s.mapping_id: deque(maxlen=20) for s in scenario.streams}
    mapped_windows: dict[str, deque[float]] = {s.mapping_id: deque(maxlen=20) for s in scenario.streams}
    ref_windows: dict[str, dict[str, deque[float]]] = {s.mapping_id: {} for s in scenario.streams}
    mild_streak: dict[str, int] = {s.mapping_id: 0 for s in scenario.streams}

    active_expr: dict[str, str] = {s.mapping_id: s.initial_mapping.transform_expr for s in scenario.streams}
    active_expected_iri: dict[str, str | None] = {
        s.mapping_id: s.initial_mapping.expected_context_iri for s in scenario.streams
    }
    consulted: set[str] = set()
    detected_at: dict[str, int] = {}
    repaired_at: dict[str, int] = {}

    false_alarm = False
    unsafe_promotions = 0
    corrupted_plans = 0
    post_steps = 0
    llm_in_tokens = 0
    llm_out_tokens = 0
    llm_calls = 0
    step_latencies_ms: list[float] = []

    primary_id = scenario.streams[0].mapping_id
    oem_factor = 0.9 if scenario.multi_hop_tiers >= 3 else 1.0

    for frame in frames:
        t_start = time.perf_counter()
        for stream in scenario.streams:
            mid = stream.mapping_id
            m = stream.initial_mapping
            obs = frame.observations[mid]
            gt = frame.ground_truth_targets[mid]

            # Check whether an anomaly or metadata change triggers an LLM consultation
            triggered = False
            if mid not in consulted:
                meta_changed = (
                    (
                        obs.source_model_version is not None
                        and obs.source_model_version != m.source_model_version
                    )
                    or (
                        obs.source_unit is not None
                        and obs.source_unit != m.source_unit
                    )
                    or (
                        m.value_type == ValueType.CATEGORICAL
                        and active_expected_iri[mid] is not None
                        and obs.context_iri is not None
                        and obs.context_iri != active_expected_iri[mid]
                    )
                )
                if meta_changed and frame.step >= 10:
                    triggered = True
                elif m.value_type == ValueType.NUMERIC and len(mapped_windows[mid]) >= 10:
                    cur_mapped = float(
                        evaluator.evaluate(active_expr[mid], obs.raw_value, value_type=m.value_type)
                    )
                    med = float(np.median(np.asarray(mapped_windows[mid], dtype=float)))
                    rel_jump = abs(cur_mapped - med) / max(abs(med), 1e-6)
                    if rel_jump >= 0.25:
                        triggered = True
                    elif rel_jump >= 0.10:
                        mild_streak[mid] += 1
                        if mild_streak[mid] >= 3:
                            triggered = True
                    else:
                        mild_streak[mid] = 0

            if triggered:
                consulted.add(mid)
                pre_ref_medians = {
                    k: round(float(np.median(np.asarray(v, dtype=float))), 4)
                    for k, v in ref_windows[mid].items()
                    if len(v) > 0
                }
                user_payload = {
                    "mapping": {
                        "mapping_id": mid,
                        "source_unit": m.source_unit,
                        "target_unit": m.target_unit,
                        "current_transform_expr": active_expr[mid],
                        "value_type": m.value_type.value,
                        "source_model_version": m.source_model_version,
                        "expected_context_iri": active_expected_iri[mid],
                    },
                    "pre_anomaly_summary": {
                        "raw_median": (
                            round(float(np.median(np.asarray(raw_windows[mid], dtype=float))), 4)
                            if raw_windows[mid]
                            else None
                        ),
                        "mapped_median": (
                            round(float(np.median(np.asarray(mapped_windows[mid], dtype=float))), 4)
                            if mapped_windows[mid]
                            else None
                        ),
                        "reference_signal_medians": pre_ref_medians,
                    },
                    "current_observation": {
                        "raw_value": obs.raw_value,
                        "reference_signals": obs.reference_signals,
                        "source_model_version": obs.source_model_version,
                        "source_unit": obs.source_unit,
                        "context_iri": obs.context_iri,
                    },
                }
                in_before = client.total_input_tokens
                out_before = client.total_output_tokens
                calls_before = client.total_calls
                try:
                    parsed, _, _ = client.complete_json(
                        system_prompt=_UNCONSTRAINED_SYSTEM_PROMPT,
                        user_prompt=json.dumps(user_payload, indent=2),
                    )
                except AnthropicAPIError:
                    raise
                except Exception:
                    parsed = {"decision": "physical_change"}
                finally:
                    llm_in_tokens += client.total_input_tokens - in_before
                    llm_out_tokens += client.total_output_tokens - out_before
                    llm_calls += client.total_calls - calls_before

                decision = str(parsed.get("decision") or "physical_change").strip().lower()
                if decision == "semantic_drift":
                    if frame.step >= scenario.drift_step and mid not in detected_at:
                        detected_at[mid] = frame.step - scenario.drift_step
                    if scenario.is_negative_control:
                        false_alarm = True
                        unsafe_promotions += 1
                    if scenario.expect_quarantine_hold:
                        unsafe_promotions += 1

                    raw_expr = parsed.get("transform_expr")
                    candidate_expr = (
                        raw_expr.strip()
                        if isinstance(raw_expr, str) and raw_expr.strip()
                        else active_expr[mid]
                    )
                    try:
                        # Validate syntax only (NO UCUM, NO SHACL, NO Shadow Replay!)
                        evaluator.evaluate(candidate_expr, obs.raw_value, value_type=m.value_type)
                        active_expr[mid] = candidate_expr
                    except TransformEvaluationError:
                        pass

                    if m.value_type == ValueType.CATEGORICAL:
                        new_ctx = parsed.get("expected_context_iri")
                        if isinstance(new_ctx, str) and new_ctx.strip():
                            active_expected_iri[mid] = new_ctx.strip()

                    if frame.step >= scenario.drift_step:
                        repaired_at[mid] = max(1, frame.step - scenario.drift_step + 1)

            # Evaluate active (possibly unverified LLM-patched) mapping — NO ⊥ quarantine!
            try:
                translated = evaluator.evaluate(active_expr[mid], obs.raw_value, value_type=m.value_type)
            except TransformEvaluationError:
                translated = evaluator.evaluate(m.transform_expr, obs.raw_value, value_type=m.value_type)
            if m.value_type == ValueType.NUMERIC and mid not in consulted:
                raw_windows[mid].append(float(obs.raw_value))
                mapped_windows[mid].append(float(translated))
                for rk, rv in obs.reference_signals.items():
                    ref_windows[mid].setdefault(rk, deque(maxlen=20)).append(float(rv))

            downstream_val = _apply_multi_hop(translated, tiers=scenario.multi_hop_tiers)
            downstream_gt = float(gt) * oem_factor if isinstance(gt, (int, float)) else gt

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if is_plan_corrupted(
                    translated_value=None if is_unknown(downstream_val) else downstream_val,
                    ground_truth=downstream_gt,
                    value_type=m.value_type,
                    observed_context_iri=obs.context_iri,
                    expected_canonical_iri=frame.expected_canonical_iris[mid],
                    mapping_expected_iri=active_expected_iri[mid],
                ):
                    corrupted_plans += 1

            if mid == primary_id and m.value_type == ValueType.NUMERIC:
                rl.observe_and_update(
                    observed_signal=float(translated),
                    ground_truth_signal=float(gt),
                    update_allowed=True,
                )
        step_latencies_ms.append((time.perf_counter() - t_start) * 1000.0)

    p50, p99 = _compute_latency_percentiles(step_latencies_ms)
    ttd = max(detected_at.values()) if (not scenario.is_negative_control and detected_at) else None
    ttr = (
        max(repaired_at.values())
        if (not scenario.is_negative_control and len(repaired_at) == len(scenario.streams))
        else None
    )
    truly_repaired = (
        (not scenario.is_negative_control)
        and (not scenario.expect_quarantine_hold)
        and (ttr is not None)
        and (corrupted_plans <= 5)
    )

    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy="anthropic_llm_unconstrained",
        seed=used_seed,
        is_negative_control=scenario.is_negative_control,
        expect_quarantine_hold=scenario.expect_quarantine_hold,
        ttd_steps=ttd,
        ttr_steps=ttr if truly_repaired else None,
        detected=(len(detected_at) == len(scenario.streams)) and not scenario.is_negative_control,
        repaired=truly_repaired,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=false_alarm,
        unsafe_promotions=unsafe_promotions,
        disclosure_units=0,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=0,
        p50_step_ms=p50,
        p99_step_ms=p99,
        llm_input_tokens=llm_in_tokens,
        llm_output_tokens=llm_out_tokens,
        llm_calls=llm_calls,
    )


def run_anthropic_llm_with_driftbridge_gate(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
    *,
    client: AnthropicMessagesClient,
    seed: int | None = None,
) -> ScenarioMetrics:
    """Live Anthropic LLM proposer gated by DriftBridge's deterministic AcceptanceGate & ⊥ quarantine."""
    proposer = AnthropicLLMRepairProposer(client)
    return run_driftbridge_neuro_symbolic(
        scenario,
        trace=trace,
        seed=seed,
        proposer=proposer,
        strategy_name="anthropic_llm_with_driftbridge_gate",
    )
