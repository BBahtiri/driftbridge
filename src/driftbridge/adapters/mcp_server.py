"""MCP 2.x Server adapter exposing DriftBridge tools and resources over stateless Streamable HTTP/stdio."""

from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver import MCPServer

from driftbridge.core.models import SidecarProtocol, SignalObservation


def _serialize(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, list):
        return [_serialize(item) for item in obj]
    return obj


def create_mcp_server(sidecar: SidecarProtocol) -> MCPServer:
    """Create an MCPServer (mcp 2.x) exposing DriftBridge runtime tools and registry resources."""
    server = MCPServer(
        name="driftbridge",
        instructions=(
            "DriftBridge LCIM-5 semantic-drift governance server. Always inspect "
            "is_quarantined and semantic_value (⊥) before acting on translated signals."
        ),
    )

    @server.tool()
    def translate_signal(
        mapping_id: str,
        raw_value: float | str,
        source_iri: str,
        source_model_version: str = "1.0.0",
        source_unit: str | None = None,
        context_iri: str | None = None,
        reference_signals: dict[str, float] | None = None,
        auto_repair: bool = True,
    ) -> dict[str, Any]:
        """Translate a federated twin signal through DriftBridge; emits ⊥ when quarantined."""
        obs = SignalObservation(
            mapping_id=mapping_id,
            raw_value=raw_value,
            source_iri=source_iri,
            source_model_version=source_model_version,
            source_unit=source_unit,
            context_iri=context_iri,
            reference_signals=dict(reference_signals or {}),
        )
        res = sidecar.process_observation(obs, auto_repair=auto_repair)
        data = _serialize(res)
        if isinstance(data, dict) and "quarantined" in data:
            return {
                "is_quarantined": data["quarantined"],
                "value": data["value"],
                "semantic_value": data["sentinel_json_ld"],
                "status": data["status"],
                "mapping_version": data["mapping_version"],
                "disclosure_units_used": data.get("disclosure_units_used", 0),
            }
        return data

    @server.tool()
    def get_mapping_status(mapping_id: str) -> dict[str, Any]:
        """Fetch latest versioned mapping record and lifecycle status."""
        rec = sidecar.get_mapping_status(mapping_id)
        if rec is None:
            return {"found": False, "mapping_id": mapping_id}
        return {"found": True, "mapping": _serialize(rec)}

    @server.tool()
    def list_quarantined_mappings() -> dict[str, Any]:
        """List all mappings currently in QUARANTINED or PENDING_APPROVAL state."""
        items = sidecar.list_quarantined_mappings()
        return {"count": len(items), "mappings": _serialize(items)}

    @server.tool()
    def inspect_provenance(mapping_id: str) -> dict[str, Any]:
        """Inspect PROV-O audit trail events for a semantic mapping."""
        events = sidecar.inspect_provenance(mapping_id)
        return {"mapping_id": mapping_id, "events": _serialize(events)}

    @server.tool()
    def request_repair(mapping_id: str) -> dict[str, Any]:
        """Trigger scoped A2A negotiation and neuro-symbolic acceptance gating for a drifted mapping."""
        decision = sidecar.request_repair(mapping_id)
        return _serialize(decision)

    @server.tool()
    def approve_pending_repair(mapping_id: str, steward: str) -> dict[str, Any]:
        """Approve a human-escalated (PENDING_APPROVAL) mapping repair as steward."""
        promoted = sidecar.approve_repair(mapping_id, steward=steward)
        return {"approved": True, "mapping": _serialize(promoted)}

    @server.tool()
    def reject_pending_repair(mapping_id: str, steward: str, reason: str) -> dict[str, Any]:
        """Reject a human-escalated mapping repair and retain quarantine (⊥)."""
        rejected = sidecar.reject_repair(mapping_id, steward=steward, reason=reason)
        return {"rejected": True, "mapping": _serialize(rejected)}

    @server.resource("driftbridge://registry/mappings")
    def resource_mappings() -> str:
        """All latest semantic mappings in the DriftBridge registry as JSON."""
        return json.dumps(_serialize(sidecar.list_mappings()), indent=2)

    @server.resource("driftbridge://provenance/{mapping_id}")
    def resource_provenance(mapping_id: str) -> str:
        """PROV-O audit events for a specific mapping_id as JSON."""
        return json.dumps(_serialize(sidecar.inspect_provenance(mapping_id)), indent=2)

    return server
