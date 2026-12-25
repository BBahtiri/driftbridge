"""Containerized Company B: Assembler Production Scheduler consuming signals via DriftBridge Sidecar."""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import FastAPI

from driftbridge.core.models import ImpactLevel, MappingRecord

SUPPLIER_URL = os.environ.get("SUPPLIER_URL", "http://supplier-aas:8001")
SIDECAR_URL = os.environ.get("SIDECAR_URL", "http://driftbridge-sidecar:8000")

app = FastAPI(title="Company B — Assembler Scheduler", version="0.1.0")

_metrics: dict[str, int] = {
    "plans_executed": 0,
    "safe_holds_on_bottom": 0,
}


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "company": "assembler-b", "metrics": dict(_metrics)}


@app.post("/bootstrap")
def bootstrap_mapping() -> dict[str, Any]:
    """Register initial LCIM-5 mapping in DriftBridge Sidecar."""
    rec = MappingRecord(
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        source_iri="urn:supplier:submodel:capacity#value",
        target_iri="urn:assembler:planning#hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        impact_level=ImpactLevel.MEDIUM,
    )
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(f"{SIDECAR_URL}/mappings", json=rec.model_dump(mode="json"))
        if resp.status_code not in (200, 409):
            resp.raise_for_status()
        return {"bootstrapped": True, "status_code": resp.status_code}


@app.post("/tick")
def run_planning_tick() -> dict[str, Any]:
    """Poll Supplier AAS telemetry, translate via DriftBridge Sidecar, and hold safely on ⊥."""
    with httpx.Client(timeout=15.0) as client:
        obs_resp = client.get(f"{SUPPLIER_URL}/aas/telemetry")
        obs_resp.raise_for_status()
        tr_resp = client.post(f"{SIDECAR_URL}/translate", json=obs_resp.json())
        tr_resp.raise_for_status()
        translated = tr_resp.json()

    if translated.get("quarantined"):
        _metrics["safe_holds_on_bottom"] += 1
        return {
            "action": "SAFE_HOLD_ON_BOTTOM",
            "symbol": "⊥",
            "sidecar": translated,
            "metrics": dict(_metrics),
        }

    hourly_cap = float(translated["value"])
    scheduled_units = round(0.8 * hourly_cap, 2)
    _metrics["plans_executed"] += 1
    return {
        "action": "EXECUTE_PLAN",
        "scheduled_units": scheduled_units,
        "mapping_version": translated["mapping_version"],
        "metrics": dict(_metrics),
    }
