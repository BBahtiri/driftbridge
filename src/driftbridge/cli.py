"""Typer CLI entrypoint for DriftBridge (`driftbridge`)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from driftbridge.core.models import ImpactLevel, MappingRecord, SignalObservation
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.validation.ucum import UcumValidationMode, UcumValidator

app = typer.Typer(
    name="driftbridge",
    help="DriftBridge — LCIM Level 5 Runtime Semantic-Drift Detection, Quarantine (⊥), Repair & DriftBench-L5.",
    no_args_is_help=True,
)
bench_app = typer.Typer(help="Run and export DriftBench-L5 federated benchmark evaluations.")
sidecar_app = typer.Typer(help="Run the DriftBridge HTTP sidecar server.")
app.add_typer(bench_app, name="bench")
app.add_typer(sidecar_app, name="sidecar")

console = Console()


@app.command("validate")
def validate_cmd(
    source_unit: Annotated[str, typer.Option("--source-unit", help="Source UCUM unit code")],
    target_unit: Annotated[str, typer.Option("--target-unit", help="Target UCUM unit code")],
    expr: Annotated[str, typer.Option("--expr", help="Safe affine transform expression over x")],
    mode: Annotated[
        UcumValidationMode, typer.Option("--mode", help="UCUM validation strictness mode")
    ] = UcumValidationMode.EXACT,
) -> None:
    """Deterministically validate a UCUM unit conversion transform."""
    validator = UcumValidator()
    res = validator.validate_mapping_transform(source_unit, target_unit, expr, mode=mode)
    if res.valid:
        console.print(f"[green]VALID[/green]: {res.message}")
    else:
        console.print(f"[red]INVALID[/red]: {res.message}")
        raise typer.Exit(code=1)


@app.command("demo")
def demo_cmd() -> None:
    """Run an interactive end-to-end shift-to-hour capacity semantic-drift & repair demo."""
    secret = "demo-shared-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:supplier-a",
        name="Supplier A AAS Twin",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    sidecar.register_mapping(
        MappingRecord(
            mapping_id="supplier:capacity->assembler:hourly_throughput",
            source_iri="urn:supplier:capacity",
            target_iri="urn:assembler:hourly_throughput",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )

    t0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    table = Table(title="DriftBridge Live LCIM-5 Demo (Shift-to-Hour Unannounced Capacity Drift)")
    table.add_column("Step", justify="right")
    table.add_column("Raw Supplier")
    table.add_column("Delivered/h")
    table.add_column("Mapping Ver")
    table.add_column("Output")
    table.add_column("Status")
    table.add_column("Disclosure")

    for step in range(15):
        if step == 10:
            # Supplier silently switches from 8-hour shift units to hourly units
            responder.register_field_semantics(
                iri="urn:supplier:capacity",
                model_version="1.0.0",
                metadata={"unit": "{units}/h", "time_base": "1h"},
            )
        raw = 800.0 if step < 10 else 100.0
        resp = sidecar.process_observation(
            SignalObservation(
                mapping_id="supplier:capacity->assembler:hourly_throughput",
                timestamp=t0 + timedelta(minutes=step),
                raw_value=raw,
                source_iri="urn:supplier:capacity",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            )
        )
        if step >= 8:
            out_str = "⊥ (QUARANTINED)" if resp.quarantined else f"{resp.value:.1f} units/h"
            table.add_row(
                str(step),
                f"{raw:.1f}",
                "95.0",
                f"v{resp.mapping_version}",
                out_str,
                resp.status.value,
                f"{resp.disclosure_units_used}u",
            )

    console.print(table)


@sidecar_app.command("serve")
def sidecar_serve(
    host: Annotated[str, typer.Option("--host")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port")] = 8000,
    a2a_endpoint: Annotated[
        str | None, typer.Option("--a2a-endpoint", help="Partner A2A JSON-RPC endpoint URL")
    ] = None,
    partner_secret: Annotated[
        str, typer.Option("--partner-secret", help="Partner HMAC verification secret")
    ] = "driftbridge-shared-secret",
    data_dir: Annotated[
        Path | None,
        typer.Option(
            "--data-dir",
            help="Persistent directory for Oxigraph RDF 1.2 store and SQLite WAL state (or DRIFTBRIDGE_DATA_DIR)",
        ),
    ] = None,
    auth_mode: Annotated[
        str | None,
        typer.Option(
            "--auth-mode",
            help="RBAC auth mode: 'disabled' (default) or 'required' (or DRIFTBRIDGE_AUTH_MODE)",
        ),
    ] = None,
    proposer: Annotated[
        str,
        typer.Option(
            "--proposer",
            help="Repair proposer backend: 'deterministic' (default) or 'anthropic'",
        ),
    ] = "deterministic",
    anthropic_model: Annotated[
        str,
        typer.Option("--anthropic-model", help="Anthropic model ID when --proposer=anthropic"),
    ] = "claude-haiku-5-5",
) -> None:
    """Start the DriftBridge HTTP sidecar server (REST API, Steward UI at /ui, Prometheus /metrics)."""
    from driftbridge.runtime.auth import AuthManager

    endpoint = a2a_endpoint or os.environ.get("DRIFTBRIDGE_A2A_ENDPOINT")
    secret = os.environ.get("DRIFTBRIDGE_PARTNER_SECRET", partner_secret)
    resolved_data_dir = data_dir or (
        Path(os.environ["DRIFTBRIDGE_DATA_DIR"])
        if os.environ.get("DRIFTBRIDGE_DATA_DIR")
        else None
    )
    proposer_mode = os.environ.get("DRIFTBRIDGE_PROPOSER", proposer).strip().lower()

    try:
        auth_mgr = AuthManager.from_env(auth_mode_override=auth_mode)
    except ValueError as exc:
        console.print(f"[red]Authentication configuration error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    repair_proposer = None
    if proposer_mode == "anthropic":
        from driftbridge.repair.llm_proposer import (
            AnthropicLLMRepairProposer,
            AnthropicMessagesClient,
            load_anthropic_api_key,
        )

        api_key = load_anthropic_api_key()
        if not api_key:
            console.print(
                "[red]ANTHROPIC_API_KEY not found in environment or ~/.config/driftbridge/anthropic.env.[/red]"
            )
            raise typer.Exit(code=1)
        repair_proposer = AnthropicLLMRepairProposer(
            AnthropicMessagesClient(api_key=api_key, model=anthropic_model)
        )
    elif proposer_mode != "deterministic":
        console.print(
            f"[red]Invalid --proposer value {proposer_mode!r}. Use 'deterministic' or 'anthropic'.[/red]"
        )
        raise typer.Exit(code=2)

    negotiator = A2ASemanticNegotiator(endpoint_url=endpoint) if endpoint else None
    sidecar = DriftBridgeSidecar(
        negotiator=negotiator,
        proposer=repair_proposer,
        partner_secret=secret,
        data_dir=resolved_data_dir,
    )
    fastapi_app = create_sidecar_app(sidecar, auth_manager=auth_mgr, close_on_shutdown=True)
    uvicorn.run(fastapi_app, host=host, port=port)


@bench_app.command("run")
def bench_run(
    json_out: Annotated[
        Path | None, typer.Option("--json-out", help="Write full JSON benchmark report")
    ] = None,
    md_out: Annotated[
        Path | None, typer.Option("--md-out", help="Write Markdown leaderboard report")
    ] = None,
    suite: Annotated[
        str, typer.Option("--suite", help="Scenario suite: all (22), v01 (14), or v02 (8 hard)")
    ] = "all",
    seeds: Annotated[
        int, typer.Option("--seeds", min=1, help="Number of random seeds per scenario")
    ] = 1,
    live_anthropic: Annotated[
        bool,
        typer.Option(
            "--live-anthropic",
            help="Include live Anthropic API ablation baselines (requires ANTHROPIC_API_KEY)",
        ),
    ] = False,
    anthropic_model: Annotated[
        str,
        typer.Option("--anthropic-model", help="Anthropic model ID for --live-anthropic"),
    ] = "claude-haiku-5-5",
) -> None:
    """Run the DriftBench-L5 v0.2 federated semantic-drift benchmark suite."""
    from functools import partial

    from driftbridge.benchmark.runner import DriftBenchRunner
    from driftbridge.benchmark.scenarios import ALL_SCENARIOS, V01_SCENARIOS, V02_HARD_SCENARIOS

    suite_key = suite.strip().lower()
    if suite_key == "all":
        scenarios = ALL_SCENARIOS
    elif suite_key == "v01":
        scenarios = V01_SCENARIOS
    elif suite_key == "v02":
        scenarios = V02_HARD_SCENARIOS
    else:
        console.print(f"[red]Invalid --suite value {suite!r}. Use 'all', 'v01', or 'v02'.[/red]")
        raise typer.Exit(code=2)

    extra_runners = None
    client = None
    if live_anthropic:
        from driftbridge.benchmark.llm_baselines import (
            run_anthropic_llm_unconstrained,
            run_anthropic_llm_with_driftbridge_gate,
        )
        from driftbridge.repair.llm_proposer import (
            AnthropicMessagesClient,
            load_anthropic_api_key,
        )

        api_key = load_anthropic_api_key()
        if not api_key:
            console.print(
                "[red]ANTHROPIC_API_KEY not found in environment or ~/.config/driftbridge/anthropic.env.[/red]"
            )
            raise typer.Exit(code=1)
        client = AnthropicMessagesClient(api_key=api_key, model=anthropic_model)
        extra_runners = {
            "anthropic_llm_unconstrained": partial(run_anthropic_llm_unconstrained, client=client),
            "anthropic_llm_with_driftbridge_gate": partial(
                run_anthropic_llm_with_driftbridge_gate, client=client
            ),
        }

    try:
        runner = DriftBenchRunner(scenarios=scenarios, extra_runners=extra_runners)
        report = runner.run_all(seeds=seeds)
    finally:
        if client is not None:
            client.close()

    console.print(runner.render_rich_table(report))

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[cyan]Wrote JSON report:[/cyan] {json_out}")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(runner.render_markdown(report), encoding="utf-8")
        console.print(f"[cyan]Wrote Markdown report:[/cyan] {md_out}")
