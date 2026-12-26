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
connect_app = typer.Typer(
    help="Bridge industrial OT/IT protocols (OPC UA, MQTT/Sparkplug B, Kafka, Catena-X EDC) to a DriftBridge sidecar."
)
mcp_app = typer.Typer(
    help="Run the DriftBridge MCP 2.x server or live AI agent safety demo."
)
app.add_typer(bench_app, name="bench")
app.add_typer(sidecar_app, name="sidecar")
app.add_typer(connect_app, name="connect")
app.add_typer(mcp_app, name="mcp")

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


def _parse_kv_pairs(items: list[str] | None, *, flag_name: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for entry in items or []:
        if "=" not in entry:
            console.print(f"[red]Invalid {flag_name} value {entry!r}; expected KEY=VALUE.[/red]")
            raise typer.Exit(code=2)
        k, v = entry.split("=", 1)
        parsed[k.strip()] = v.strip()
    return parsed


@bench_app.command("historian")
def bench_historian(
    brick_ttl: Annotated[
        Path | None,
        typer.Option("--brick-ttl", help="Optional W3C Brick Schema .ttl file (defaults to built-in HVAC plant)"),
    ] = None,
    csv_path: Annotated[
        Path | None,
        typer.Option("--csv", help="Optional local plant-historian / BATS CSV file to replay"),
    ] = None,
    value_col: Annotated[
        str, typer.Option("--value-col", help="Numeric value column name in --csv mode")
    ] = "value",
    ref_col: Annotated[
        list[str] | None,
        typer.Option("--ref-col", help="Co-located reference column name(s) in --csv mode (repeatable)"),
    ] = None,
    source_unit: Annotated[
        str, typer.Option("--source-unit", help="Source UCUM unit code in --csv mode")
    ] = "Cel",
    inject_drift: Annotated[
        str,
        typer.Option(
            "--inject-drift",
            help="Controlled drift injected in --csv mode: degC_to_degF, kW_to_W, shift_to_hour, or none",
        ),
    ] = "degC_to_degF",
    drift_step: Annotated[
        int | None, typer.Option("--drift-step", help="Step index for drift onset in --csv mode")
    ] = None,
    seeds: Annotated[
        int, typer.Option("--seeds", min=1, help="Number of random seeds in Brick suite mode")
    ] = 1,
    json_out: Annotated[
        Path | None, typer.Option("--json-out", help="Write full JSON benchmark report")
    ] = None,
    md_out: Annotated[
        Path | None, typer.Option("--md-out", help="Write Markdown leaderboard report")
    ] = None,
) -> None:
    """Run the W3C Brick Schema / plant-historian semantic-drift benchmark suite (or replay a local CSV)."""
    from driftbridge.benchmark.historian_harness import (
        parse_brick_turtle,
        run_csv_historian_benchmark,
        run_historian_benchmark,
    )
    from driftbridge.benchmark.runner import DriftBenchRunner

    if csv_path is not None:
        resolved_unit = source_unit
        resolved_iri: str | None = None
        if brick_ttl is not None:
            pts = {p.point_id: p for p in parse_brick_turtle(brick_ttl)}
            if value_col in pts:
                resolved_iri = pts[value_col].iri
                if pts[value_col].ucum_unit:
                    resolved_unit = pts[value_col].ucum_unit
        try:
            report = run_csv_historian_benchmark(
                csv_path=csv_path,
                value_col=value_col,
                ref_cols=ref_col,
                source_unit=resolved_unit,
                inject_drift=inject_drift,
                drift_step=drift_step,
                source_iri=resolved_iri,
            )
        except ValueError as exc:
            console.print(f"[red]Historian CSV replay error:[/red] {exc}")
            raise typer.Exit(code=2) from exc
    else:
        report = run_historian_benchmark(brick_ttl=brick_ttl, seeds=seeds)

    renderer = DriftBenchRunner(scenarios=[])
    console.print(renderer.render_rich_table(report))

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[cyan]Wrote JSON report:[/cyan] {json_out}")
    if md_out is not None:
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(renderer.render_markdown(report), encoding="utf-8")
        console.print(f"[cyan]Wrote Markdown report:[/cyan] {md_out}")


@connect_app.command("opcua")
def connect_opcua(
    endpoint: Annotated[str, typer.Option("--endpoint", help="OPC UA server URL (opc.tcp://...)")],
    mapping_id: Annotated[str, typer.Option("--mapping-id", help="Registered DriftBridge mapping ID")],
    source_node: Annotated[str, typer.Option("--source-node", help="OPC UA source variable NodeId")],
    source_iri: Annotated[str, typer.Option("--source-iri", help="Semantic source IRI")],
    sidecar_url: Annotated[
        str, typer.Option("--sidecar-url", help="DriftBridge HTTP sidecar base URL")
    ] = "http://localhost:8000",
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Optional sidecar X-API-Key (or DRIFTBRIDGE_API_KEY)")
    ] = None,
    target_node: Annotated[
        str | None, typer.Option("--target-node", help="Optional OPC UA consumer target NodeId")
    ] = None,
    status_node: Annotated[
        str | None, typer.Option("--status-node", help="Optional OPC UA semantic status String NodeId")
    ] = None,
    ref_node: Annotated[
        list[str] | None,
        typer.Option("--ref-node", help="Reference node binding as NAME=NODE_ID (repeatable)"),
    ] = None,
    interval: Annotated[float, typer.Option("--interval", help="Polling interval in seconds")] = 1.0,
    max_ticks: Annotated[
        int | None, typer.Option("--max-ticks", help="Stop after N polls (default: run continuously)")
    ] = None,
) -> None:
    """Bridge OPC UA PLC/SCADA variables through DriftBridge with BadDataUnavailable ⊥ safety."""
    import asyncio

    from driftbridge.connectors.base import HttpSidecarTarget, OptionalDependencyError
    from driftbridge.connectors.opcua import OpcUaConnector, OpcUaNodeBinding

    refs = _parse_kv_pairs(ref_node, flag_name="--ref-node")
    resolved_key = api_key or os.environ.get("DRIFTBRIDGE_API_KEY")
    binding = OpcUaNodeBinding(
        mapping_id=mapping_id,
        source_node_id=source_node,
        source_iri=source_iri,
        target_node_id=target_node,
        status_node_id=status_node,
        reference_nodes=refs,
    )

    async def _run() -> None:
        with HttpSidecarTarget(sidecar_url, api_token=resolved_key) as target:
            connector = OpcUaConnector(endpoint_url=endpoint, bindings=[binding], target=target)
            async with connector:
                await connector.run_loop(interval_s=interval, max_ticks=max_ticks)

    try:
        asyncio.run(_run())
    except OptionalDependencyError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc


@connect_app.command("mqtt")
def connect_mqtt(
    topic: Annotated[
        list[str], typer.Option("--topic", help="Sparkplug B / MQTT subscribe topic (repeatable)")
    ],
    output_topic: Annotated[str, typer.Option("--output-topic", help="Outbound MQTT topic")],
    mapping_id: Annotated[str, typer.Option("--mapping-id", help="Registered DriftBridge mapping ID")],
    metric_name: Annotated[str, typer.Option("--metric-name", help="Sparkplug B metric name")],
    source_iri: Annotated[str, typer.Option("--source-iri", help="Semantic source IRI")],
    broker_host: Annotated[str, typer.Option("--broker-host", help="MQTT broker hostname")] = "localhost",
    broker_port: Annotated[int, typer.Option("--broker-port", help="MQTT broker TCP port")] = 1883,
    sidecar_url: Annotated[
        str, typer.Option("--sidecar-url", help="DriftBridge HTTP sidecar base URL")
    ] = "http://localhost:8000",
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Optional sidecar X-API-Key (or DRIFTBRIDGE_API_KEY)")
    ] = None,
    ref_metric: Annotated[
        list[str] | None,
        typer.Option("--ref-metric", help="Reference metric binding as REF_KEY=METRIC_NAME (repeatable)"),
    ] = None,
    duration: Annotated[
        float | None, typer.Option("--duration", help="Optional run duration in seconds before exit")
    ] = None,
) -> None:
    """Bridge MQTT / Sparkplug B telemetry through DriftBridge with null-quality ⊥ safety."""
    import time

    from driftbridge.connectors.base import HttpSidecarTarget, OptionalDependencyError
    from driftbridge.connectors.mqtt_sparkplug import (
        MqttSparkplugConnector,
        SparkplugBridgeProcessor,
        SparkplugMetricBinding,
    )

    refs = _parse_kv_pairs(ref_metric, flag_name="--ref-metric")
    resolved_key = api_key or os.environ.get("DRIFTBRIDGE_API_KEY")
    binding = SparkplugMetricBinding(
        mapping_id=mapping_id,
        metric_name=metric_name,
        source_iri=source_iri,
        output_topic=output_topic,
        reference_metrics=refs,
    )
    try:
        with HttpSidecarTarget(sidecar_url, api_token=resolved_key) as target:
            processor = SparkplugBridgeProcessor(target=target, bindings=[binding])
            connector = MqttSparkplugConnector(
                broker_host=broker_host,
                broker_port=broker_port,
                subscribe_topics=list(topic),
                processor=processor,
            )
            with connector:
                console.print(
                    f"[green]Connected MQTT Sparkplug bridge[/green] {broker_host}:{broker_port} -> {output_topic}"
                )
                if duration is not None:
                    time.sleep(duration)
                else:
                    while True:
                        time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    except OptionalDependencyError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc


@connect_app.command("kafka")
def connect_kafka(
    input_topic: Annotated[str, typer.Option("--input-topic", help="Inbound raw Kafka topic")],
    output_topic: Annotated[str, typer.Option("--output-topic", help="Clean translated Kafka topic")],
    quarantine_topic: Annotated[
        str, typer.Option("--quarantine-topic", help="Isolated ⊥ Dead-Letter Kafka topic")
    ],
    bootstrap_servers: Annotated[
        str, typer.Option("--bootstrap-servers", help="Kafka/Redpanda bootstrap servers")
    ] = "localhost:19092",
    group_id: Annotated[
        str, typer.Option("--group-id", help="Kafka consumer group ID")
    ] = "driftbridge-kafka-bridge",
    sidecar_url: Annotated[
        str, typer.Option("--sidecar-url", help="DriftBridge HTTP sidecar base URL")
    ] = "http://localhost:8000",
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Optional sidecar X-API-Key (or DRIFTBRIDGE_API_KEY)")
    ] = None,
    schema_registry_url: Annotated[
        str | None,
        typer.Option(
            "--schema-registry-url",
            help="Optional Confluent Schema Registry v1 base URL for 5-byte JSON/Avro wire frames",
        ),
    ] = None,
    default_mapping_id: Annotated[
        str | None, typer.Option("--default-mapping-id", help="Fallback mapping ID if absent in payload")
    ] = None,
    default_source_iri: Annotated[
        str | None, typer.Option("--default-source-iri", help="Fallback source IRI if absent in payload")
    ] = None,
    max_records: Annotated[
        int, typer.Option("--max-records", help="Maximum records to process in this batch run")
    ] = 100,
) -> None:
    """Bridge Apache Kafka / Redpanda topics through DriftBridge with strict Quarantine DLQ isolation."""
    import asyncio

    from driftbridge.connectors.base import HttpSidecarTarget, OptionalDependencyError
    from driftbridge.connectors.kafka import AsyncKafkaDriftBridge, KafkaStreamProcessor
    from driftbridge.connectors.schema_registry import SchemaRegistryClient

    resolved_key = api_key or os.environ.get("DRIFTBRIDGE_API_KEY")
    sr_url = schema_registry_url or os.environ.get("DRIFTBRIDGE_SCHEMA_REGISTRY_URL")

    async def _run() -> None:
        sr_client = (
            SchemaRegistryClient(
                sr_url,
                username=os.environ.get("DRIFTBRIDGE_SCHEMA_REGISTRY_USER"),
                password=os.environ.get("DRIFTBRIDGE_SCHEMA_REGISTRY_PASSWORD"),
                bearer_token=os.environ.get("DRIFTBRIDGE_SCHEMA_REGISTRY_TOKEN"),
            )
            if sr_url
            else None
        )
        try:
            with HttpSidecarTarget(sidecar_url, api_token=resolved_key) as target:
                processor = KafkaStreamProcessor(
                    target=target,
                    output_topic=output_topic,
                    quarantine_topic=quarantine_topic,
                    default_mapping_id=default_mapping_id,
                    default_source_iri=default_source_iri,
                    schema_registry=sr_client,
                )
                bridge = AsyncKafkaDriftBridge(
                    bootstrap_servers=bootstrap_servers,
                    input_topic=input_topic,
                    group_id=group_id,
                    processor=processor,
                )
                async with bridge:
                    routed = await bridge.run_batch(max_records=max_records)
                    console.print(
                        f"[green]Routed {len(routed)} Kafka records[/green] "
                        f"(clean={sum(not r.quarantined for r in routed)}, "
                        f"dlq={sum(r.quarantined for r in routed)})"
                    )
        finally:
            if sr_client is not None:
                sr_client.close()

    try:
        asyncio.run(_run())
    except (OptionalDependencyError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc


@connect_app.command("edc")
def connect_edc(
    management_url: Annotated[str, typer.Option("--management-url", help="EDC v3 Management API base URL")],
    mapping_id: Annotated[str, typer.Option("--mapping-id", help="Registered DriftBridge mapping ID")],
    asset_id: Annotated[str, typer.Option("--asset-id", help="Provider EDC catalog asset ID")],
    counter_party_address: Annotated[
        str, typer.Option("--counter-party-address", help="Provider DSP endpoint URL")
    ],
    counter_party_id: Annotated[str, typer.Option("--counter-party-id", help="Provider Catena-X BPNL")],
    property_name: Annotated[str, typer.Option("--property-name", help="SAMM 2.2.0 Aspect property name")],
    target_unit: Annotated[str, typer.Option("--target-unit", help="Target canonical UCUM unit")],
    edc_api_key: Annotated[
        str | None, typer.Option("--edc-api-key", help="EDC Management API key (or DRIFTBRIDGE_EDC_API_KEY)")
    ] = None,
    sidecar_url: Annotated[
        str, typer.Option("--sidecar-url", help="DriftBridge HTTP sidecar base URL")
    ] = "http://localhost:8000",
    api_key: Annotated[
        str | None, typer.Option("--api-key", help="Optional sidecar X-API-Key (or DRIFTBRIDGE_API_KEY)")
    ] = None,
    interval: Annotated[float, typer.Option("--interval", help="Polling interval in seconds")] = 5.0,
    max_ticks: Annotated[int, typer.Option("--max-ticks", help="Number of EDC Data Plane polls")] = 1,
) -> None:
    """Bridge Catena-X EDC v3 SAMM 2.2.0 Aspects through DriftBridge with ⊥ quarantine wrapping."""
    import json
    import time

    from driftbridge.connectors.base import HttpSidecarTarget
    from driftbridge.connectors.catenax_edc import (
        CatenaXEdcConnector,
        EdcAssetBinding,
        EdcNegotiationError,
    )

    resolved_key = api_key or os.environ.get("DRIFTBRIDGE_API_KEY")
    resolved_edc_key = edc_api_key or os.environ.get("DRIFTBRIDGE_EDC_API_KEY")
    binding = EdcAssetBinding(
        mapping_id=mapping_id,
        asset_id=asset_id,
        counter_party_address=counter_party_address,
        counter_party_id=counter_party_id,
        property_name=property_name,
        target_unit=target_unit,
    )
    try:
        with (
            HttpSidecarTarget(sidecar_url, api_token=resolved_key) as target,
            CatenaXEdcConnector(
                management_url=management_url,
                target=target,
                api_key=resolved_edc_key,
            ) as connector,
        ):
            for tick in range(max_ticks):
                outcome, consumer_aspect = connector.poll_binding(binding)
                console.print(
                    json.dumps(
                        {"tick": tick, "quarantined": outcome.quarantined, "aspect": consumer_aspect}
                    )
                )
                if tick + 1 < max_ticks:
                    time.sleep(interval)
    except EdcNegotiationError as exc:
        console.print(f"[red]EDC negotiation error:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@mcp_app.command("serve")
def mcp_serve(
    transport: Annotated[
        str, typer.Option("--transport", help="MCP transport: 'stdio' (default) or 'streamable-http'")
    ] = "stdio",
    host: Annotated[str, typer.Option("--host", help="Bind host for streamable-http transport")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Bind port for streamable-http transport")] = 8081,
    a2a_endpoint: Annotated[
        str | None, typer.Option("--a2a-endpoint", help="Optional Partner A2A JSON-RPC endpoint URL")
    ] = None,
    partner_secret: Annotated[
        str, typer.Option("--partner-secret", help="Partner HMAC verification secret")
    ] = "driftbridge-shared-secret",
    data_dir: Annotated[
        Path | None, typer.Option("--data-dir", help="Optional persistent Oxigraph + SQLite WAL directory")
    ] = None,
) -> None:
    """Serve DriftBridge LCIM-5 governance tools and PROV-O resources over MCP 2.x."""
    from driftbridge.adapters.mcp_server import create_mcp_server

    mode = transport.strip().lower()
    if mode not in ("stdio", "streamable-http"):
        console.print(
            f"[red]Invalid --transport {transport!r}. Use 'stdio' or 'streamable-http'.[/red]"
        )
        raise typer.Exit(code=2)

    endpoint = a2a_endpoint or os.environ.get("DRIFTBRIDGE_A2A_ENDPOINT")
    secret = os.environ.get("DRIFTBRIDGE_PARTNER_SECRET", partner_secret)
    resolved_data_dir = data_dir or (
        Path(os.environ["DRIFTBRIDGE_DATA_DIR"])
        if os.environ.get("DRIFTBRIDGE_DATA_DIR")
        else None
    )
    negotiator = A2ASemanticNegotiator(endpoint_url=endpoint) if endpoint else None
    sidecar = DriftBridgeSidecar(
        negotiator=negotiator,
        partner_secret=secret,
        data_dir=resolved_data_dir,
    )
    try:
        server = create_mcp_server(sidecar)
        if mode == "stdio":
            server.run(transport="stdio")
        else:
            server.run(transport="streamable-http", host=host, port=port, stateless_http=True)
    finally:
        sidecar.close()


@mcp_app.command("demo")
def mcp_demo() -> None:
    """Run a live MCP 2.x client<->server AI agent safety demo (warm -> ⊥ halt -> repair -> v2 resume)."""
    import asyncio

    from driftbridge.adapters.mcp_demo import run_mcp_agent_demo

    report = asyncio.run(run_mcp_agent_demo())
    table = Table(title="DriftBridge Live MCP 2.x AI Agent Safety Demo")
    table.add_column("Step", justify="right")
    table.add_column("Raw Supplier")
    table.add_column("Ver")
    table.add_column("MCP Translated")
    table.add_column("Agent Action")
    table.add_column("Allocation")

    for s in report.steps:
        if s.step < 8:
            continue
        trans_str = f"{s.symbol or '⊥'} (QUARANTINED)" if s.is_quarantined else f"{s.translated_value:.1f} units/h"
        alloc_str = "HALTED" if s.scheduled_allocation is None else f"{s.scheduled_allocation:.1f} units/h"
        table.add_row(
            str(s.step),
            f"{s.raw_value:.1f}",
            f"v{s.mapping_version}",
            trans_str,
            s.agent_action,
            alloc_str,
        )

    console.print(table)
    console.print(
        f"[cyan]MCP tools:[/cyan] {len(report.tools_discovered)} | "
        f"[cyan]Repair verdict:[/cyan] {report.repair_verdict} (v{report.promoted_version}) | "
        f"[cyan]Corrupted actuations:[/cyan] {report.corrupted_actuations} | "
        f"[cyan]PROV-O events:[/cyan] {report.provenance_event_count}"
    )
