"""Containerized Company A: Supplier Twin serving BaSyx AAS telemetry, A2A v1.2 responder, and drift injection."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from driftbridge.adapters.aas_basyx import BaSyxAASAdapter, PropertySpec
from driftbridge.negotiation.responder import PartnerSemanticResponder

_SECRET = os.environ.get("DRIFTBRIDGE_PARTNER_SECRET", "driftbridge-shared-secret")

app = FastAPI(title="Company A — Supplier AAS Twin & A2A Semantic Responder", version="0.1.0")
_aas = BaSyxAASAdapter()

_state: dict[str, Any] = {
    "unit": "{units}/(8.h)",
    "time_base": "8h",
    "capacity_raw": 800.0,
    "delivered_units": 95.0,
    "model_version": "1.0.0",
}

_responder = PartnerSemanticResponder(
    agent_id="urn:agent:company-a-supplier",
    name="Company A Supplier Semantic Responder",
    signing_secret=_SECRET,
    endpoint_url="http://supplier-aas:8001/a2a",
)
_responder.register_field_semantics(
    iri="urn:supplier:submodel:capacity#value",
    model_version=_state["model_version"],
    metadata={
        "unit": _state["unit"],
        "time_base": _state["time_base"],
        "boundary_definition": "net_production",
        "sign_convention": "positive_outflow",
        "aggregation_window": "instantaneous",
    },
)
app.include_router(_responder.create_router())


class DriftInjectionRequest(BaseModel):
    mode: str = "shift_to_hour"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "company": "supplier-a"}


@app.get("/aas/telemetry")
def get_telemetry() -> dict[str, Any]:
    """Emit current Supplier capacity observation extracted from a real BaSyx AAS v3.1.2 Submodel."""
    sm = _aas.build_supplier_submodel(
        asset_id="urn:supplier:plant-01",
        properties={
            "capacity": PropertySpec(
                semantic_id="urn:supplier:submodel:capacity#value",
                value=float(_state["capacity_raw"]),
                unit=str(_state["unit"]),
            )
        },
        model_version=str(_state["model_version"]),
    )
    obs = _aas.extract_observation(
        submodel=sm,
        property_id_short="capacity",
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        reference_signals={"delivered_units": float(_state["delivered_units"])},
    )
    # Unannounced drift omits the explicit source_unit tag on the telemetry wire
    return obs.model_copy(update={"source_unit": None}).model_dump(mode="json")


@app.post("/inject-drift")
def inject_drift(req: DriftInjectionRequest) -> dict[str, Any]:
    """Inject either unannounced shift-to-hour semantic drift or a genuine 87.5% physical outage."""
    if req.mode == "shift_to_hour":
        _state.update(
            {
                "unit": "{units}/h",
                "time_base": "1h",
                "capacity_raw": 100.0,
                "delivered_units": 95.0,
            }
        )
    elif req.mode == "physical_outage":
        _state.update(
            {
                "unit": "{units}/(8.h)",
                "time_base": "8h",
                "capacity_raw": 100.0,
                "delivered_units": 11.875,
            }
        )
    elif req.mode == "reset":
        _state.update(
            {
                "unit": "{units}/(8.h)",
                "time_base": "8h",
                "capacity_raw": 800.0,
                "delivered_units": 95.0,
            }
        )

    _responder.register_field_semantics(
        iri="urn:supplier:submodel:capacity#value",
        model_version=str(_state["model_version"]),
        metadata={
            "unit": str(_state["unit"]),
            "time_base": str(_state["time_base"]),
            "boundary_definition": "net_production",
            "sign_convention": "positive_outflow",
            "aggregation_window": "instantaneous",
        },
    )
    return {"injected": req.mode, "state": dict(_state)}
