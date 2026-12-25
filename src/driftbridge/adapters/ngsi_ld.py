"""FIWARE NGSI-LD / JSON-LD @context IRI expansion and ⊥ quarantine serialization adapter."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from driftbridge.core.models import SignalObservation, utc_now
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown

_ETSI_CORE_CONTEXT = "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context.jsonld"


class NgsiLdAdapter:
    """Expands NGSI-LD @context attribute IRIs to catch context collisions and emits typed ⊥."""

    def expand_attribute_iri(self, entity: dict[str, Any], attribute: str) -> str:
        """Resolve an NGSI-LD attribute key against @context (dict, string URL, or list)."""
        if attribute.startswith(("http://", "https://", "urn:")):
            return attribute

        ctx = entity.get("@context")
        merged_map: dict[str, str] = {}
        base_vocab: str | None = None
        external_contexts: list[str] = []

        ctx_items = ctx if isinstance(ctx, list) else ([ctx] if ctx is not None else [])
        for item in ctx_items:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned != _ETSI_CORE_CONTEXT:
                    external_contexts.append(cleaned)
            elif isinstance(item, dict):
                if "@vocab" in item and isinstance(item["@vocab"], str):
                    base_vocab = item["@vocab"]
                for k, v in item.items():
                    if k.startswith("@"):
                        continue
                    if isinstance(v, str):
                        merged_map[k] = v
                    elif isinstance(v, dict) and isinstance(v.get("@id"), str):
                        merged_map[k] = v["@id"]

        if attribute in merged_map:
            target = merged_map[attribute]
            if ":" in target and not target.startswith(("http://", "https://", "urn:")):
                prefix, local = target.split(":", 1)
                if prefix in merged_map:
                    return f"{merged_map[prefix]}{local}"
            return target

        if ":" in attribute:
            prefix, local = attribute.split(":", 1)
            if prefix in merged_map:
                return f"{merged_map[prefix]}{local}"

        if base_vocab is not None:
            return f"{base_vocab}{attribute}"

        if external_contexts:
            ext_base = external_contexts[-1].rstrip("#/")
            return f"{ext_base}#{attribute}"

        return f"urn:ngsi-ld:attr:{attribute}"

    def extract_observation(
        self,
        entity: dict[str, Any],
        attribute: str,
        *,
        mapping_id: str,
        model_version: str = "1.0.0",
        reference_signals: dict[str, float] | None = None,
        timestamp: datetime | None = None,
    ) -> SignalObservation:
        if attribute not in entity:
            raise KeyError(f"Attribute {attribute!r} missing from NGSI-LD entity.")

        attr_obj = entity[attribute]
        if isinstance(attr_obj, dict) and "value" in attr_obj:
            raw_val = attr_obj["value"]
            unit_code = attr_obj.get("unitCode")
        else:
            raw_val = attr_obj
            unit_code = None

        expanded_iri = self.expand_attribute_iri(entity, attribute)
        typed_val: float | str = raw_val if isinstance(raw_val, str) else float(raw_val)

        return SignalObservation(
            mapping_id=mapping_id,
            timestamp=timestamp or utc_now(),
            raw_value=typed_val,
            source_iri=expanded_iri,
            source_model_version=model_version,
            source_unit=str(unit_code) if unit_code is not None else None,
            context_iri=expanded_iri,
            reference_signals=dict(reference_signals or {}),
        )

    def wrap_translated_entity(
        self,
        entity_id: str,
        attribute: str,
        value: float | str | UnknownSemanticValue,
        *,
        entity_type: str = "DriftBridgeTranslatedSignal",
    ) -> dict[str, Any]:
        """Serialize a translated float/str or UnknownSemanticValue (⊥) into NGSI-LD JSON-LD."""
        prop_value: Any = value.to_json_ld() if is_unknown(value) else value
        return {
            "id": entity_id,
            "type": entity_type,
            "@context": [
                "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context.jsonld",
                {"db": "https://w3id.org/driftbridge/vocab#"},
            ],
            attribute: {
                "type": "Property",
                "value": prop_value,
            },
        }
