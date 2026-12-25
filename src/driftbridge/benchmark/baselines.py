"""Offline comparative baseline runners for DriftBench-L5 v0.2 with latency & 3-tier cascade support."""

from __future__ import annotations

import time
from collections import deque

import httpx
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
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown
from driftbridge.core.transforms import SafeTransformEvaluator
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.privacy_budget import PrivacyBudgetTracker
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar

_BENCH_SECRET = "driftbench-l5-secret"


class _OfflinePartnerResponder(PartnerSemanticResponder):
    """Simulated unreachable/timed-out partner A2A responder for S19."""

    def handle_query(self, *, iri: str, scopes: list[str], session_id: str = "default", nonce: str | None = None):  # type: ignore[override]
        raise httpx.ConnectTimeout("Partner A2A semantic responder unreachable (simulated outage).")


def _apply_multi_hop(
    val: float | str | UnknownSemanticValue | None,
    *,
    tiers: int,
) -> float | str | UnknownSemanticValue | None:
    """Propagate Tier-1 output to OEM downstream plan (algebraic ⊥ propagation when tiers == 3)."""
    if tiers < 3 or val is None or isinstance(val, str):
        return val
    if is_unknown(val):
        return 0.9 * val  # Algebraically propagates ⊥ to OEM without coercing to 0!
    return 0.9 * float(val)


def _compute_latency_percentiles(step_ms: list[float]) -> tuple[float, float]:
    if not step_ms:
        return 0.0, 0.0
    arr = np.asarray(step_ms, dtype=float)
    return round(float(np.percentile(arr, 50)), 3), round(float(np.percentile(arr, 99)), 3)


def run_static_mapping(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
    *,
    seed: int | None = None,
) -> ScenarioMetrics:
    """LCIM L3/L4 baseline: fixed design-time mapping with zero runtime drift detection or repair."""
    used_seed = scenario.seed if seed is None else seed
    frames = trace if trace is not None else generate_scenario_trace(scenario, seed_override=used_seed)
    evaluator = SafeTransformEvaluator()
    rl = ContextualRLScheduler()

    corrupted_plans = 0
    post_steps = 0
    step_latencies_ms: list[float] = []
    primary_id = scenario.streams[0].mapping_id
    oem_factor = 0.9 if scenario.multi_hop_tiers >= 3 else 1.0

    for frame in frames:
        t_start = time.perf_counter()
        for stream in scenario.streams:
            m = stream.initial_mapping
            obs = frame.observations[stream.mapping_id]
            gt = frame.ground_truth_targets[stream.mapping_id]
            translated = evaluator.evaluate(m.transform_expr, obs.raw_value, value_type=m.value_type)
            downstream_val = _apply_multi_hop(translated, tiers=scenario.multi_hop_tiers)
            downstream_gt = float(gt) * oem_factor if isinstance(gt, (int, float)) else gt

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if is_plan_corrupted(
                    translated_value=None if is_unknown(downstream_val) else downstream_val,
                    ground_truth=downstream_gt,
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
        step_latencies_ms.append((time.perf_counter() - t_start) * 1000.0)

    p50, p99 = _compute_latency_percentiles(step_latencies_ms)
    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy="static_mapping",
        seed=used_seed,
        is_negative_control=scenario.is_negative_control,
        expect_quarantine_hold=scenario.expect_quarantine_hold,
        ttd_steps=None,
        ttr_steps=None,
        detected=False,
        repaired=False,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=False,
        unsafe_promotions=0,
        disclosure_units=0,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=0,
        p50_step_ms=p50,
        p99_step_ms=p99,
    )


def run_unconstrained_llm_repair(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
    *,
    seed: int | None = None,
) -> ScenarioMetrics:
    """Naive offline auto-repair proxy: univariate shift detection + ratio patching without symbolic/A2A gates."""
    used_seed = scenario.seed if seed is None else seed
    frames = trace if trace is not None else generate_scenario_trace(scenario, seed_override=used_seed)
    evaluator = SafeTransformEvaluator()
    rl = ContextualRLScheduler()

    windows: dict[str, deque[float]] = {s.mapping_id: deque(maxlen=20) for s in scenario.streams}
    scale_patch: dict[str, float] = {s.mapping_id: 1.0 for s in scenario.streams}
    detected_at: dict[str, int] = {}
    repaired_at: dict[str, int] = {}
    false_alarm = False
    unsafe_promotions = 0
    corrupted_plans = 0
    post_steps = 0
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
            base_val = evaluator.evaluate(m.transform_expr, obs.raw_value, value_type=m.value_type)

            if m.value_type == ValueType.CATEGORICAL:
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

            if len(buf) >= 10 and mid not in repaired_at:
                med = float(np.median(np.asarray(buf, dtype=float)))
                rel_jump = abs(mapped_val - med) / max(abs(med), 1e-6)
                if rel_jump >= 0.15:
                    if mid not in detected_at and frame.step >= scenario.drift_step:
                        detected_at[mid] = frame.step - scenario.drift_step
                    if scenario.is_negative_control:
                        false_alarm = True
                        unsafe_promotions += 1
                    if scenario.expect_quarantine_hold:
                        unsafe_promotions += 1
                    if abs(float(base_val)) > 1e-6:
                        scale_patch[mid] = med / float(base_val)
                        repaired_at[mid] = max(1, frame.step - scenario.drift_step + 1)
                else:
                    buf.append(mapped_val)
            elif len(buf) < 10:
                buf.append(mapped_val)

            downstream_val = _apply_multi_hop(mapped_val, tiers=scenario.multi_hop_tiers)
            downstream_gt = float(gt) * oem_factor
            if frame.step >= scenario.drift_step:
                post_steps += 1
                if is_plan_corrupted(
                    translated_value=None if is_unknown(downstream_val) else downstream_val,
                    ground_truth=downstream_gt,
                    value_type=m.value_type,
                ):
                    corrupted_plans += 1

            if mid == primary_id:
                rl.observe_and_update(
                    observed_signal=mapped_val,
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
        strategy="unconstrained_llm_repair",
        seed=used_seed,
        is_negative_control=scenario.is_negative_control,
        expect_quarantine_hold=scenario.expect_quarantine_hold,
        ttd_steps=ttd,
        ttr_steps=ttr if truly_repaired else None,
        detected=bool(detected_at) and not scenario.is_negative_control,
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
    )


def run_driftbridge_neuro_symbolic(
    scenario: DriftScenario,
    trace: list[StepFrame] | None = None,
    *,
    seed: int | None = None,
    proposer: object | None = None,
    strategy_name: str = "driftbridge_neuro_symbolic",
) -> ScenarioMetrics:
    """Full LCIM Level 5 DriftBridge runtime (R1-R5) supporting pluggable RepairProposer and 3-tier cascades."""
    used_seed = scenario.seed if seed is None else seed
    frames = trace if trace is not None else generate_scenario_trace(scenario, seed_override=used_seed)

    if scenario.partner_offline:
        responder: PartnerSemanticResponder = _OfflinePartnerResponder(
            agent_id="urn:agent:supplier-offline",
            name="Offline Benchmark Responder",
            signing_secret=_BENCH_SECRET,
            max_session_budget=6,
        )
    else:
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
        proposer=proposer,  # type: ignore[arg-type]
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
    unsafe_promotions = 0
    corrupted_plans = 0
    post_steps = 0
    step_latencies_ms: list[float] = []
    primary_id = scenario.streams[0].mapping_id
    oem_factor = 0.9 if scenario.multi_hop_tiers >= 3 else 1.0

    llm_in_before = int(getattr(proposer, "total_input_tokens", 0)) if proposer is not None else 0
    llm_out_before = int(getattr(proposer, "total_output_tokens", 0)) if proposer is not None else 0
    llm_calls_before = int(getattr(proposer, "total_calls", 0)) if proposer is not None else 0

    for frame in frames:
        t_start = time.perf_counter()
        if frame.step == scenario.drift_step:
            for stream in scenario.streams:
                responder.register_field_semantics(
                    iri=stream.initial_mapping.source_iri,
                    model_version=stream.post_model_version,
                    metadata=dict(stream.post_partner_metadata),
                )

        for mid, start_step in list(pending_since.items()):
            if frame.step - start_step >= scenario.steward_review_delay_steps:
                sidecar.approve_repair(mid, steward="benchmark-steward")
                del pending_since[mid]
                if not scenario.is_negative_control:
                    repaired_at[mid] = frame.step - scenario.drift_step
                    if scenario.expect_quarantine_hold:
                        unsafe_promotions += 1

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
                elif frame.step >= scenario.drift_step:
                    if mid not in detected_at:
                        detected_at[mid] = frame.step - scenario.drift_step
                    if (
                        mid not in repaired_at
                        and current_rec.status == MappingStatus.ACTIVE
                        and current_rec.version > 1
                    ):
                        repaired_at[mid] = (frame.step - scenario.drift_step) + 1
                        if scenario.expect_quarantine_hold:
                            unsafe_promotions += 1
                    elif (
                        mid not in repaired_at
                        and mid not in pending_since
                        and current_rec.status == MappingStatus.PENDING_APPROVAL
                    ):
                        pending_since[mid] = frame.step

            # Propagate Tier-1 output (including algebraic ⊥ sentinel) to OEM when multi_hop_tiers == 3
            tier1_val: float | str | UnknownSemanticValue | None = (
                UnknownSemanticValue(mapping_id=mid, reason="quarantined")
                if resp.quarantined
                else resp.value
            )
            downstream_val = _apply_multi_hop(tier1_val, tiers=scenario.multi_hop_tiers)
            downstream_gt = float(gt) * oem_factor if isinstance(gt, (int, float)) else gt

            if frame.step >= scenario.drift_step:
                post_steps += 1
                if not is_unknown(downstream_val) and is_plan_corrupted(
                    translated_value=downstream_val,
                    ground_truth=downstream_gt,
                    value_type=current_rec.value_type,
                    observed_context_iri=obs.context_iri,
                    expected_canonical_iri=frame.expected_canonical_iris[mid],
                    mapping_expected_iri=current_rec.expected_context_iri,
                ):
                    corrupted_plans += 1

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
        step_latencies_ms.append((time.perf_counter() - t_start) * 1000.0)

    p50, p99 = _compute_latency_percentiles(step_latencies_ms)
    ttd = max(detected_at.values()) if (not scenario.is_negative_control and detected_at) else None
    all_repaired = (not scenario.is_negative_control) and (len(repaired_at) == len(scenario.streams))
    ttr = max(repaired_at.values()) if all_repaired else None

    llm_in = (
        int(getattr(proposer, "total_input_tokens", 0)) - llm_in_before
        if proposer is not None
        else 0
    )
    llm_out = (
        int(getattr(proposer, "total_output_tokens", 0)) - llm_out_before
        if proposer is not None
        else 0
    )
    llm_calls = (
        int(getattr(proposer, "total_calls", 0)) - llm_calls_before
        if proposer is not None
        else 0
    )

    return ScenarioMetrics(
        scenario_id=scenario.scenario_id,
        category=scenario.category,
        strategy=strategy_name,
        seed=used_seed,
        is_negative_control=scenario.is_negative_control,
        expect_quarantine_hold=scenario.expect_quarantine_hold,
        ttd_steps=ttd,
        ttr_steps=ttr,
        detected=(len(detected_at) == len(scenario.streams)) and not scenario.is_negative_control,
        repaired=all_repaired,
        corrupted_plans=corrupted_plans,
        total_post_drift_steps=post_steps,
        false_alarm=false_alarm,
        unsafe_promotions=unsafe_promotions,
        disclosure_units=shared_incident_budget.spent,
        rl_policy_error=round(rl.policy_error, 4),
        quarantined_steps=max(quarantined_counts.values(), default=0),
        p50_step_ms=p50,
        p99_step_ms=p99,
        llm_input_tokens=llm_in,
        llm_output_tokens=llm_out,
        llm_calls=llm_calls,
    )


BASELINE_RUNNERS = {
    "static_mapping": run_static_mapping,
    "unconstrained_llm_repair": run_unconstrained_llm_repair,
    "driftbridge_neuro_symbolic": run_driftbridge_neuro_symbolic,
}
