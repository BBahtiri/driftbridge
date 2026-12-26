"""Sliding-window stream state, CUSUM residual accumulators, and deterministic metadata/IRI watches."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from driftbridge.core.models import BaselineSnapshot, MappingRecord, SignalObservation


@dataclass
class MappingStreamBuffer:
    """Maintains bounded rolling baseline buffers and CUSUM cross-signal accumulators for one mapping_id."""

    mapping_id: str
    window_size: int = 20
    raw_values: deque[float] = field(default_factory=deque)
    mapped_values: deque[float] = field(default_factory=deque)
    ref_ratios: dict[str, deque[float]] = field(default_factory=dict)
    anchor_ref_ratios: dict[str, tuple[float, float]] = field(default_factory=dict)
    cusum_pos: dict[str, float] = field(default_factory=dict)
    cusum_neg: dict[str, float] = field(default_factory=dict)
    frozen_snapshot: BaselineSnapshot | None = None

    def append(self, raw_val: float, mapped_val: float, refs: dict[str, float]) -> None:
        if not math.isfinite(raw_val) or not math.isfinite(mapped_val):
            return
        self.raw_values.append(raw_val)
        if len(self.raw_values) > self.window_size:
            self.raw_values.popleft()

        self.mapped_values.append(mapped_val)
        if len(self.mapped_values) > self.window_size:
            self.mapped_values.popleft()

        for ref_name, ref_val in refs.items():
            if not math.isfinite(ref_val) or abs(ref_val) < 1e-6:
                continue
            buf = self.ref_ratios.setdefault(ref_name, deque())
            buf.append(mapped_val / ref_val)
            if len(buf) > self.window_size:
                buf.popleft()

    def lock_anchors_if_ready(self, min_points: int) -> None:
        """Anchor initial healthy cross-signal ratio statistics so slow creeping drift cannot erode baseline."""
        for ref_name, buf in self.ref_ratios.items():
            if len(buf) >= min_points and ref_name not in self.anchor_ref_ratios:
                arr = np.asarray(buf, dtype=float)
                med = float(np.median(arr))
                mad = float(np.median(np.abs(arr - med)))
                std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
                sigma = max(1.4826 * mad, std, 0.015 * abs(med), 1e-6)
                self.anchor_ref_ratios[ref_name] = (med, sigma)
                self.cusum_pos[ref_name] = 0.0
                self.cusum_neg[ref_name] = 0.0

    def reset_cusum(self) -> None:
        self.cusum_pos.clear()
        self.cusum_neg.clear()

    def build_snapshot(self) -> BaselineSnapshot | None:
        if not self.mapped_values:
            return None
        arr = np.asarray(self.mapped_values, dtype=float)
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        ratios: dict[str, float] = {}
        sigmas: dict[str, float] = {}
        for ref_name, buf in self.ref_ratios.items():
            if ref_name in self.anchor_ref_ratios:
                r_med, r_sig = self.anchor_ref_ratios[ref_name]
                ratios[ref_name] = r_med
                sigmas[ref_name] = r_sig
            elif buf:
                r_arr = np.asarray(buf, dtype=float)
                r_med = float(np.median(r_arr))
                r_mad = float(np.median(np.abs(r_arr - r_med)))
                r_std = float(np.std(r_arr, ddof=1)) if len(r_arr) > 1 else 0.0
                ratios[ref_name] = r_med
                sigmas[ref_name] = max(1.4826 * r_mad, r_std, 0.015 * abs(r_med), 1e-6)

        if np.all(arr > 1e-6):
            sign: int | None = 1
        elif np.all(arr < -1e-6):
            sign = -1
        else:
            sign = None

        return BaselineSnapshot(
            mapping_id=self.mapping_id,
            sample_count=len(self.mapped_values),
            mapped_median=med,
            mapped_mad=mad,
            mapped_min=float(np.min(arr)),
            mapped_max=float(np.max(arr)),
            ref_ratios=ratios,
            ref_ratio_sigmas=sigmas,
            baseline_sign=sign,
        )


def check_deterministic_metadata(
    mapping: MappingRecord,
    obs: SignalObservation,
) -> tuple[bool, list[str], list[str]]:
    """Run TTD=0 deterministic metadata, schema-version, unit-tag, and IRI collision checks."""
    reasons: list[str] = []
    scopes: list[str] = []

    if obs.source_model_version != mapping.source_model_version:
        reasons.append(
            f"Source model version shifted: expected {mapping.source_model_version!r}, "
            f"observed {obs.source_model_version!r}."
        )
        scopes.extend(["unit", "model_version"])

    if obs.source_unit is not None and obs.source_unit != mapping.source_unit:
        reasons.append(
            f"Source unit annotation shifted: expected {mapping.source_unit!r}, "
            f"observed {obs.source_unit!r}."
        )
        scopes.extend(["unit", "time_base"])

    if (
        mapping.expected_context_iri is not None
        and obs.context_iri is not None
        and obs.context_iri != mapping.expected_context_iri
    ):
        reasons.append(
            f"JSON-LD/NGSI-LD @context IRI collision: expected {mapping.expected_context_iri!r}, "
            f"observed {obs.context_iri!r}."
        )
        scopes.extend(["iri_canonical", "model_version"])
    if obs.source_iri != mapping.source_iri:
        reasons.append(
            f"Source IRI changed: expected {mapping.source_iri!r}, observed {obs.source_iri!r}."
        )
        scopes.extend(["iri_canonical", "model_version"])

    dedup_scopes = list(dict.fromkeys(scopes))
    return (len(reasons) > 0, reasons, dedup_scopes)
