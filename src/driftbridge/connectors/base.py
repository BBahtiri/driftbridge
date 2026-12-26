"""Unified connector bridge interfaces forwarding OT/IT observations to in-process or HTTP DriftBridge sidecars."""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from driftbridge.core.models import MappingStatus, SignalObservation
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.runtime.telemetry import resolve_traceparent


class OptionalDependencyError(ImportError):
    """Raised when a live broker/OT connector extra is invoked without `driftbridge[connectors]` installed."""

    def __init__(self, package_name: str, feature: str) -> None:
        super().__init__(
            f"{feature} requires optional package {package_name!r}. "
            "Install connector extras with: pip install 'driftbridge[connectors]'"
        )
        self.package_name = package_name


class ConnectorOutcome(BaseModel):
    """Normalized translation/quarantine verdict returned by any DriftBridge connector target."""

    mapping_id: str
    mapping_version: int
    status: MappingStatus
    quarantined: bool
    value: float | str | None = None
    sentinel_json_ld: dict[str, Any] | None = None
    disclosure_units_used: int = 0
    traceparent: str | None = None
    provenance_envelope: dict[str, Any] | None = None


class SidecarTarget(Protocol):
    """Protocol abstracting in-process vs remote HTTP DriftBridge sidecar translation."""

    def translate(
        self,
        obs: SignalObservation,
        *,
        auto_repair: bool = True,
        traceparent: str | None = None,
    ) -> ConnectorOutcome: ...


class InProcessSidecarTarget:
    """Forwards connector observations directly to an in-process DriftBridgeSidecar."""

    def __init__(self, sidecar: DriftBridgeSidecar) -> None:
        self._sidecar = sidecar

    def translate(
        self,
        obs: SignalObservation,
        *,
        auto_repair: bool = True,
        traceparent: str | None = None,
    ) -> ConnectorOutcome:
        tp = resolve_traceparent(traceparent)
        resp = self._sidecar.process_observation(obs, auto_repair=auto_repair, traceparent=tp)
        return ConnectorOutcome(
            mapping_id=resp.mapping_id,
            mapping_version=resp.mapping_version,
            status=resp.status,
            quarantined=resp.quarantined,
            value=resp.value,
            sentinel_json_ld=resp.sentinel_json_ld,
            disclosure_units_used=resp.disclosure_units_used,
            traceparent=resp.provenance_envelope.traceparent or tp,
            provenance_envelope=resp.provenance_envelope.model_dump(mode="json"),
        )


class HttpSidecarTarget:
    """Forwards connector observations over HTTP to a DriftBridge v0.3 sidecar with RBAC & traceparent."""

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str | None = None,
        timeout_s: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_token = api_token.strip() if api_token and api_token.strip() else None
        headers: dict[str, str] = {"content-type": "application/json"}
        if self._api_token:
            headers["X-API-Key"] = self._api_token
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout_s,
            headers=headers,
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"HttpSidecarTarget(base_url={self.base_url!r}, authenticated={bool(self._api_token)})"

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpSidecarTarget:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def translate(
        self,
        obs: SignalObservation,
        *,
        auto_repair: bool = True,
        traceparent: str | None = None,
    ) -> ConnectorOutcome:
        tp = resolve_traceparent(traceparent)
        resp = self._client.post(
            "/translate",
            params={"auto_repair": str(auto_repair).lower()},
            json=obs.model_dump(mode="json"),
            headers={"traceparent": tp},
        )
        resp.raise_for_status()
        data = resp.json()
        return ConnectorOutcome(
            mapping_id=str(data["mapping_id"]),
            mapping_version=int(data["mapping_version"]),
            status=MappingStatus(str(data["status"])),
            quarantined=bool(data["quarantined"]),
            value=data.get("value"),
            sentinel_json_ld=data.get("sentinel_json_ld"),
            disclosure_units_used=int(data.get("disclosure_units_used", 0)),
            traceparent=resp.headers.get("traceparent") or tp,
            provenance_envelope=data.get("provenance_envelope"),
        )
