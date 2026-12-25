"""Safe_op shadow replay verifier checking downstream plan safety before live mapping promotion."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
from pydantic import BaseModel

from driftbridge.core.models import (
    BaselineSnapshot,
    MappingRecord,
    SignalObservation,
    ValueType,
)
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError


class ShadowReplayResult(BaseModel):
    """Outcome of Safe_op shadow replay over recent post-drift observations."""

    safe: bool
    plan_violations: int = 0
    mean_relative_error: float = 0.0
    max_relative_error: float = 0.0
    nrmse: float = 0.0
    details: str = ""


class ShadowReplayVerifier:
    """Replays recent observations through a candidate mapping against scale-invariant baselines."""

    def __init__(self, max_mean_rel_error: float = 0.15) -> None:
        self._max_mean_rel_error = max_mean_rel_error
        self._evaluator = SafeTransformEvaluator()

    def verify(
        self,
        candidate: MappingRecord,
        recent_observations: list[SignalObservation],
        baseline: BaselineSnapshot | None = None,
        planner_fn: Callable[[float], float] | None = None,
    ) -> ShadowReplayResult:
        if not recent_observations:
            return ShadowReplayResult(
                safe=True,
                plan_violations=0,
                nrmse=0.3,
                details="No recent observations available; neutral shadow check.",
            )

        # Categorical shadow replay (S07)
        if candidate.value_type == ValueType.CATEGORICAL:
            violations = 0
            for obs in recent_observations:
                if not isinstance(obs.raw_value, str) or not obs.raw_value.strip():
                    violations += 1
            safe = violations == 0
            return ShadowReplayResult(
                safe=safe,
                plan_violations=violations,
                mean_relative_error=0.0 if safe else 1.0,
                max_relative_error=0.0 if safe else 1.0,
                nrmse=0.3 if safe else 1.0,
                details="Categorical shadow replay passed."
                if safe
                else f"Categorical shadow replay found {violations} invalid values.",
            )

        violations = 0
        rel_errors: list[float] = []
        sq_errors: list[float] = []
        expected_scales: list[float] = []

        for obs in recent_observations:
            if isinstance(obs.raw_value, str):
                violations += 1
                continue
            try:
                mapped = float(
                    self._evaluator.evaluate(
                        candidate.transform_expr,
                        float(obs.raw_value),
                        value_type=ValueType.NUMERIC,
                    )
                )
            except TransformEvaluationError:
                violations += 1
                continue

            if not math.isfinite(mapped):
                violations += 1
                continue

            if not candidate.allow_negative and mapped < -1e-6:
                violations += 1
                continue

            if planner_fn is not None:
                planned = planner_fn(mapped)
                if not math.isfinite(planned) or (not candidate.allow_negative and planned < -1e-6):
                    violations += 1
                    continue

            expected = self._expected_value(obs, baseline)
            if expected is not None:
                denom = max(abs(expected), 1.0)
                rel_err = abs(mapped - expected) / denom
                rel_errors.append(rel_err)
                sq_errors.append((mapped - expected) ** 2)
                expected_scales.append(denom)
                if rel_err > self._max_mean_rel_error * 2.0:
                    violations += 1

        if rel_errors:
            mean_rel = float(np.mean(rel_errors))
            max_rel = float(np.max(rel_errors))
            rmse = math.sqrt(float(np.mean(sq_errors)))
            scale = float(np.mean(expected_scales))
            nrmse = min(1.0, rmse / max(scale, 1e-6))
        else:
            mean_rel = 0.0
            max_rel = 0.0
            nrmse = 0.3  # Neutral residual when unreferenced

        safe = violations == 0 and mean_rel <= self._max_mean_rel_error
        return ShadowReplayResult(
            safe=safe,
            plan_violations=violations,
            mean_relative_error=mean_rel,
            max_relative_error=max_rel,
            nrmse=nrmse,
            details=(
                f"Shadow replay {'passed' if safe else 'failed'}: "
                f"violations={violations}, mean_rel_err={mean_rel:.4f}, nrmse={nrmse:.4f}."
            ),
        )

    @staticmethod
    def _expected_value(
        obs: SignalObservation,
        baseline: BaselineSnapshot | None,
    ) -> float | None:
        if baseline is None:
            return None
        estimates: list[float] = []
        for ref_name, ref_val in obs.reference_signals.items():
            if ref_name in baseline.ref_ratios and abs(ref_val) >= 1e-6:
                estimates.append(baseline.ref_ratios[ref_name] * ref_val)
        if estimates:
            return float(np.median(np.asarray(estimates, dtype=float)))
        return baseline.mapped_median
