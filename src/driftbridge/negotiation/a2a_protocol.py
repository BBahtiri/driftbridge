"""A2A v1.2 Agent Card, JSON-RPC 2.0 scoped semantic queries, and HMAC cryptographic attestation."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import BaseModel, Field

from driftbridge.core.models import MappingRecord, ValueType, utc_now
from driftbridge.negotiation.privacy_budget import PrivacyBudgetTracker, validate_scopes

if TYPE_CHECKING:
    from driftbridge.negotiation.responder import PartnerSemanticResponder


class AgentCard(BaseModel):
    """A2A v1.2 discovery card declaring scoped semantic responder capabilities."""

    protocol_version: Literal["1.2"] = "1.2"
    agent_id: str
    name: str
    endpoint_url: str
    skills: list[str] = Field(default_factory=lambda: ["semantic_metadata_query"])
    auth_scheme: str = "hmac-sha256-attestation"
    key_id: str = "partner-key-v1"


class SemanticQueryRequest(BaseModel):
    """Scoped partial-disclosure query targeting a single drifted IRI."""

    iri: str
    scopes: list[str]
    session_id: str = Field(default_factory=lambda: f"sess-{uuid.uuid4().hex[:10]}")
    nonce: str = Field(default_factory=lambda: uuid.uuid4().hex[:16])


class SignedSemanticAttestation(BaseModel):
    """Partner-signed semantic attestation over strictly scoped fields of one IRI."""

    attestation_id: str = Field(default_factory=lambda: f"att-{uuid.uuid4().hex[:12]}")
    agent_id: str
    key_id: str = "partner-key-v1"
    iri: str
    model_version: str
    disclosed_fields: dict[str, str]
    disclosure_cost: int = Field(..., ge=0)
    timestamp: datetime = Field(default_factory=utc_now)
    nonce: str
    signature: str


def _canonical_attestation_bytes(att: SignedSemanticAttestation) -> bytes:
    payload = {
        "attestation_id": att.attestation_id,
        "agent_id": att.agent_id,
        "key_id": att.key_id,
        "iri": att.iri,
        "model_version": att.model_version,
        "disclosed_fields": att.disclosed_fields,
        "timestamp": att.timestamp.isoformat(),
        "nonce": att.nonce,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_attestation(
    *,
    agent_id: str,
    iri: str,
    model_version: str,
    disclosed_fields: dict[str, str],
    disclosure_cost: int,
    nonce: str,
    signing_secret: str,
    key_id: str = "partner-key-v1",
    attestation_id: str | None = None,
    timestamp: datetime | None = None,
) -> SignedSemanticAttestation:
    """Create an HMAC-SHA256 signed partner semantic attestation."""
    unsigned = SignedSemanticAttestation(
        attestation_id=attestation_id or f"att-{uuid.uuid4().hex[:12]}",
        agent_id=agent_id,
        key_id=key_id,
        iri=iri,
        model_version=model_version,
        disclosed_fields=dict(disclosed_fields),
        disclosure_cost=disclosure_cost,
        timestamp=timestamp or utc_now(),
        nonce=nonce,
        signature="",
    )
    sig = hmac.new(
        signing_secret.encode("utf-8"),
        _canonical_attestation_bytes(unsigned),
        hashlib.sha256,
    ).hexdigest()
    return unsigned.model_copy(update={"signature": sig})


def verify_attestation(att: SignedSemanticAttestation, signing_secret: str) -> bool:
    """Verify an HMAC-SHA256 partner attestation in constant time."""
    expected = hmac.new(
        signing_secret.encode("utf-8"),
        _canonical_attestation_bytes(att),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(att.signature, expected)


class A2ASemanticNegotiator:
    """Client executing staged partial-disclosure A2A v1.2 queries over in-process or HTTP JSON-RPC."""

    def __init__(
        self,
        *,
        responder: PartnerSemanticResponder | None = None,
        endpoint_url: str | None = None,
        http_client: Any | None = None,
    ) -> None:
        if responder is None and endpoint_url is None:
            raise ValueError("Provide either an in-process responder or an HTTP endpoint_url.")
        self._responder = responder
        self._endpoint_url = endpoint_url
        self._http_client = http_client

    def discover_agent_card(self) -> AgentCard:
        if self._responder is not None:
            return self._responder.get_agent_card()
        assert self._endpoint_url is not None
        base = self._endpoint_url.rsplit("/a2a", 1)[0].rstrip("/")
        url = f"{base}/.well-known/agent-card.json"
        if self._http_client is not None:
            resp = self._http_client.get(url)
            resp.raise_for_status()
            return AgentCard.model_validate(resp.json())
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            return AgentCard.model_validate(resp.json())

    def query_semantics(
        self,
        *,
        iri: str,
        scopes: list[str],
        budget: PrivacyBudgetTracker,
        session_id: str | None = None,
    ) -> SignedSemanticAttestation:
        valid_scopes = validate_scopes(scopes)
        # Check and reserve client privacy budget BEFORE dispatching request
        budget.consume(valid_scopes, iri=iri)
        sess = session_id or f"sess-{uuid.uuid4().hex[:10]}"
        nonce = uuid.uuid4().hex[:16]

        if self._responder is not None:
            att = self._responder.handle_query(
                iri=iri,
                scopes=valid_scopes,
                session_id=sess,
                nonce=nonce,
            )
        else:
            assert self._endpoint_url is not None
            rpc_body = {
                "jsonrpc": "2.0",
                "id": nonce,
                "method": "driftbridge/semantic.query",
                "params": {
                    "iri": iri,
                    "scopes": valid_scopes,
                    "session_id": sess,
                    "nonce": nonce,
                },
            }
            if self._http_client is not None:
                resp = self._http_client.post(self._endpoint_url, json=rpc_body)
                resp.raise_for_status()
                data = resp.json()
            else:
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(self._endpoint_url, json=rpc_body)
                    resp.raise_for_status()
                    data = resp.json()

            if "error" in data and data["error"] is not None:
                err = data["error"]
                raise RuntimeError(f"A2A JSON-RPC error {err.get('code')}: {err.get('message')}")
            att = SignedSemanticAttestation.model_validate(data["result"])

        # Replay & IRI-substitution protection (Important #7)
        if att.nonce != nonce:
            raise ValueError(
                f"Attestation nonce mismatch (possible replay): expected {nonce!r}, got {att.nonce!r}."
            )
        if att.iri != iri:
            raise ValueError(
                f"Attestation IRI mismatch: expected {iri!r}, got {att.iri!r}."
            )
        return att

    def negotiate_staged(
        self,
        current: MappingRecord,
        *,
        initial_scopes: list[str],
        budget: PrivacyBudgetTracker,
        session_id: str | None = None,
    ) -> SignedSemanticAttestation:
        """Minimal-disclosure staged querying: ask cheap core scopes first, escalate only if unchanged."""
        sess = session_id or budget.session_id
        stage1_scopes = validate_scopes(initial_scopes or ["unit", "time_base"])
        att = self.query_semantics(
            iri=current.source_iri,
            scopes=stage1_scopes,
            budget=budget,
            session_id=sess,
        )

        # Check whether Stage 1 already explains the drift
        disclosed = att.disclosed_fields
        explained = False
        if "unit" in disclosed and disclosed["unit"] != current.source_unit:
            explained = True
        if "sign_convention" in disclosed and disclosed["sign_convention"] != current.sign_convention:
            explained = True
        if "iri_canonical" in disclosed and (
            disclosed["iri_canonical"] != current.source_iri
            or (
                current.expected_context_iri is not None
                and disclosed["iri_canonical"] != current.expected_context_iri
            )
            or current.value_type == ValueType.CATEGORICAL
        ):
            explained = True
        if (
            "model_version" in disclosed
            and disclosed["model_version"] != current.source_model_version
            and "unit" in disclosed
        ):
            explained = True

        if explained:
            return att

        # Stage 2: Check conceptual boundary definition if budget allows (only stop if key present & changed)
        if "boundary_definition" not in disclosed and budget.remaining >= 2:
            att = self.query_semantics(
                iri=current.source_iri,
                scopes=["boundary_definition"],
                budget=budget,
                session_id=sess,
            )
            if (
                "boundary_definition" in att.disclosed_fields
                and att.disclosed_fields["boundary_definition"] != current.boundary_definition
            ):
                return att

        # Stage 3: Check aggregation window if budget allows (only stop if key present & changed)
        if "aggregation_window" not in att.disclosed_fields and budget.remaining >= 1:
            att = self.query_semantics(
                iri=current.source_iri,
                scopes=["aggregation_window"],
                budget=budget,
                session_id=sess,
            )
            if (
                "aggregation_window" in att.disclosed_fields
                and att.disclosed_fields["aggregation_window"] != current.aggregation_window
            ):
                return att

        # Stage 4: Fallback sign_convention check if not yet queried
        if "sign_convention" not in att.disclosed_fields and budget.remaining >= 1:
            att = self.query_semantics(
                iri=current.source_iri,
                scopes=["sign_convention"],
                budget=budget,
                session_id=sess,
            )

        return att
