"""Live MCP 2.x client<->server AI agent safety demo proving actuation halts on ⊥ and resumes after repair."""

from __future__ import annotations

import json
from typing import Any

import anyio
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams
from pydantic import BaseModel, Field

from driftbridge.adapters.mcp_server import create_mcp_server
from driftbridge.core.models import ImpactLevel, MappingRecord
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.sidecar import DriftBridgeSidecar


class McpAgentStep(BaseModel):
    """Single step observed by the MCP AI scheduling agent."""

    step: int
    raw_value: float
    mapping_version: int
    is_quarantined: bool
    symbol: str | None = None
    translated_value: float | None = None
    agent_action: str
    scheduled_allocation: float | None = None


class McpAgentDemoReport(BaseModel):
    """Structured summary of the live MCP 2.x JSON-RPC agent safety demo."""

    tools_discovered: list[str] = Field(default_factory=list)
    steps: list[McpAgentStep] = Field(default_factory=list)
    corrupted_actuations: int = 0
    quarantined_halts: int = 0
    quarantined_count_before_repair: int = 0
    repair_verdict: str = ""
    promoted_version: int = 1
    resumed_allocation: float | None = None
    provenance_event_count: int = 0


def _decode_tool_result(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str) and text.strip():
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
    raise RuntimeError("MCP tool result contained no decodable JSON payload.")


async def run_mcp_agent_demo() -> McpAgentDemoReport:
    """Execute a live MCP 2.x JSON-RPC client<->server session demonstrating ⊥ actuation safety."""
    secret = "mcp-live-demo-secret"
    mid = "supplier:capacity->assembler:hourly_throughput"
    iri = "urn:supplier:submodel:capacity#value"

    responder = PartnerSemanticResponder(
        agent_id="urn:agent:mcp-demo-supplier",
        name="Supplier A AAS Twin",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri=iri,
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri=iri,
            target_iri="urn:assembler:planning#hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    mcp_server = create_mcp_server(sidecar)
    lowlevel = mcp_server._lowlevel_server
    init_opts = lowlevel.create_initialization_options()

    steps: list[McpAgentStep] = []
    corrupted_actuations = 0
    quarantined_halts = 0
    quarantined_count_before_repair = 0
    repair_verdict = ""
    promoted_version = 1
    resumed_allocation: float | None = None
    provenance_event_count = 0
    tools_discovered: list[str] = []

    async with create_client_server_memory_streams() as (client_streams, server_streams):
        c_read, c_write = client_streams
        s_read, s_write = server_streams

        async with anyio.create_task_group() as tg:
            tg.start_soon(lowlevel.run, s_read, s_write, init_opts)

            async with ClientSession(c_read, c_write) as session:
                await session.initialize()
                tools_resp = await session.list_tools()
                tools_discovered = sorted(t.name for t in tools_resp.tools)

                # 1. Warm 10 normal ticks over MCP JSON-RPC (800 units/8h -> 100 units/h -> schedule 80.0)
                for step in range(10):
                    raw_res = await session.call_tool(
                        "translate_signal",
                        {
                            "mapping_id": mid,
                            "raw_value": 800.0,
                            "source_iri": iri,
                            "source_model_version": "1.0.0",
                            "reference_signals": {"delivered_units": 95.0},
                            "auto_repair": False,
                        },
                    )
                    data = _decode_tool_result(raw_res)
                    val = float(data["value"])
                    alloc = round(0.80 * val, 2)
                    steps.append(
                        McpAgentStep(
                            step=step,
                            raw_value=800.0,
                            mapping_version=int(data["mapping_version"]),
                            is_quarantined=bool(data["is_quarantined"]),
                            translated_value=val,
                            agent_action="SCHEDULE",
                            scheduled_allocation=alloc,
                        )
                    )

                # 2. Supplier silently switches shift -> hour (raw=100.0, delivered_units=95.0)
                responder.register_field_semantics(
                    iri=iri,
                    model_version="1.0.0",
                    metadata={"unit": "{units}/h", "time_base": "1h"},
                )
                drift_res = await session.call_tool(
                    "translate_signal",
                    {
                        "mapping_id": mid,
                        "raw_value": 100.0,
                        "source_iri": iri,
                        "source_model_version": "1.0.0",
                        "reference_signals": {"delivered_units": 95.0},
                        "auto_repair": False,
                    },
                )
                drift_data = _decode_tool_result(drift_res)
                if drift_data["is_quarantined"]:
                    quarantined_halts += 1
                    symbol = (drift_data.get("semantic_value") or {}).get("symbol", "⊥")
                    steps.append(
                        McpAgentStep(
                            step=10,
                            raw_value=100.0,
                            mapping_version=int(drift_data["mapping_version"]),
                            is_quarantined=True,
                            symbol=str(symbol),
                            translated_value=None,
                            agent_action="HALT_ACTUATION (⊥)",
                            scheduled_allocation=None,
                        )
                    )
                else:
                    corrupted_actuations += 1

                # 3. Agent inspects quarantined mappings and requests governed repair via MCP tools
                q_list = _decode_tool_result(
                    await session.call_tool("list_quarantined_mappings", {})
                )
                quarantined_count_before_repair = int(q_list["count"])

                repair_data = _decode_tool_result(
                    await session.call_tool("request_repair", {"mapping_id": mid})
                )
                repair_verdict = str(repair_data["verdict"])

                # 4. Agent resumes scheduling after v2 promotion
                rec_res = await session.call_tool(
                    "translate_signal",
                    {
                        "mapping_id": mid,
                        "raw_value": 100.0,
                        "source_iri": iri,
                        "source_model_version": "1.0.0",
                        "reference_signals": {"delivered_units": 95.0},
                        "auto_repair": False,
                    },
                )
                rec_data = _decode_tool_result(rec_res)
                promoted_version = int(rec_data["mapping_version"])
                rec_val = float(rec_data["value"])
                resumed_allocation = round(0.80 * rec_val, 2)
                steps.append(
                    McpAgentStep(
                        step=11,
                        raw_value=100.0,
                        mapping_version=promoted_version,
                        is_quarantined=bool(rec_data["is_quarantined"]),
                        translated_value=rec_val,
                        agent_action="SCHEDULE (RECOVERED)",
                        scheduled_allocation=resumed_allocation,
                    )
                )

                # 5. Agent audits PROV-O lineage via MCP tool
                prov_data = _decode_tool_result(
                    await session.call_tool("inspect_provenance", {"mapping_id": mid})
                )
                provenance_event_count = len(prov_data.get("events") or [])

            tg.cancel_scope.cancel()

    return McpAgentDemoReport(
        tools_discovered=tools_discovered,
        steps=steps,
        corrupted_actuations=corrupted_actuations,
        quarantined_halts=quarantined_halts,
        quarantined_count_before_repair=quarantined_count_before_repair,
        repair_verdict=repair_verdict,
        promoted_version=promoted_version,
        resumed_allocation=resumed_allocation,
        provenance_event_count=provenance_event_count,
    )
