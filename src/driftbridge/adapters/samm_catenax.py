"""Catena-X / Eclipse Tractus-X SAMM 2.2.0 Aspect JSON adapter with ⊥ quarantine wrapping."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from driftbridge.core.models import SignalObservation, utc_now
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown

_SAMM_URN_RE = re.compile(
    r"^urn:samm:(?P<namespace>[A-Za-z0-9._-]+):(?P<version>[0-9]+\.[0-9]+\.[0-9]+)#(?P<aspect>[A-Za-z0-9_]+)$"
)


class SammAspectAdapter:
    """Extracts SignalObservations from Catena-X SAMM 2.2.0 Aspect payloads and wraps ⊥ outputs."""

    def parse_samm_urn(self, aspect_urn: str) -> tuple[str, str, str]:
        """Parse `urn:samm:<namespace>:<version>#<Aspect>` into `(namespace, version, aspect)`."""
        match = _SAMM_URN_RE.match(aspect_urn.strip())
        if not match:
            raise ValueError(f"Invalid SAMM Aspect URN: {aspect_urn!r}")
        return match.group("namespace"), match.group("version"), match.group("aspect")

    def build_aspect_payload(
        self,
        *,
        aspect_urn: str,
        property_name: str,
        value: float | str,
        unit: str,
        catenax_id: str = "urn:uuid:bpn-supplier-001",
    ) -> dict[str, Any]:
        namespace, version, aspect = self.parse_samm_urn(aspect_urn)
        return {
            "catenaXId": catenax_id,
            "aspectUrn": aspect_urn,
            "sammNamespace": namespace,
            "sammVersion": version,
            "aspectName": aspect,
            "properties": {
                property_name: {
                    "value": value,
                    "unit": unit,
                }
            },
        }

    def extract_observation(
        self,
        payload: dict[str, Any],
        *,
        property_name: str,
        mapping_id: str,
        reference_signals: dict[str, float] | None = None,
        timestamp: datetime | None = None,
        include_unit_tag: bool = True,
    ) -> SignalObservation:
        aspect_urn = str(payload["aspectUrn"])
        namespace, version, _ = self.parse_samm_urn(aspect_urn)
        prop = payload["properties"][property_name]
        raw = prop["value"]
        if isinstance(raw, bool):
            raise TypeError(f"Boolean value not supported for SAMM property {property_name!r}.")
        typed_raw: float | str = raw if isinstance(raw, str) else float(raw)
        unit = str(prop["unit"]) if (include_unit_tag and "unit" in prop) else None

        return SignalObservation(
            mapping_id=mapping_id,
            timestamp=timestamp or utc_now(),
            raw_value=typed_raw,
            source_iri=f"urn:samm:{namespace}#{property_name}",
            source_model_version=version,
            source_unit=unit,
            reference_signals=dict(reference_signals or {}),
        )

    def wrap_translated_aspect(
        self,
        source_payload: dict[str, Any],
        property_name: str,
        value: float | str | UnknownSemanticValue,
        *,
        target_unit: str,
    ) -> dict[str, Any]:
        """Emit a consumer-side SAMM Aspect payload preserving explicit ⊥ on quarantine."""
        quarantined = is_unknown(value)
        prop_val: Any = value.to_json_ld() if quarantined else value
        return {
            "catenaXId": source_payload.get("catenaXId"),
            "aspectUrn": source_payload.get("aspectUrn"),
            "sammVersion": source_payload.get("sammVersion"),
            "semanticStatus": "QUARANTINED_BOTTOM" if quarantined else "ACTIVE",
            "properties": {
                property_name: {
                    "value": prop_val,
                    "unit": target_unit,
                }
            },
        }
