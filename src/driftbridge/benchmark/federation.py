"""Federated twin step generator supporting BaSyx AAS, NGSI-LD, Catena-X SAMM, creeping drift, and multi-seed sweeps."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from driftbridge.adapters.aas_basyx import BaSyxAASAdapter, PropertySpec
from driftbridge.adapters.ngsi_ld import NgsiLdAdapter
from driftbridge.adapters.samm_catenax import SammAspectAdapter
from driftbridge.benchmark.scenarios import DriftScenario, StreamScenarioSpec
from driftbridge.core.models import SignalObservation, ValueType


@dataclass(frozen=True)
class StepFrame:
    """One discrete simulation tick across all streams in a DriftScenario."""

    step: int
    observations: dict[str, SignalObservation]
    ground_truth_targets: dict[str, float | str]
    expected_canonical_iris: dict[str, str]


class ContextualRLScheduler:
    """Online contextual linear scheduler learning optimal allocation ratio theta* = 0.80."""

    ORACLE_THETA: float = 0.80

    def __init__(self, initial_theta: float = 0.78, lr: float = 0.002) -> None:
        self.theta = initial_theta
        self.lr = lr

    def observe_and_update(
        self,
        *,
        observed_signal: float | None,
        ground_truth_signal: float,
        update_allowed: bool,
    ) -> None:
        if not update_allowed or observed_signal is None:
            return
        scale = max(abs(ground_truth_signal), 1.0)
        x_norm = observed_signal / scale
        target_norm = self.ORACLE_THETA * (ground_truth_signal / scale)
        pred_norm = self.theta * x_norm
        grad = (target_norm - pred_norm) * x_norm
        delta = float(np.clip(self.lr * grad, -0.05, 0.05))
        self.theta = float(np.clip(self.theta + delta, -5.0, 5.0))

    @property
    def policy_error(self) -> float:
        return abs(self.theta - self.ORACLE_THETA)


def is_plan_corrupted(
    *,
    translated_value: float | str | None,
    ground_truth: float | str,
    value_type: ValueType,
    observed_context_iri: str | None = None,
    expected_canonical_iri: str | None = None,
    mapping_expected_iri: str | None = None,
) -> bool:
    """Uniform DriftBench-L5 corrupted-plan criterion (>10% target deviation or unresolved IRI conflict)."""
    if translated_value is None:
        return False

    if value_type == ValueType.CATEGORICAL:
        if expected_canonical_iri is not None and mapping_expected_iri != expected_canonical_iri:
            return True
        return str(translated_value) != str(ground_truth)

    gt = float(ground_truth)
    val = float(translated_value)
    if abs(gt) > 1e-6 and ((gt > 0 and val < 0) or (gt < 0 and val > 0)):
        return True
    rel_err = abs(val - gt) / max(abs(gt), 1.0)
    return rel_err > 0.10


def generate_scenario_trace(
    scenario: DriftScenario,
    *,
    seed_override: int | None = None,
) -> list[StepFrame]:
    """Deterministically generate all T simulation steps across BaSyx AAS, NGSI-LD, and Catena-X SAMM."""
    rng = np.random.default_rng(scenario.seed if seed_override is None else seed_override)
    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    aas_adapter = BaSyxAASAdapter()
    ngsi_adapter = NgsiLdAdapter()
    samm_adapter = SammAspectAdapter()

    frames: list[StepFrame] = []
    for step in range(scenario.total_steps):
        ts = t0 + timedelta(minutes=step)
        post = step >= scenario.drift_step
        observations: dict[str, SignalObservation] = {}
        ground_truths: dict[str, float | str] = {}
        expected_iris: dict[str, str] = {}

        for stream in scenario.streams:
            obs, gt, canon_iri = _generate_stream_step(
                stream=stream,
                step=step,
                drift_step=scenario.drift_step,
                total_steps=scenario.total_steps,
                post=post,
                ts=ts,
                rng=rng,
                aas_adapter=aas_adapter,
                ngsi_adapter=ngsi_adapter,
                samm_adapter=samm_adapter,
            )
            observations[stream.mapping_id] = obs
            ground_truths[stream.mapping_id] = gt
            expected_iris[stream.mapping_id] = canon_iri

        frames.append(
            StepFrame(
                step=step,
                observations=observations,
                ground_truth_targets=ground_truths,
                expected_canonical_iris=expected_iris,
            )
        )
    return frames


def _generate_stream_step(
    *,
    stream: StreamScenarioSpec,
    step: int,
    drift_step: int,
    total_steps: int,
    post: bool,
    ts: datetime,
    rng: np.random.Generator,
    aas_adapter: BaSyxAASAdapter,
    ngsi_adapter: NgsiLdAdapter,
    samm_adapter: SammAspectAdapter,
) -> tuple[SignalObservation, float | str, str]:
    init_m = stream.initial_mapping
    model_ver = stream.post_model_version if post else init_m.source_model_version

    if init_m.value_type == ValueType.CATEGORICAL:
        gt_str = str(stream.base_target_value)
        ctx_iri = (
            stream.post_context_iri
            if (post and stream.post_context_iri is not None)
            else (init_m.expected_context_iri or init_m.source_iri)
        )
        if stream.protocol == "ngsi_ld":
            entity = {
                "id": "urn:ngsi-ld:WorkCell:Supplier01",
                "type": "WorkCell",
                "@context": {stream.attribute_name: ctx_iri},
                stream.attribute_name: {"type": "Property", "value": gt_str},
            }
            obs = ngsi_adapter.extract_observation(
                entity,
                stream.attribute_name,
                mapping_id=stream.mapping_id,
                model_version=model_ver,
                timestamp=ts,
            )
        else:
            obs = SignalObservation(
                mapping_id=stream.mapping_id,
                timestamp=ts,
                raw_value=gt_str,
                source_iri=ctx_iri,
                source_model_version=model_ver,
                context_iri=ctx_iri,
            )
        return obs, gt_str, ctx_iri

    base_gt = float(stream.base_target_value)
    if post:
        if stream.post_target_ramp_max is not None:
            progress = min(1.0, (step - drift_step + 1) / max(20, total_steps - drift_step))
            target_scale = 1.0 + (stream.post_target_ramp_max - 1.0) * progress
        else:
            target_scale = stream.post_target_scale
    else:
        target_scale = 1.0

    true_target = base_gt * target_scale * (1.0 + float(rng.normal(0.0, stream.noise_rel_std)))

    if post:
        creep_mult = 1.0
        if stream.creeping_drift_per_step > 0.0:
            k = step - drift_step + 1
            creep_mult = 1.0 + stream.creeping_drift_per_step * k
            if stream.creeping_drift_max_mult is not None:
                creep_mult = min(creep_mult, stream.creeping_drift_max_mult)
        raw_val = (true_target * stream.post_raw_scale * creep_mult) + stream.post_raw_offset
    else:
        raw_val = true_target * stream.pre_raw_scale + stream.pre_raw_offset

    if stream.raw_noise_rel_std > 0.0:
        raw_val = raw_val * (1.0 + float(rng.normal(0.0, stream.raw_noise_rel_std)))

    refs: dict[str, float] = {}
    for ref_name, ref_ratio in stream.reference_ratios.items():
        refs[ref_name] = true_target * ref_ratio * (
            1.0 + float(rng.normal(0.0, stream.ref_noise_rel_std))
        )

    if stream.protocol == "basyx_aas":
        unit_tag = (
            stream.post_source_unit_tag
            if (post and stream.post_source_unit_tag is not None)
            else init_m.source_unit
        )
        sm = aas_adapter.build_supplier_submodel(
            asset_id="urn:supplier:plant-01",
            properties={
                stream.attribute_name: PropertySpec(
                    semantic_id=init_m.source_iri,
                    value=float(raw_val),
                    unit=unit_tag,
                )
            },
            model_version=model_ver,
        )
        obs = aas_adapter.extract_observation(
            submodel=sm,
            property_id_short=stream.attribute_name,
            mapping_id=stream.mapping_id,
            reference_signals=refs,
            timestamp=ts,
        )
    elif stream.protocol == "samm_catenax":
        aspect_urn = (
            stream.samm_aspect_urn_post
            if (post and stream.samm_aspect_urn_post is not None)
            else (stream.samm_aspect_urn_pre or "urn:samm:io.catenax.aspect:1.0.0#Aspect")
        )
        unit_tag = (
            stream.post_source_unit_tag
            if (post and stream.post_source_unit_tag is not None)
            else init_m.source_unit
        )
        payload = samm_adapter.build_aspect_payload(
            aspect_urn=aspect_urn,
            property_name=stream.attribute_name,
            value=float(raw_val),
            unit=unit_tag,
        )
        obs = samm_adapter.extract_observation(
            payload,
            property_name=stream.attribute_name,
            mapping_id=stream.mapping_id,
            reference_signals=refs,
            timestamp=ts,
            include_unit_tag=True,
        )
    else:
        obs = SignalObservation(
            mapping_id=stream.mapping_id,
            timestamp=ts,
            raw_value=float(raw_val),
            source_iri=init_m.source_iri,
            source_model_version=model_ver,
            source_unit=stream.post_source_unit_tag if post else None,
            context_iri=init_m.expected_context_iri,
            reference_signals=refs,
        )

    return obs, float(true_target), init_m.source_iri
