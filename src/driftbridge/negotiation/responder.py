"""Partner Semantic Responder serving scoped A2A v1.2 metadata under partial disclosure."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from driftbridge.negotiation.a2a_protocol import (
    AgentCard,
    SignedSemanticAttestation,
    sign_attestation,
)
from driftbridge.negotiation.privacy_budget import (
    ALLOWED_SCOPES,
    PrivacyBudgetExceededError,
    PrivacyBudgetTracker,
    ScopeViolationError,
    validate_scopes,
)


class _JsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any]


class PartnerSemanticResponder:
    """Answers strictly scoped semantic metadata queries without exposing proprietary ontologies."""

    def __init__(
        self,
        *,
        agent_id: str,
        name: str,
        signing_secret: str,
        endpoint_url: str = "http://localhost:8001/a2a",
        key_id: str = "partner-key-v1",
        max_session_budget: int = 6,
        max_sessions: int = 256,
    ) -> None:
        self.agent_id = agent_id
        self.name = name
        self._signing_secret = signing_secret
        self.endpoint_url = endpoint_url
        self.key_id = key_id
        self._max_session_budget = max_session_budget
        self._max_sessions = max_sessions
        self._semantics: dict[str, tuple[str, dict[str, str]]] = {}
        self._session_budgets: OrderedDict[str, PrivacyBudgetTracker] = OrderedDict()
        self._session_disclosed: dict[tuple[str, str], dict[str, str]] = {}

    def register_field_semantics(
        self,
        *,
        iri: str,
        model_version: str,
        metadata: dict[str, str],
    ) -> None:
        """Register partner-owned semantics for a single IRI (only ALLOWED_SCOPES are ever disclosed)."""
        clean_meta = {k: str(v) for k, v in metadata.items() if k in ALLOWED_SCOPES}
        clean_meta.setdefault("model_version", model_version)
        clean_meta.setdefault("iri_canonical", iri)
        self._semantics[iri] = (model_version, clean_meta)

    def get_agent_card(self) -> AgentCard:
        return AgentCard(
            agent_id=self.agent_id,
            name=self.name,
            endpoint_url=self.endpoint_url,
            skills=["semantic_metadata_query", "attest_field_semantics"],
            key_id=self.key_id,
        )

    def handle_query(
        self,
        *,
        iri: str,
        scopes: list[str],
        session_id: str = "default",
        nonce: str | None = None,
    ) -> SignedSemanticAttestation:
        valid_scopes = validate_scopes(scopes)
        if iri not in self._semantics:
            raise KeyError(f"Unknown partner semantic IRI: {iri!r}")

        if session_id in self._session_budgets:
            tracker = self._session_budgets[session_id]
            self._session_budgets.move_to_end(session_id)
        else:
            while len(self._session_budgets) >= self._max_sessions:
                evicted_sess, _ = self._session_budgets.popitem(last=False)
                for key in [k for k in self._session_disclosed if k[0] == evicted_sess]:
                    del self._session_disclosed[key]
            tracker = PrivacyBudgetTracker(
                max_budget=self._max_session_budget,
                session_id=session_id,
            )
            self._session_budgets[session_id] = tracker

        cost = tracker.consume(valid_scopes, iri=iri)

        model_version, full_allowed = self._semantics[iri]
        cumulative = self._session_disclosed.setdefault((session_id, iri), {})
        for scope in valid_scopes:
            if scope in full_allowed:
                cumulative[scope] = full_allowed[scope]

        return sign_attestation(
            agent_id=self.agent_id,
            iri=iri,
            model_version=model_version,
            disclosed_fields=dict(cumulative),
            disclosure_cost=cost,
            nonce=nonce or uuid.uuid4().hex[:16],
            signing_secret=self._signing_secret,
            key_id=self.key_id,
        )

    def create_router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/.well-known/agent-card.json")
        def agent_card() -> dict[str, Any]:
            return self.get_agent_card().model_dump(mode="json")

        @router.post("/a2a")
        def jsonrpc_endpoint(req: _JsonRpcRequest) -> dict[str, Any]:
            if req.method != "driftbridge/semantic.query":
                return {
                    "jsonrpc": "2.0",
                    "id": req.id,
                    "error": {"code": -32601, "message": f"Method not found: {req.method}"},
                }
            try:
                att = self.handle_query(
                    iri=str(req.params["iri"]),
                    scopes=list(req.params["scopes"]),
                    session_id=str(req.params.get("session_id", "default")),
                    nonce=req.params.get("nonce"),
                )
                return {
                    "jsonrpc": "2.0",
                    "id": req.id,
                    "result": att.model_dump(mode="json"),
                }
            except (ScopeViolationError, PrivacyBudgetExceededError) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req.id,
                    "error": {"code": -32001, "message": str(exc)},
                }
            except KeyError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req.id,
                    "error": {"code": -32002, "message": str(exc)},
                }

        return router
