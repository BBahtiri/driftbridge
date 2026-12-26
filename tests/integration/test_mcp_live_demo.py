"""End-to-end integration tests for live MCP 2.x client<->server AI agent safety demo and MCP CLI."""

from __future__ import annotations

import re

import pytest
from typer.testing import CliRunner

from driftbridge.adapters.mcp_demo import McpAgentDemoReport, run_mcp_agent_demo
from driftbridge.cli import app

runner = CliRunner()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


@pytest.mark.asyncio
async def test_live_mcp_agent_demo_halts_on_bottom_repairs_and_resumes_v2() -> None:
    """Real MCP 2.x JSON-RPC session: warm -> silent drift -> ⊥ halt -> request_repair -> v2 resume."""
    report = await run_mcp_agent_demo()
    assert isinstance(report, McpAgentDemoReport)
    assert set(report.tools_discovered) >= {
        "translate_signal",
        "get_mapping_status",
        "list_quarantined_mappings",
        "inspect_provenance",
        "request_repair",
        "approve_pending_repair",
        "reject_pending_repair",
    }
    assert report.corrupted_actuations == 0
    assert report.quarantined_halts == 1
    assert report.quarantined_count_before_repair == 1
    assert report.repair_verdict == "PROMOTE"
    assert report.promoted_version == 2
    assert report.resumed_allocation == pytest.approx(80.0)
    assert report.provenance_event_count >= 2


def test_cli_mcp_serve_help_and_mcp_demo_command() -> None:
    mcp_help = runner.invoke(app, ["mcp", "--help"])
    assert mcp_help.exit_code == 0, mcp_help.output
    mcp_help_plain = _strip_ansi(mcp_help.output)
    assert "serve" in mcp_help_plain
    assert "demo" in mcp_help_plain

    serve_help = runner.invoke(app, ["mcp", "serve", "--help"])
    assert serve_help.exit_code == 0, serve_help.output
    assert "--transport" in _strip_ansi(serve_help.output)

    demo_res = runner.invoke(app, ["mcp", "demo"])
    assert demo_res.exit_code == 0, demo_res.output
    demo_plain = _strip_ansi(demo_res.output)
    assert "HALT_ACTUATION" in demo_plain
    assert "PROMOTE" in demo_plain


def test_cli_connect_kafka_exposes_schema_registry_flag() -> None:
    res = runner.invoke(app, ["connect", "kafka", "--help"])
    assert res.exit_code == 0, res.output
    assert "--schema-registry-url" in _strip_ansi(res.output)
