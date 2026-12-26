"""License-clean telemetry loader supporting local CSV / BATS / Brick exports with deterministic fallback."""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np


def load_telemetry_csv_or_synthetic(
    *,
    csv_path: Path | None = None,
    steps: int = 120,
    seed: int = 42,
    base_target: float = 100.0,
) -> list[dict[str, float]]:
    """Load numeric telemetry rows from a user-supplied CSV (e.g. BATS/Brick export) or generate a seeded stream.

    External non-commercial research datasets (such as BATS v1.0, CC-BY-NC-4.0) are never vendored
    inside this Apache-2.0 repository; pass `csv_path` at runtime to benchmark against local files.
    """
    if csv_path is not None and csv_path.exists():
        rows: list[dict[str, float]] = []
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for idx, raw_row in enumerate(reader):
                if idx >= steps:
                    break
                parsed: dict[str, float] = {}
                for k, v in raw_row.items():
                    if k == "timestamp" or v is None or not v.strip():
                        continue
                    try:
                        val = float(v)
                    except ValueError:
                        continue
                    if math.isfinite(val):
                        parsed[k] = val
                if parsed:
                    rows.append(parsed)
        if rows:
            return rows

    rng = np.random.default_rng(seed)
    out: list[dict[str, float]] = []
    for _ in range(steps):
        target = base_target * (1.0 + float(rng.normal(0.0, 0.015)))
        ref_power = target * 2.0 * (1.0 + float(rng.normal(0.0, 0.01)))
        out.append({"target": target, "ref_power_kw": ref_power})
    return out
