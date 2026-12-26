"""Containerized Company B: Assembler Production Scheduler consuming AAS & SAMM signals via DriftBridge Sidecar."""

from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import FastAPI

from driftbridge import __version__
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.runtime.telemetry import resolve_traceparent

SUPPLIER_URL = os.environ.get("SUPPLIER_URL", "http://supplier-aas:8001")
SIDECAR_URL = os.environ.get("SIDECAR_URL", "http://driftbridge-sidecar:8000")
OPERATOR_TOKEN = os.environ.get("DRIFTBRIDGE_OPERATOR_TOKEN", "")

app = FastAPI(title="Company B — Assembler Scheduler", version=__version__)

_metrics: dict[str, int] = {
    "plans_executed": 0,
    "safe_holds_on_bottom": 0,
}


def _sidecar_headers() -> dict[str, str]:
    headers: dict[str, str] = {"traceparent": resolve_traceparent(None)}
    if OPERATOR_TOKEN:
        headers["X-API-Key"] = OPERATOR_TOKEN
    return headers


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "company": "assembler-b", "version": __version__, "metrics": dict(_metrics)}


@app.post("/bootstrap")
def bootstrap_mapping() -> dict[str, Any]:
    """Register initial BaSyx AAS and Catena-X SAMM 2.2.0 LCIM-5 mappings in DriftBridge Sidecar."""
    records = [
        MappingRecord(
            mapping_id="supplier:capacity->assembler:hourly_throughput",
            source_iri="urn:supplier:submodel:capacity#value",
            target_iri="urn:assembler:planning#hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            boundary_definition="net_production",
            impact_level=ImpactLevel.MEDIUM,
        ),
        MappingRecord(
            mapping_id="catenax:week_capacity->oem:hourly_capacity",
            source_iri="urn:samm:io.catenax.week_based_capacity_group#maximumCapacity",
            target_iri="urn:oem:planning#hourly_capacity",
            source_model_version="2.0.0",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            boundary_definition="net_production",
            impact_level=ImpactLevel.MEDIUM,
        ),
    ]
    statuses: dict[str, int] = {}
    with httpx.Client(timeout=10.0) as client:
        for rec in records:
            resp = client.post(
                f"{SIDECAR_URL}/mappings",
                json=rec.model_dump(mode="json"),
                headers=_sidecar_headers(),
            )
            if resp.status_code not in (200, 409):
                resp.raise_for_status()
            statuses[rec.mapping_id] = resp.status_code
    return {"bootstrapped": True, "mappings": statuses}


def _execute_tick(telemetry_path: str) -> dict[str, Any]:
    headers = _sidecar_headers()
    with httpx.Client(timeout=15.0) as client:
        obs_resp = client.get(f"{SUPPLIER_URL}{telemetry_path}")
        obs_resp.raise_for_status()
        tr_resp = client.post(f"{SIDECAR_URL}/translate", json=obs_resp.json(), headers=headers)
        tr_resp.raise_for_status()
        translated = tr_resp.json()

    if translated.get("quarantined"):
        _metrics["safe_holds_on_bottom"] += 1
        return {
            "action": "SAFE_HOLD_ON_BOTTOM",
            "symbol": "⊥",
            "traceparent": tr_resp.headers.get("traceparent"),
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
        "traceparent": tr_resp.headers.get("traceparent"),
        "metrics": dict(_metrics),
    }


@app.post("/tick")
def run_planning_tick() -> dict[str, Any]:
    """Poll Supplier BaSyx AAS telemetry, translate via DriftBridge Sidecar, and hold safely on ⊥."""
    return _execute_tick("/aas/telemetry")


@app.post("/samm/tick")
def run_samm_planning_tick() -> dict[str, Any]:
    """Poll Supplier Catena-X SAMM 2.2.0 telemetry, translate via DriftBridge Sidecar, and hold safely on ⊥."""
    return _execute_tick("/samm/telemetry")
