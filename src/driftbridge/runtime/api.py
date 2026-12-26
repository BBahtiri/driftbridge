"""FastAPI HTTP server exposing the DriftBridge sidecar REST API with optional RBAC."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from driftbridge import __version__
from driftbridge.core.models import MappingRecord, MappingStatus, SignalObservation
from driftbridge.runtime.auth import AuthManager, AuthRole
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.runtime.steward_ui import render_steward_console_html
from driftbridge.runtime.telemetry import PROMETHEUS_CONTENT_TYPE, resolve_traceparent


class _ApprovalRequest(BaseModel):
    steward: str = "steward"


class _RejectionRequest(BaseModel):
    steward: str = "steward"
    reason: str = "Rejected by human steward"


def create_sidecar_app(
    sidecar: DriftBridgeSidecar,
    *,
    auth_manager: AuthManager | None = None,
    close_on_shutdown: bool = False,
) -> FastAPI:
    """Build a FastAPI application wrapping a DriftBridgeSidecar instance."""
    auth = auth_manager or AuthManager(enabled=False)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if close_on_shutdown:
                sidecar.close()

    app = FastAPI(
        title="DriftBridge Sidecar API",
        version=__version__,
        description="LCIM Level 5 Runtime Semantic-Drift Detection, Quarantine (⊥), and Governed Repair",
        lifespan=_lifespan,
    )

    @app.middleware("http")
    async def _traceparent_middleware(request: Request, call_next: Any) -> Response:
        tp = resolve_traceparent(request.headers.get("traceparent"))
        request.state.traceparent = tp
        response: Response = await call_next(request)
        response.headers["traceparent"] = tp
        return response

    @app.get("/ui", response_class=HTMLResponse)
    def steward_console_ui() -> HTMLResponse:
        return HTMLResponse(content=render_steward_console_html())

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "auth_enabled": auth.enabled,
            "mappings_total": len(sidecar.list_mappings()),
            "quarantined_count": len(sidecar.list_quarantined_mappings()),
            "pending_approvals": len(sidecar.list_pending_repairs()),
            "metrics": sidecar.metrics.snapshot_summary(),
        }

    @app.get("/metrics")
    def prometheus_metrics(request: Request) -> PlainTextResponse:
        auth.enforce(request, AuthRole.VIEWER)
        return PlainTextResponse(
            content=sidecar.render_prometheus_metrics(),
            media_type=PROMETHEUS_CONTENT_TYPE,
        )

    @app.get("/mappings")
    def list_mappings(
        request: Request,
        status: MappingStatus | None = None,
    ) -> list[dict[str, Any]]:
        auth.enforce(request, AuthRole.VIEWER)
        return [m.model_dump(mode="json") for m in sidecar.list_mappings(status=status)]

    @app.post("/mappings")
    def register_mapping(
        record: MappingRecord,
        request: Request,
    ) -> dict[str, Any]:
        principal = auth.enforce(request, AuthRole.OPERATOR)
        actor = principal.principal if principal is not None else record.created_by
        try:
            stored = sidecar.register_mapping(record, actor=actor)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return stored.model_dump(mode="json")

    @app.post("/translate")
    def translate(
        obs: SignalObservation,
        request: Request,
        auto_repair: bool = True,
    ) -> dict[str, Any]:
        auth.enforce(request, AuthRole.OPERATOR)
        tp = getattr(request.state, "traceparent", None)
        try:
            resp = sidecar.process_observation(obs, auto_repair=auto_repair, traceparent=tp)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return resp.model_dump(mode="json")

    @app.get("/quarantined")
    def list_quarantined(request: Request) -> list[dict[str, Any]]:
        auth.enforce(request, AuthRole.VIEWER)
        return [m.model_dump(mode="json") for m in sidecar.list_quarantined_mappings()]

    @app.get("/repairs/pending")
    def list_pending_repairs(request: Request) -> list[dict[str, Any]]:
        auth.enforce(request, AuthRole.VIEWER)
        items: list[dict[str, Any]] = []
        for mid, decision in sidecar.list_pending_repairs().items():
            cur = sidecar.get_mapping_status(mid)
            items.append(
                {
                    "mapping_id": mid,
                    "current_record": cur.model_dump(mode="json") if cur is not None else None,
                    "decision": decision.model_dump(mode="json"),
                }
            )
        return items

    @app.post("/repairs/{mapping_id:path}/request")
    def request_repair(mapping_id: str, request: Request) -> dict[str, Any]:
        auth.enforce(request, AuthRole.OPERATOR)
        try:
            decision = sidecar.request_repair(mapping_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return decision.model_dump(mode="json")

    @app.post("/repairs/{mapping_id:path}/approve")
    def approve_repair(
        mapping_id: str,
        request: Request,
        body: _ApprovalRequest | None = None,
    ) -> dict[str, Any]:
        principal = auth.enforce(request, AuthRole.STEWARD)
        payload = body or _ApprovalRequest()
        # Strictly derive audited steward identity from verified token when auth is enabled!
        steward_actor = principal.principal if principal is not None else payload.steward
        try:
            promoted = sidecar.approve_repair(mapping_id, steward=steward_actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return promoted.model_dump(mode="json")

    @app.post("/repairs/{mapping_id:path}/reject")
    def reject_repair(
        mapping_id: str,
        request: Request,
        body: _RejectionRequest | None = None,
    ) -> dict[str, Any]:
        principal = auth.enforce(request, AuthRole.STEWARD)
        payload = body or _RejectionRequest()
        steward_actor = principal.principal if principal is not None else payload.steward
        try:
            rec = sidecar.reject_repair(mapping_id, steward=steward_actor, reason=payload.reason)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return rec.model_dump(mode="json")

    @app.get("/provenance/{mapping_id:path}")
    def inspect_provenance(mapping_id: str, request: Request) -> list[dict[str, Any]]:
        auth.enforce(request, AuthRole.VIEWER)
        return [ev.model_dump(mode="json") for ev in sidecar.inspect_provenance(mapping_id)]

    return app
