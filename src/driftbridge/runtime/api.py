"""FastAPI HTTP server exposing the DriftBridge sidecar REST API."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from driftbridge import __version__
from driftbridge.core.models import MappingRecord, MappingStatus, SignalObservation
from driftbridge.runtime.sidecar import DriftBridgeSidecar


class _ApprovalRequest(BaseModel):
    steward: str


class _RejectionRequest(BaseModel):
    steward: str
    reason: str = "Rejected by human steward"


def create_sidecar_app(sidecar: DriftBridgeSidecar) -> FastAPI:
    """Build a FastAPI application wrapping a DriftBridgeSidecar instance."""
    app = FastAPI(
        title="DriftBridge Sidecar API",
        version=__version__,
        description="LCIM Level 5 Runtime Semantic-Drift Detection, Quarantine (⊥), and Governed Repair",
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mappings_total": len(sidecar.list_mappings()),
            "quarantined_count": len(sidecar.list_quarantined_mappings()),
        }

    @app.get("/mappings")
    def list_mappings(status: MappingStatus | None = None) -> list[dict[str, Any]]:
        return [m.model_dump(mode="json") for m in sidecar.list_mappings(status=status)]

    @app.post("/mappings")
    def register_mapping(record: MappingRecord) -> dict[str, Any]:
        try:
            stored = sidecar.register_mapping(record, actor=record.created_by)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return stored.model_dump(mode="json")

    @app.post("/translate")
    def translate(obs: SignalObservation, auto_repair: bool = True) -> dict[str, Any]:
        try:
            resp = sidecar.process_observation(obs, auto_repair=auto_repair)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return resp.model_dump(mode="json")

    @app.get("/quarantined")
    def list_quarantined() -> list[dict[str, Any]]:
        return [m.model_dump(mode="json") for m in sidecar.list_quarantined_mappings()]

    @app.post("/repairs/{mapping_id:path}/request")
    def request_repair(mapping_id: str) -> dict[str, Any]:
        try:
            decision = sidecar.request_repair(mapping_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return decision.model_dump(mode="json")

    @app.post("/repairs/{mapping_id:path}/approve")
    def approve_repair(mapping_id: str, body: _ApprovalRequest) -> dict[str, Any]:
        try:
            promoted = sidecar.approve_repair(mapping_id, steward=body.steward)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return promoted.model_dump(mode="json")

    @app.post("/repairs/{mapping_id:path}/reject")
    def reject_repair(mapping_id: str, body: _RejectionRequest) -> dict[str, Any]:
        try:
            rec = sidecar.reject_repair(mapping_id, steward=body.steward, reason=body.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return rec.model_dump(mode="json")

    @app.get("/provenance/{mapping_id:path}")
    def inspect_provenance(mapping_id: str) -> list[dict[str, Any]]:
        return [ev.model_dump(mode="json") for ev in sidecar.inspect_provenance(mapping_id)]

    return app
