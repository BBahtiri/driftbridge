"""Containerized Company A: Supplier Twin serving BaSyx AAS + Catena-X SAMM 2.2.0 telemetry & A2A v1.2 responder."""

from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from driftbridge import __version__
from driftbridge.adapters.aas_basyx import BaSyxAASAdapter, PropertySpec
from driftbridge.adapters.samm_catenax import SammAspectAdapter
from driftbridge.negotiation.responder import PartnerSemanticResponder

_SECRET = os.environ.get("DRIFTBRIDGE_PARTNER_SECRET", "driftbridge-shared-secret")

app = FastAPI(
    title="Company A — Supplier AAS/SAMM Twin & A2A Semantic Responder",
    version=__version__,
)
_aas = BaSyxAASAdapter()
_samm = SammAspectAdapter()

_AAS_IRI = "urn:supplier:submodel:capacity#value"
_SAMM_IRI = "urn:samm:io.catenax.week_based_capacity_group#maximumCapacity"

_state: dict[str, Any] = {
    "unit": "{units}/(8.h)",
    "time_base": "8h",
    "capacity_raw": 800.0,
    "delivered_units": 95.0,
    "model_version": "1.0.0",
    "boundary_definition": "net_production",
    "samm_aspect_urn": "urn:samm:io.catenax.week_based_capacity_group:2.0.0#WeekBasedCapacityGroup",
    "samm_unit": "{units}/(8.h)",
    "samm_version": "2.0.0",
    "samm_raw": 800.0,
    "samm_delivered": 95.0,
}

_responder = PartnerSemanticResponder(
    agent_id="urn:agent:company-a-supplier",
    name="Company A Supplier Semantic Responder",
    signing_secret=_SECRET,
    endpoint_url="http://supplier-aas:8001/a2a",
)


def _sync_responder() -> None:
    _responder.register_field_semantics(
        iri=_AAS_IRI,
        model_version=str(_state["model_version"]),
        metadata={
            "unit": str(_state["unit"]),
            "time_base": str(_state["time_base"]),
            "boundary_definition": str(_state["boundary_definition"]),
            "sign_convention": "positive_outflow",
            "aggregation_window": "instantaneous",
        },
    )
    _responder.register_field_semantics(
        iri=_SAMM_IRI,
        model_version=str(_state["samm_version"]),
        metadata={
            "unit": str(_state["samm_unit"]),
            "model_version": str(_state["samm_version"]),
            "boundary_definition": "net_production",
            "sign_convention": "positive_outflow",
            "aggregation_window": "instantaneous",
        },
    )


_sync_responder()
app.include_router(_responder.create_router())


class DriftInjectionRequest(BaseModel):
    mode: str = "shift_to_hour"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "company": "supplier-a", "version": __version__}


@app.get("/aas/telemetry")
def get_telemetry() -> dict[str, Any]:
    """Emit current Supplier capacity observation extracted from a real BaSyx AAS v3.1.2 Submodel."""
    sm = _aas.build_supplier_submodel(
        asset_id="urn:supplier:plant-01",
        properties={
            "capacity": PropertySpec(
                semantic_id=_AAS_IRI,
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


@app.get("/samm/telemetry")
def get_samm_telemetry() -> dict[str, Any]:
    """Emit current Supplier capacity observation extracted from a Catena-X SAMM 2.2.0 Aspect payload."""
    payload = _samm.build_aspect_payload(
        aspect_urn=str(_state["samm_aspect_urn"]),
        property_name="maximumCapacity",
        value=float(_state["samm_raw"]),
        unit=str(_state["samm_unit"]),
    )
    obs = _samm.extract_observation(
        payload,
        property_name="maximumCapacity",
        mapping_id="catenax:week_capacity->oem:hourly_capacity",
        reference_signals={"delivered_units": float(_state["samm_delivered"])},
        include_unit_tag=True,
    )
    return obs.model_dump(mode="json")


@app.post("/inject-drift")
def inject_drift(req: DriftInjectionRequest) -> dict[str, Any]:
    """Inject unannounced semantic drift, SAMM bump, boundary shift, physical outage, or reset."""
    if req.mode == "shift_to_hour":
        _state.update(
            {
                "unit": "{units}/h",
                "time_base": "1h",
                "capacity_raw": 100.0,
                "delivered_units": 95.0,
            }
        )
    elif req.mode == "boundary_shift":
        # Non-unit conceptual boundary shift (+25% planned maintenance included) -> ESCALATE_HUMAN!
        base_raw = 100.0 if _state["unit"] == "{units}/h" else 800.0
        _state.update(
            {
                "capacity_raw": base_raw * 1.25,
                "delivered_units": 95.0,
                "boundary_definition": "gross_including_maintenance",
            }
        )
    elif req.mode == "samm_version_bump":
        _state.update(
            {
                "samm_aspect_urn": "urn:samm:io.catenax.week_based_capacity_group:3.0.0#WeekBasedCapacityGroup",
                "samm_unit": "{units}/h",
                "samm_version": "3.0.0",
                "samm_raw": 100.0,
                "samm_delivered": 95.0,
            }
        )
    elif req.mode == "physical_outage":
        base_raw = 100.0 if _state["unit"] == "{units}/h" else 800.0
        _state.update(
            {
                "capacity_raw": base_raw * 0.125,
                "delivered_units": 95.0 * 0.125,
            }
        )
    elif req.mode == "reset":
        _state.update(
            {
                "unit": "{units}/(8.h)",
                "time_base": "8h",
                "capacity_raw": 800.0,
                "delivered_units": 95.0,
                "model_version": "1.0.0",
                "boundary_definition": "net_production",
                "samm_aspect_urn": "urn:samm:io.catenax.week_based_capacity_group:2.0.0#WeekBasedCapacityGroup",
                "samm_unit": "{units}/(8.h)",
                "samm_version": "2.0.0",
                "samm_raw": 800.0,
                "samm_delivered": 95.0,
            }
        )

    _sync_responder()
    return {"injected": req.mode, "state": dict(_state)}
