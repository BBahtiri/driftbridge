"""OPC UA industrial connector (`asyncua`) writing explicit BadDataUnavailable status on ⊥ quarantine."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, Field

from driftbridge.connectors.base import (
    ConnectorOutcome,
    OptionalDependencyError,
    SidecarTarget,
)
from driftbridge.core.models import SignalObservation, utc_now

_OPCUA_EU_TO_UCUM: dict[str, str] = {
    "°c": "Cel",
    "degc": "Cel",
    "cel": "Cel",
    "celsius": "Cel",
    "°f": "[degF]",
    "degf": "[degF]",
    "[degf]": "[degF]",
    "fahrenheit": "[degF]",
    "kw": "kW",
    "w": "W",
    "kg": "kg",
    "lb": "[lb_av]",
    "lbs": "[lb_av]",
    "[lb_av]": "[lb_av]",
    "t": "t",
    "%": "%",
    "pct": "%",
    "h": "h",
    "hr": "h",
    "d": "d",
    "day": "d",
    "days": "d",
    "m3/h": "m3/h",
    "l/s": "L/s",
    "units/h": "{units}/h",
    "{units}/h": "{units}/h",
    "units/8h": "{units}/(8.h)",
    "units/(8.h)": "{units}/(8.h)",
    "{units}/(8.h)": "{units}/(8.h)",
    "units/4h": "{units}/(4.h)",
    "{units}/(4.h)": "{units}/(4.h)",
}


def map_opcua_eu_to_ucum(display_name: str | None) -> str | None:
    """Normalize an OPC UA EUInformation DisplayName / UNECE unit string to a UCUM code."""
    if display_name is None:
        return None
    cleaned = display_name.strip()
    if not cleaned:
        return None
    return _OPCUA_EU_TO_UCUM.get(cleaned.lower(), cleaned)


class OpcUaNodeBinding(BaseModel):
    """Binding between supplier OPC UA nodes, a DriftBridge mapping, and consumer OPC UA target nodes."""

    mapping_id: str
    source_node_id: str
    source_iri: str
    target_node_id: str | None = None
    status_node_id: str | None = None
    eu_node_id: str | None = None
    model_version: str = "1.0.0"
    model_version_node_id: str | None = None
    reference_nodes: dict[str, str] = Field(default_factory=dict)
    include_unit_tag: bool = False


class OpcUaConnector:
    """Async OPC UA client bridging industrial PLC/SCADA nodes through DriftBridge with ⊥ BadDataUnavailable safety."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bindings: list[OpcUaNodeBinding],
        target: SidecarTarget,
        timeout_s: float = 10.0,
    ) -> None:
        self.endpoint_url = endpoint_url
        self.bindings = list(bindings)
        self.target = target
        self.timeout_s = timeout_s
        self._client: Any = None

    async def connect(self) -> None:
        try:
            from asyncua import Client
        except ImportError as exc:
            raise OptionalDependencyError("asyncua", "OpcUaConnector") from exc
        self._client = Client(url=self.endpoint_url, timeout=self.timeout_s)
        await self._client.connect()

    async def disconnect(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None

    async def __aenter__(self) -> OpcUaConnector:
        await self.connect()
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.disconnect()

    async def poll_once(self, *, auto_repair: bool = True) -> list[ConnectorOutcome]:
        """Read all bound OPC UA source & reference nodes, translate via DriftBridge, and write target/status nodes."""
        if self._client is None:
            raise RuntimeError("OpcUaConnector is not connected; call connect() or use async with.")
        from asyncua import ua

        def _get_node(node_id: str) -> Any:
            return self._client.get_node(ua.NodeId.from_string(node_id))

        outcomes: list[ConnectorOutcome] = []
        for binding in self.bindings:
            src_node = _get_node(binding.source_node_id)
            raw_val = await src_node.read_value()
            if isinstance(raw_val, bool):
                raise TypeError(f"Unsupported boolean OPC UA value on {binding.source_node_id!r}.")
            typed_raw: float | str = raw_val if isinstance(raw_val, str) else float(raw_val)

            refs: dict[str, float] = {}
            for ref_name, ref_node_id in binding.reference_nodes.items():
                ref_raw = await _get_node(ref_node_id).read_value()
                if not isinstance(ref_raw, bool):
                    refs[ref_name] = float(ref_raw)

            unit_tag: str | None = None
            if binding.include_unit_tag and binding.eu_node_id is not None:
                eu_val = await _get_node(binding.eu_node_id).read_value()
                display = getattr(getattr(eu_val, "DisplayName", None), "Text", None) or str(eu_val)
                unit_tag = map_opcua_eu_to_ucum(display)

            model_ver = binding.model_version
            if binding.model_version_node_id is not None:
                ver_val = await _get_node(binding.model_version_node_id).read_value()
                if ver_val is not None:
                    model_ver = str(ver_val)

            obs = SignalObservation(
                mapping_id=binding.mapping_id,
                timestamp=utc_now(),
                raw_value=typed_raw,
                source_iri=binding.source_iri,
                source_model_version=model_ver,
                source_unit=unit_tag,
                reference_signals=refs,
            )
            outcome = self.target.translate(obs, auto_repair=auto_repair)
            outcomes.append(outcome)

            if binding.target_node_id is not None:
                tgt_node = _get_node(binding.target_node_id)
                if outcome.quarantined or outcome.value is None:
                    # Explicit OPC UA BadDataUnavailable + NaN (NEVER coerce ⊥ to 0.0!)
                    bad_dv = ua.DataValue(
                        ua.Variant(float("nan"), ua.VariantType.Double),
                        ua.StatusCode(ua.StatusCodes.BadDataUnavailable),
                    )
                    await tgt_node.write_attribute(ua.AttributeIds.Value, bad_dv)
                else:
                    val = (
                        ua.Variant(outcome.value, ua.VariantType.String)
                        if isinstance(outcome.value, str)
                        else ua.Variant(float(outcome.value), ua.VariantType.Double)
                    )
                    good_dv = ua.DataValue(val, ua.StatusCode(ua.StatusCodes.Good))
                    await tgt_node.write_attribute(ua.AttributeIds.Value, good_dv)

            if binding.status_node_id is not None:
                status_node = _get_node(binding.status_node_id)
                status_str = "QUARANTINED_BOTTOM (⊥)" if outcome.quarantined else outcome.status.value
                await status_node.write_value(status_str)

        return outcomes

    async def run_loop(
        self,
        *,
        interval_s: float = 1.0,
        max_ticks: int | None = None,
        auto_repair: bool = True,
    ) -> list[list[ConnectorOutcome]]:
        """Poll OPC UA nodes continuously (or for `max_ticks` iterations)."""
        history: list[list[ConnectorOutcome]] = []
        tick = 0
        while max_ticks is None or tick < max_ticks:
            history.append(await self.poll_once(auto_repair=auto_repair))
            tick += 1
            if max_ticks is None or tick < max_ticks:
                await asyncio.sleep(interval_s)
        return history


class EmbeddedOpcUaPlantServer:
    """Lightweight embedded `asyncua.Server` exposing Supplier & Consumer PLC nodes for live testing/demos."""

    def __init__(self, endpoint: str = "opc.tcp://127.0.0.1:4840/driftbridge/opcua/") -> None:
        self.endpoint = endpoint
        self._server: Any = None
        self._src_cap_node: Any = None
        self._ref_del_node: Any = None
        self._tgt_cap_node: Any = None
        self._tgt_status_node: Any = None
        self.source_capacity_node_id: str = ""
        self.ref_delivered_node_id: str = ""
        self.target_hourly_node_id: str = ""
        self.target_status_node_id: str = ""

    async def start(self) -> None:
        try:
            from asyncua import Server, ua
        except ImportError as exc:
            raise OptionalDependencyError("asyncua", "EmbeddedOpcUaPlantServer") from exc
        server = Server()
        await server.init()
        server.set_endpoint(self.endpoint)
        server.set_server_name("DriftBridge Embedded Industrial Plant OPC UA Server")
        idx = await server.register_namespace("urn:driftbridge:plant")
        plant_obj = await server.nodes.objects.add_object(idx, "SupplierPlant")

        self._src_cap_node = await plant_obj.add_variable(
            idx, "SupplierCapacityRaw", 800.0, varianttype=ua.VariantType.Double
        )
        self._ref_del_node = await plant_obj.add_variable(
            idx, "DeliveredUnitsPerHour", 95.0, varianttype=ua.VariantType.Double
        )
        self._tgt_cap_node = await plant_obj.add_variable(
            idx, "AssemblerHourlyThroughput", 100.0, varianttype=ua.VariantType.Double
        )
        self._tgt_status_node = await plant_obj.add_variable(
            idx, "AssemblerSemanticStatus", "ACTIVE", varianttype=ua.VariantType.String
        )
        for node in (
            self._src_cap_node,
            self._ref_del_node,
            self._tgt_cap_node,
            self._tgt_status_node,
        ):
            await node.set_writable()

        self.source_capacity_node_id = self._src_cap_node.nodeid.to_string()
        self.ref_delivered_node_id = self._ref_del_node.nodeid.to_string()
        self.target_hourly_node_id = self._tgt_cap_node.nodeid.to_string()
        self.target_status_node_id = self._tgt_status_node.nodeid.to_string()

        self._server = server
        await server.start()

    async def stop(self) -> None:
        if self._server is not None:
            await self._server.stop()
            self._server = None

    async def __aenter__(self) -> EmbeddedOpcUaPlantServer:
        await self.start()
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.stop()

    async def set_source_capacity(self, value: float) -> None:
        from asyncua import ua

        await self._src_cap_node.write_value(float(value), ua.VariantType.Double)

    async def set_ref_delivered(self, value: float) -> None:
        from asyncua import ua

        await self._ref_del_node.write_value(float(value), ua.VariantType.Double)

    async def read_target_datavalue(self, *, raise_on_bad_status: bool = False) -> Any:
        return await self._tgt_cap_node.read_data_value(raise_on_bad_status=raise_on_bad_status)

    async def read_target_status(self) -> str:
        return str(await self._tgt_status_node.read_value())
