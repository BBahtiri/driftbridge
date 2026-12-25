"""Sliding-window stream state and deterministic metadata/schema/IRI watches."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from driftbridge.core.models import BaselineSnapshot, MappingRecord, SignalObservation


@dataclass
class MappingStreamBuffer:
    """Maintains bounded rolling baseline buffers for one mapping_id."""

    mapping_id: str
    window_size: int = 20
    raw_values: deque[float] = field(default_factory=deque)
    mapped_values: deque[float] = field(default_factory=deque)
    ref_ratios: dict[str, deque[float]] = field(default_factory=dict)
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

    def build_snapshot(self) -> BaselineSnapshot | None:
        if not self.mapped_values:
            return None
        arr = np.asarray(self.mapped_values, dtype=float)
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        ratios: dict[str, float] = {}
        for ref_name, buf in self.ref_ratios.items():
            if buf:
                ratios[ref_name] = float(np.median(np.asarray(buf, dtype=float)))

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

    # Deduplicate scopes preserving priority order
    dedup_scopes = list(dict.fromkeys(scopes))
    return (len(reasons) > 0, reasons, dedup_scopes)
