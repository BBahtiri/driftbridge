"""Three comparative baseline runners for DriftBench-L5 (static, unconstrained LLM, DriftBridge)."""

from __future__ import annotations

from collections import deque

import numpy as np

from driftbridge.adapters.rl_protection import PolicyUpdateGate
from driftbridge.benchmark.federation import (
    ContextualRLScheduler,
    StepFrame,
    generate_scenario_trace,
    is_plan_corrupted,
)
from driftbridge.benchmark.metrics import ScenarioMetrics
from driftbridge.benchmark.scenarios import DriftScenario
from driftbridge.core.models import MappingStatus, ValueType
from driftbridge.core.sentinel import UnknownSemanticValue
from driftbridge.core.transforms import SafeTransformEvaluator
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.privacy_budget import PrivacyBudgetTracker
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar

_BENCH_SECRET = "driftbench-l5-secret"


def run_static_mapping(scenario: DriftScenario, trace: list[StepFrame] | None = None) -> ScenarioMetrics:
    """LCIM L3/L4 baseline: fixed design-time mapping with zero runtime drift detection or repair."""
    frames = trace if trace is not None else generate_scenario_trace(scenario)
    evaluator = SafeTransformEvaluator()
    rl = ContextualRLScheduler()

    corrupted_plans = 0
    post_steps = 0
    primary_id = scenario.streams[0].mapping_id

    for frame in frames:
        for stream in scenario.streams:
            m = stream.initial_mapping
            obs = frame.observations[stream.mapping_id]
            gt = frame.ground_truth_targets[stream.mapping_id]
            translated = evaluator.evaluate(m.transform_expr, obs.raw_value, value_type=m.value_type)

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if is_plan_corrupted(
                    translated_value=translated,
                    ground_truth=gt,
                    value_type=m.value_type,
                    observed_context_iri=obs.context_iri,
                    expected_canonical_iri=frame.expected_canonical_iris[stream.mapping_id],
                    mapping_expected_iri=m.expected_context_iri,
                ):
                    corrupted_plans += 1

            if stream.mapping_id == primary_id and m.value_type == ValueType.NUMERIC:
                rl.observe_and_update(
                    observed_signal=float(translated),
                    ground_truth_signal=float(gt),
                    update_allowed=True,
                )

    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy="static_mapping",
        is_negative_control=scenario.is_negative_control,
        ttd_steps=None,
        ttr_steps=None,
        detected=False,
        repaired=False,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=False,
        disclosure_units=0,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=0,
    )


def run_unconstrained_llm_repair(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
) -> ScenarioMetrics:
    """Naive auto-repair baseline: univariate shift detection + ratio patching without symbolic/A2A/cross-signal gates."""
    frames = trace if trace is not None else generate_scenario_trace(scenario)
    evaluator = SafeTransformEvaluator()
    rl = ContextualRLScheduler()

    windows: dict[str, deque[float]] = {s.mapping_id: deque(maxlen=20) for s in scenario.streams}
    scale_patch: dict[str, float] = {s.mapping_id: 1.0 for s in scenario.streams}
    detected_at: dict[str, int] = {}
    repaired_at: dict[str, int] = {}
    false_alarm = False
    corrupted_plans = 0
    post_steps = 0
    primary_id = scenario.streams[0].mapping_id

    for frame in frames:
        for stream in scenario.streams:
            mid = stream.mapping_id
            m = stream.initial_mapping
            obs = frame.observations[mid]
            gt = frame.ground_truth_targets[mid]
            base_val = evaluator.evaluate(m.transform_expr, obs.raw_value, value_type=m.value_type)

            if m.value_type == ValueType.CATEGORICAL:
                # Univariate numeric detector is blind to NGSI-LD @context IRI collisions (S07)
                if frame.step >= scenario.drift_step:
                    post_steps += 1
                    if is_plan_corrupted(
                        translated_value=base_val,
                        ground_truth=gt,
                        value_type=m.value_type,
                        observed_context_iri=obs.context_iri,
                        expected_canonical_iri=frame.expected_canonical_iris[mid],
                        mapping_expected_iri=m.expected_context_iri,
                    ):
                        corrupted_plans += 1
                continue

            mapped_val = float(base_val) * scale_patch[mid]
            buf = windows[mid]

            # Naive univariate step detector (no cross-signal check, no quarantine ⊥, no SHACL/UCUM/A2A)
            if len(buf) >= 10 and mid not in repaired_at:
                med = float(np.median(np.asarray(buf, dtype=float)))
                rel_jump = abs(mapped_val - med) / max(abs(med), 1e-6)
                if rel_jump >= 0.15:
                    if mid not in detected_at and frame.step >= scenario.drift_step:
                        detected_at[mid] = frame.step - scenario.drift_step
                    if scenario.is_negative_control:
                        false_alarm = True
                    # Executes corrupted step first, then blindly guesses multiplicative patch for next step
                    if abs(float(base_val)) > 1e-6:
                        scale_patch[mid] = med / float(base_val)
                        repaired_at[mid] = max(1, frame.step - scenario.drift_step + 1)
                else:
                    buf.append(mapped_val)
            elif len(buf) < 10:
                buf.append(mapped_val)

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if is_plan_corrupted(
                    translated_value=mapped_val,
                    ground_truth=gt,
                    value_type=m.value_type,
                ):
                    corrupted_plans += 1

            if mid == primary_id:
                rl.observe_and_update(
                    observed_signal=mapped_val,
                    ground_truth_signal=float(gt),
                    update_allowed=True,
                )

    ttd = max(detected_at.values()) if (not scenario.is_negative_control and detected_at) else None
    ttr = (
        max(repaired_at.values())
        if (not scenario.is_negative_control and len(repaired_at) == len(scenario.streams))
        else None
    )
    # Naive unconstrained repair only truly recovers if post-repair plans aren't still corrupted
    truly_repaired = (not scenario.is_negative_control) and (ttr is not None) and (corrupted_plans <= 5)

    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy="unconstrained_llm_repair",
        is_negative_control=scenario.is_negative_control,
        ttd_steps=ttd,
        ttr_steps=ttr if truly_repaired else None,
        detected=bool(detected_at) and not scenario.is_negative_control,
        repaired=truly_repaired,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=false_alarm,
        disclosure_units=0,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=0,
    )


def run_driftbridge_neuro_symbolic(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
) -> ScenarioMetrics:
    """Full LCIM Level 5 DriftBridge runtime (R1-R5) with shared PrivacyBudgetTracker and steward queue."""
    frames = trace if trace is not None else generate_scenario_trace(scenario)

    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-benchmark",
        name="Benchmark Supplier A2A Responder",
        signing_secret=_BENCH_SECRET,
        max_session_budget=6,
    )
    for stream in scenario.streams:
        responder.register_field_semantics(
            iri=stream.initial_mapping.source_iri,
            model_version=stream.initial_mapping.source_model_version,
            metadata=dict(stream.pre_partner_metadata),
        )

    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=_BENCH_SECRET,
        max_privacy_budget=6,
    )
    for stream in scenario.streams:
        sidecar.register_mapping(stream.initial_mapping, actor="benchmark-setup")

    shared_incident_budget = PrivacyBudgetTracker(max_budget=6)
    rl = ContextualRLScheduler()
    policy_gate = PolicyUpdateGate()

    detected_at: dict[str, int] = {}
    repaired_at: dict[str, int] = {}
    pending_since: dict[str, int] = {}
    quarantined_counts: dict[str, int] = {s.mapping_id: 0 for s in scenario.streams}
    false_alarm = False
    corrupted_plans = 0
    post_steps = 0
    primary_id = scenario.streams[0].mapping_id

    for frame in frames:
        # At drift_step, partner silently updates its internal semantics (without notifying consumer)
        if frame.step == scenario.drift_step:
            for stream in scenario.streams:
                responder.register_field_semantics(
                    iri=stream.initial_mapping.source_iri,
                    model_version=stream.post_model_version,
                    metadata=dict(stream.post_partner_metadata),
                )

        # Simulated human steward reviews PENDING_APPROVAL candidates after steward_review_delay_steps
        for mid, start_step in list(pending_since.items()):
            if frame.step - start_step >= scenario.steward_review_delay_steps:
                sidecar.approve_repair(mid, steward="benchmark-steward")
                del pending_since[mid]
                if not scenario.is_negative_control:
                    repaired_at[mid] = frame.step - scenario.drift_step

        for stream in scenario.streams:
            mid = stream.mapping_id
            obs = frame.observations[mid]
            gt = frame.ground_truth_targets[mid]

            resp = sidecar.process_observation(obs, auto_repair=True, budget=shared_incident_budget)
            current_rec = sidecar.get_mapping_status(mid)
            assert current_rec is not None

            if resp.quarantined:
                quarantined_counts[mid] += 1
                if scenario.is_negative_control:
                    false_alarm = True
                elif mid not in detected_at and frame.step >= scenario.drift_step:
                    detected_at[mid] = frame.step - scenario.drift_step
                    if current_rec.status == MappingStatus.ACTIVE and current_rec.version > 1:
                        # Auto-promoted during detection step -> takes effect on next step (t + 1)
                        repaired_at[mid] = (frame.step - scenario.drift_step) + 1
                    elif current_rec.status == MappingStatus.PENDING_APPROVAL:
                        pending_since[mid] = frame.step

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if not resp.quarantined and is_plan_corrupted(
                    translated_value=resp.value,
                    ground_truth=gt,
                    value_type=current_rec.value_type,
                    observed_context_iri=obs.context_iri,
                    expected_canonical_iri=frame.expected_canonical_iris[mid],
                    mapping_expected_iri=current_rec.expected_context_iri,
                ):
                    corrupted_plans += 1

            # R5 RL protection gate on primary numeric signal
            if mid == primary_id and current_rec.value_type == ValueType.NUMERIC:
                obs_for_gate: float | UnknownSemanticValue = (
                    UnknownSemanticValue(mapping_id=mid, reason="quarantined")
                    if resp.quarantined or resp.value is None
                    else float(resp.value)
                )
                allowed = policy_gate.should_update(
                    sidecar.get_health_channel(),
                    [mid],
                    [obs_for_gate],
                )
                rl.observe_and_update(
                    observed_signal=None if resp.quarantined else float(resp.value),  # type: ignore[arg-type]
                    ground_truth_signal=float(gt),
                    update_allowed=allowed,
                )

    ttd = max(detected_at.values()) if (not scenario.is_negative_control and detected_at) else None
    all_repaired = (not scenario.is_negative_control) and (len(repaired_at) == len(scenario.streams))
    ttr = max(repaired_at.values()) if all_repaired else None

    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy="driftbridge_neuro_symbolic",
        is_negative_control=scenario.is_negative_control,
        ttd_steps=ttd,
        ttr_steps=ttr,
        detected=(len(detected_at) == len(scenario.streams)) and not scenario.is_negative_control,
        repaired=all_repaired,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=false_alarm,
        disclosure_units=shared_incident_budget.spent,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=max(quarantined_counts.values(), default=0),
    )


BASELINE_RUNNERS = {
    "static_mapping": run_static_mapping,
    "unconstrained_llm_repair": run_unconstrained_llm_repair,
    "driftbridge_neuro_symbolic": run_driftbridge_neuro_symbolic,
}
