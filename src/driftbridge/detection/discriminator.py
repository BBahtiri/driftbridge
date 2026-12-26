"""R3: Cross-signal drift detector with adaptive noise floor & CUSUM creeping-drift monitoring."""

from __future__ import annotations

import math
from collections import deque

from pydantic import BaseModel, Field

from driftbridge.core.models import (
    BaselineSnapshot,
    DriftClassification,
    MappingRecord,
    SignalObservation,
    ValueType,
)
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError
from driftbridge.detection.stream_monitor import MappingStreamBuffer, check_deterministic_metadata


class DetectionResult(BaseModel):
    """Structured output from CrossSignalDriftDetector.observe()."""

    classification: DriftClassification
    mapping_id: str
    reasons: list[str] = Field(default_factory=list)
    z_score: float = 0.0
    ratio_shift: float = 0.0
    cross_signal_divergence: float | None = None
    cusum_stat: float = 0.0
    deterministic_trigger: bool = False
    recommended_scopes: list[str] = Field(default_factory=list)


class CrossSignalDriftDetector:
    """Combines metadata watches, robust change-points, adaptive cross-signal noise floors, and CUSUM."""

    def __init__(
        self,
        window_size: int = 20,
        z_threshold: float = 4.0,
        ratio_divergence_tol: float = 0.12,
        min_baseline_points: int = 8,
        cusum_slack: float = 1.25,
        cusum_threshold: float = 10.0,
    ) -> None:
        self._window_size = window_size
        self._z_threshold = z_threshold
        self._ratio_divergence_tol = ratio_divergence_tol
        self._min_baseline_points = min_baseline_points
        self._cusum_slack = cusum_slack
        self._cusum_threshold = cusum_threshold
        self._buffers: dict[str, MappingStreamBuffer] = {}
        self._evaluator = SafeTransformEvaluator()

    def _get_buffer(self, mapping_id: str) -> MappingStreamBuffer:
        buf = self._buffers.get(mapping_id)
        if buf is None:
            buf = MappingStreamBuffer(mapping_id=mapping_id, window_size=self._window_size)
            self._buffers[mapping_id] = buf
        return buf

    def get_baseline_snapshot(self, mapping_id: str) -> BaselineSnapshot | None:
        buf = self._buffers.get(mapping_id)
        if buf is None:
            return None
        return buf.frozen_snapshot or buf.build_snapshot()

    def restore_baseline_snapshot(
        self,
        snapshot: BaselineSnapshot,
        *,
        freeze: bool = False,
    ) -> None:
        """Hydrate detector baseline buffers & locked anchors from persisted state after sidecar restart."""
        buf = self._get_buffer(snapshot.mapping_id)
        n_fill = max(self._min_baseline_points, min(snapshot.sample_count, buf.window_size))
        buf.mapped_values = deque([snapshot.mapped_median] * n_fill)
        if n_fill >= 3 and snapshot.mapped_mad > 0.0:
            buf.mapped_values[0] = snapshot.mapped_median - snapshot.mapped_mad
            buf.mapped_values[-1] = snapshot.mapped_median + snapshot.mapped_mad
        buf.ref_ratios = {}
        buf.anchor_ref_ratios = {}
        for ref_name, ratio in snapshot.ref_ratios.items():
            buf.ref_ratios[ref_name] = deque([ratio] * n_fill)
            sigma = snapshot.ref_ratio_sigmas.get(ref_name, max(0.015 * abs(ratio), 1e-6))
            buf.anchor_ref_ratios[ref_name] = (ratio, sigma)
        buf.reset_cusum()
        buf.frozen_snapshot = snapshot if freeze else None

    def rebaseline(self, mapping_id: str, preserve_mapped_baseline: bool = True) -> None:
        """Reset raw buffers and CUSUM state after mapping promotion."""
        buf = self._buffers.get(mapping_id)
        if buf is None:
            return
        buf.raw_values = deque()
        buf.reset_cusum()
        if not preserve_mapped_baseline:
            buf.mapped_values = deque()
            buf.ref_ratios = {}
            buf.anchor_ref_ratios = {}
        buf.frozen_snapshot = None

    def observe(self, mapping: MappingRecord, obs: SignalObservation) -> DetectionResult:
        buf = self._get_buffer(mapping.mapping_id)

        # Channel 1: Deterministic metadata / SAMM version / NGSI-LD @context IRI checks (TTD = 0)
        det_triggered, det_reasons, det_scopes = check_deterministic_metadata(mapping, obs)
        if det_triggered:
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = buf.build_snapshot()
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=det_reasons,
                deterministic_trigger=True,
                recommended_scopes=det_scopes,
            )

        # Explicit value-type compatibility check (fail closed on type mismatch)
        is_str_val = isinstance(obs.raw_value, str)
        if mapping.value_type == ValueType.NUMERIC and is_str_val:
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = buf.build_snapshot()
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[
                    f"Value type mismatch: NUMERIC mapping received str value {obs.raw_value!r}."
                ],
                deterministic_trigger=True,
                recommended_scopes=["unit", "model_version"],
            )
        if mapping.value_type == ValueType.CATEGORICAL and not is_str_val:
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = buf.build_snapshot()
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[
                    f"Value type mismatch: CATEGORICAL mapping received non-str value {obs.raw_value!r}."
                ],
                deterministic_trigger=True,
                recommended_scopes=["iri_canonical", "model_version"],
            )

        # Categorical signals bypass numeric statistics cleanly once type is confirmed
        if mapping.value_type == ValueType.CATEGORICAL:
            return DetectionResult(
                classification=DriftClassification.HEALTHY,
                mapping_id=mapping.mapping_id,
                reasons=["Categorical observation matches expected IRI and model version."],
            )

        raw_val = float(obs.raw_value)
        try:
            mapped_val = float(
                self._evaluator.evaluate(
                    mapping.transform_expr, raw_val, value_type=ValueType.NUMERIC
                )
            )
        except TransformEvaluationError as exc:
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = buf.build_snapshot()
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[f"Transform evaluation failed on observation: {exc}"],
                deterministic_trigger=True,
                recommended_scopes=["unit", "time_base"],
            )

        # Lock anchored cross-signal statistics once warmup window is mature
        anchor_min = max(self._min_baseline_points, min(self._window_size, 18))
        buf.lock_anchors_if_ready(anchor_min)

        snap = buf.frozen_snapshot or buf.build_snapshot()
        if snap is None or snap.sample_count < self._min_baseline_points:
            buf.append(raw_val, mapped_val, obs.reference_signals)
            return DetectionResult(
                classification=DriftClassification.HEALTHY,
                mapping_id=mapping.mapping_id,
                reasons=["Warming baseline window."],
            )

        # Channel 2: Univariate robust Z-score + relative shift + sign-inversion checks
        med = snap.mapped_median
        robust_sigma = max(1.4826 * snap.mapped_mad, 0.01 * abs(med), 1e-6)
        z_score = abs(mapped_val - med) / robust_sigma
        ratio_shift = abs(mapped_val - med) / max(abs(med), 1e-6)

        sign_flipped = (
            snap.baseline_sign is not None
            and abs(mapped_val) > 1e-6
            and (
                (snap.baseline_sign > 0 and mapped_val < 0)
                or (snap.baseline_sign < 0 and mapped_val > 0)
            )
        )

        # Channel 3: Cross-signal physical consistency with adaptive noise floor + consensus CUSUM
        divergences: list[float] = []
        effective_tols: list[float] = []
        cusum_pos_vals: list[float] = []
        cusum_neg_vals: list[float] = []
        ref_sign_flipped = False

        for ref_name, ref_val in obs.reference_signals.items():
            if not math.isfinite(ref_val) or abs(ref_val) < 1e-6 or ref_name not in snap.ref_ratios:
                continue
            r_base = snap.ref_ratios[ref_name]
            if not math.isfinite(r_base) or abs(r_base) < 1e-6:
                continue
            r_sigma = snap.ref_ratio_sigmas.get(ref_name, max(0.015 * abs(r_base), 1e-6))
            r_now = mapped_val / ref_val
            div = abs(r_now - r_base) / max(abs(r_base), 1e-6)
            divergences.append(div)

            # Adaptive single-step tolerance scales cleanly with observed baseline sensor jitter (5-sigma)
            rel_sigma = r_sigma / max(abs(r_base), 1e-6)
            eff_tol = max(self._ratio_divergence_tol, 5.0 * rel_sigma)
            effective_tols.append(eff_tol)

            # Two-sided Page-Hinkley / CUSUM runs once anchor baseline is locked
            if ref_name in buf.anchor_ref_ratios:
                signed_z = (r_now - r_base) / max(r_sigma, 1e-6)
                c_pos = max(0.0, buf.cusum_pos.get(ref_name, 0.0) + signed_z - self._cusum_slack)
                c_neg = max(0.0, buf.cusum_neg.get(ref_name, 0.0) - signed_z - self._cusum_slack)
                buf.cusum_pos[ref_name] = c_pos
                buf.cusum_neg[ref_name] = c_neg
                cusum_pos_vals.append(c_pos)
                cusum_neg_vals.append(c_neg)

            if (r_base > 0 and r_now < 0) or (r_base < 0 and r_now > 0):
                ref_sign_flipped = True

        max_div = max(divergences) if divergences else None
        max_eff_tol = max(effective_tols) if effective_tols else self._ratio_divergence_tol
        # True semantic drift on the primary attribute shifts all physical reference ratios in the same direction
        consensus_cusum = (
            max(min(cusum_pos_vals), min(cusum_neg_vals)) if cusum_pos_vals else 0.0
        )

        # Explicit sign-convention flip check (S09 & bidirectional zero-crossing streams)
        if (sign_flipped and (not divergences or ref_sign_flipped)) or ref_sign_flipped:
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = snap
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[
                    f"Sign convention inversion detected: baseline median={med:.3g}, "
                    f"observed mapped={mapped_val:.3g} while physical reference sign stayed steady."
                ],
                z_score=z_score,
                ratio_shift=ratio_shift,
                cross_signal_divergence=max_div,
                cusum_stat=consensus_cusum,
                recommended_scopes=["sign_convention", "unit"],
            )

        # Persistent directional creeping-drift check via consensus CUSUM
        if consensus_cusum >= self._cusum_threshold and (max_div is None or max_div >= 0.04):
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = snap
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[
                    f"Gradual creeping semantic drift confirmed via cross-signal CUSUM "
                    f"(cusum={consensus_cusum:.2f} >= {self._cusum_threshold:.2f}, divergence={max_div or 0.0:.2%})."
                ],
                z_score=z_score,
                ratio_shift=ratio_shift,
                cross_signal_divergence=max_div,
                cusum_stat=consensus_cusum,
                recommended_scopes=["unit", "time_base"],
            )

        univariate_anomalous = z_score >= self._z_threshold and ratio_shift >= 0.12

        if not univariate_anomalous:
            # Sharp cross-signal divergence beyond adaptive tolerance flags drift even on mild univariate shift
            if max_div is not None and max_div > max(max_eff_tol * 1.35, 0.20):
                if buf.frozen_snapshot is None:
                    buf.frozen_snapshot = snap
                return DetectionResult(
                    classification=DriftClassification.DRIFT_CONFIRMED,
                    mapping_id=mapping.mapping_id,
                    reasons=[
                        f"Cross-signal invariant ratio diverged by {max_div:.2%} "
                        f"(tol={max_eff_tol:.2%}, mapped={mapped_val:.3g})."
                    ],
                    z_score=z_score,
                    ratio_shift=ratio_shift,
                    cross_signal_divergence=max_div,
                    cusum_stat=consensus_cusum,
                    recommended_scopes=["unit", "time_base"],
                )
            buf.append(raw_val, mapped_val, obs.reference_signals)
            return DetectionResult(
                classification=DriftClassification.HEALTHY,
                mapping_id=mapping.mapping_id,
                z_score=z_score,
                ratio_shift=ratio_shift,
                cross_signal_divergence=max_div,
                cusum_stat=consensus_cusum,
            )

        # Cross-signal physical consistency discriminator (using adaptive noise floor)
        if max_div is not None:
            if max_div <= max_eff_tol:
                return DetectionResult(
                    classification=DriftClassification.PHYSICAL_DISRUPTION,
                    mapping_id=mapping.mapping_id,
                    reasons=[
                        f"Correlated physical disruption/regime shift (z={z_score:.2f}, "
                        f"ratio_shift={ratio_shift:.2%}, cross_signal_divergence={max_div:.2%} "
                        f"<= adaptive_tol={max_eff_tol:.2%}); semantic mapping remains valid."
                    ],
                    z_score=z_score,
                    ratio_shift=ratio_shift,
                    cross_signal_divergence=max_div,
                    cusum_stat=consensus_cusum,
                )
            if buf.frozen_snapshot is None:
                buf.frozen_snapshot = snap
            return DetectionResult(
                classification=DriftClassification.DRIFT_CONFIRMED,
                mapping_id=mapping.mapping_id,
                reasons=[
                    f"Unannounced semantic drift confirmed: univariate shift "
                    f"(z={z_score:.2f}, ratio_shift={ratio_shift:.2%}) contradicts steady "
                    f"physical reference signals (divergence={max_div:.2%} > adaptive_tol={max_eff_tol:.2%})."
                ],
                z_score=z_score,
                ratio_shift=ratio_shift,
                cross_signal_divergence=max_div,
                cusum_stat=consensus_cusum,
                recommended_scopes=["unit", "time_base"],
            )

        # Fail closed when no physical reference can confirm an operational outage
        if buf.frozen_snapshot is None:
            buf.frozen_snapshot = snap
        return DetectionResult(
            classification=DriftClassification.SUSPECT,
            mapping_id=mapping.mapping_id,
            reasons=[
                f"Unreferenced abrupt anomaly (z={z_score:.2f}, ratio_shift={ratio_shift:.2%}); "
                "failing closed to SUSPECT/quarantine pending scoped A2A verification."
            ],
            z_score=z_score,
            ratio_shift=ratio_shift,
            cusum_stat=consensus_cusum,
            recommended_scopes=["unit", "time_base"],
        )
