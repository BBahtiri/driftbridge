"""Unit tests for BaSyx AAS v3.1.2, FIWARE NGSI-LD, and MCP FastMCP adapters (Task 7)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from basyx.aas import model as aas_model

from driftbridge.adapters.aas_basyx import (
    DRIFTBRIDGE_SEMANTIC_STATUS_QUALIFIER,
    BaSyxAASAdapter,
    PropertySpec,
)
from driftbridge.adapters.mcp_server import create_mcp_server
from driftbridge.adapters.ngsi_ld import NgsiLdAdapter
from driftbridge.core.models import MappingRecord, MappingStatus, SignalObservation
from driftbridge.core.sentinel import UNKNOWN_SEMANTIC_VALUE_TYPE, UnknownSemanticValue


def test_basyx_aas_roundtrip_and_quarantine_qualifier() -> None:
    adapter = BaSyxAASAdapter()
    submodel = adapter.build_supplier_submodel(
        asset_id="urn:supplier:plant-01",
        properties={
            "capacity": PropertySpec(
                semantic_id="urn:supplier:submodel:capacity#value",
                value=800.0,
                unit="{units}/(8.h)",
            ),
            "category": PropertySpec(
                semantic_id="urn:supplier:submodel:category#value",
                value="CNC_MILLING",
                unit="{nominal}",
            ),
        },
        model_version="1.0.0",
    )
    assert isinstance(submodel, aas_model.Submodel)
    assert submodel.administration is not None
    assert submodel.administration.version == "1"
    assert submodel.administration.revision == "0"

    obs = adapter.extract_observation(
        submodel=submodel,
        property_id_short="capacity",
        mapping_id="supplier:capacity",
        reference_signals={"delivered_units": 95.0},
    )
    assert obs.raw_value == 800.0
    assert obs.source_iri == "urn:supplier:submodel:capacity#value"
    assert obs.source_model_version == "1.0.0"
    assert obs.source_unit == "{units}/(8.h)"
    assert obs.reference_signals == {"delivered_units": 95.0}

    target_sm = adapter.build_supplier_submodel(
        asset_id="urn:assembler:plant-02",
        properties={},
        model_version="1.0.0",
    )
    healthy_prop = adapter.apply_translation_to_submodel(target_sm, "hourly_throughput", 100.0)
    assert healthy_prop.value == 100.0

    sentinel = UnknownSemanticValue(
        mapping_id="supplier:capacity",
        status=MappingStatus.QUARANTINED,
        reason="Detected unannounced shift-to-hour change",
        quarantined_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
    )
    q_prop = adapter.apply_translation_to_submodel(target_sm, "hourly_throughput", sentinel)
    assert q_prop.value is None
    qualifiers = {q.type: q.value for q in q_prop.qualifier}
    assert qualifiers.get(DRIFTBRIDGE_SEMANTIC_STATUS_QUALIFIER) == "QUARANTINED_BOTTOM"


def test_ngsi_ld_detects_iri_context_collision() -> None:
    adapter = NgsiLdAdapter()

    entity_mfg = {
        "id": "urn:ngsi-ld:WorkCell:001",
        "type": "WorkCell",
        "@context": {
            "category": "https://smartdatamodels.org/dataModel.Manufacturing/category",
        },
        "category": {"type": "Property", "value": "CNC_MILLING"},
    }
    entity_bldg = {
        "id": "urn:ngsi-ld:WorkCell:001",
        "type": "WorkCell",
        "@context": {
            "category": "https://smartdatamodels.org/dataModel.Building/category",
        },
        "category": {"type": "Property", "value": "CNC_MILLING"},
    }

    iri_mfg = adapter.expand_attribute_iri(entity_mfg, "category")
    iri_bldg = adapter.expand_attribute_iri(entity_bldg, "category")
    assert iri_mfg == "https://smartdatamodels.org/dataModel.Manufacturing/category"
    assert iri_bldg == "https://smartdatamodels.org/dataModel.Building/category"
    assert iri_mfg != iri_bldg

    obs = adapter.extract_observation(entity_bldg, "category", mapping_id="supplier:category")
    assert obs.raw_value == "CNC_MILLING"
    assert obs.context_iri == iri_bldg
    assert obs.source_iri == iri_bldg

    healthy_wrapped = adapter.wrap_translated_entity("urn:ngsi-ld:Plan:01", "category", "CNC_MILLING")
    assert healthy_wrapped["category"]["value"] == "CNC_MILLING"

    sentinel = UnknownSemanticValue(
        mapping_id="supplier:category",
        status=MappingStatus.QUARANTINED,
        reason="Orion-LD @context IRI collision on category",
    )
    q_wrapped = adapter.wrap_translated_entity("urn:ngsi-ld:Plan:01", "category", sentinel)
    assert q_wrapped["category"]["value"]["@type"] == UNKNOWN_SEMANTIC_VALUE_TYPE
    assert q_wrapped["category"]["value"]["symbol"] == "⊥"


class _StubSidecar:
    """Minimal SidecarProtocol implementation verifying MCP adapter isolation."""

    def __init__(self) -> None:
        self._rec = MappingRecord(
            mapping_id="supplier:capacity",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            status=MappingStatus.QUARANTINED,
        )

    def process_observation(
        self, obs: SignalObservation, auto_repair: bool = True, budget: Any | None = None
    ) -> dict[str, Any]:
        sentinel = UnknownSemanticValue(mapping_id=obs.mapping_id, reason="Quarantined")
        return sentinel.to_mcp_payload()

    def get_mapping_status(self, mapping_id: str) -> MappingRecord | None:
        return self._rec if mapping_id == self._rec.mapping_id else None

    def list_mappings(self, status: MappingStatus | None = None) -> list[MappingRecord]:
        if status is None or self._rec.status == status:
            return [self._rec]
        return []

    def list_quarantined_mappings(self) -> list[MappingRecord]:
        return [self._rec]

    def inspect_provenance(self, mapping_id: str) -> list[Any]:
        return [{"mapping_id": mapping_id, "action": "TRANSITION_QUARANTINED"}]

    def request_repair(self, mapping_id: str, budget: Any | None = None) -> dict[str, Any]:
        return {"mapping_id": mapping_id, "verdict": "ESCALATE_HUMAN"}

    def approve_repair(self, mapping_id: str, steward: str) -> MappingRecord:
        self._rec = self._rec.model_copy(update={"status": MappingStatus.ACTIVE, "version": 2})
        return self._rec

    def reject_repair(self, mapping_id: str, steward: str, reason: str) -> MappingRecord:
        self._rec = self._rec.model_copy(update={"status": MappingStatus.QUARANTINED})
        return self._rec


def test_mcp_server_exposes_all_7_tools_and_handles_quarantine() -> None:
    import asyncio
    import json

    stub = _StubSidecar()
    mcp = create_mcp_server(stub)

    expected_tools = {
        "translate_signal",
        "get_mapping_status",
        "list_quarantined_mappings",
        "inspect_provenance",
        "request_repair",
        "approve_pending_repair",
        "reject_pending_repair",
    }
    tools = asyncio.run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    assert expected_tools.issubset(tool_names)

    resources = asyncio.run(mcp.list_resources())
    templates = asyncio.run(mcp.list_resource_templates())
    uris = {str(r.uri) for r in resources} | {str(t.uri_template) for t in templates}
    assert "driftbridge://registry/mappings" in uris
    assert "driftbridge://provenance/{mapping_id}" in uris

    result = asyncio.run(
        mcp.call_tool(
            "translate_signal",
            {
                "mapping_id": "supplier:capacity",
                "raw_value": 100.0,
                "source_iri": "urn:supplier:capacity",
            },
        )
    )
    # MCP 2.x call_tool returns a CallToolResult object
    if getattr(result, "structuredContent", None):
        payload = result.structuredContent
    else:
        payload = json.loads(result.content[0].text)
    assert payload["is_quarantined"] is True
    assert payload["value"] is None
    assert payload["semantic_value"]["symbol"] == "⊥"
