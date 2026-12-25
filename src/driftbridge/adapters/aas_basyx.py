"""Eclipse BaSyx AAS v3.1.2 Submodel/Property adapter with typed ⊥ quarantine qualifiers."""

from __future__ import annotations

from datetime import datetime

from basyx.aas import model as aas_model
from basyx.aas.model import datatypes
from pydantic import BaseModel

from driftbridge.core.models import SignalObservation, utc_now
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown

DRIFTBRIDGE_SEMANTIC_STATUS_QUALIFIER = "https://w3id.org/driftbridge/vocab#SemanticStatus"
DRIFTBRIDGE_QUARANTINE_REASON_QUALIFIER = "https://w3id.org/driftbridge/vocab#QuarantineReason"
DRIFTBRIDGE_UNIT_QUALIFIER = "https://w3id.org/driftbridge/vocab#ucumUnit"
DRIFTBRIDGE_MODEL_VERSION_QUALIFIER = "https://w3id.org/driftbridge/vocab#modelVersion"


def _parse_aas_version_revision(model_version: str) -> tuple[str, str]:
    """Map semver strings like '1.0.0' into AAS Part 1 v3.1.2 VersionType/RevisionType digits."""
    parts = [p for p in model_version.strip().split(".") if p.isdigit()]
    ver = parts[0][:4] if parts else "1"
    rev = parts[1][:4] if len(parts) > 1 else "0"
    return ver, rev


class PropertySpec(BaseModel):
    """Typed specification for constructing an AAS Submodel Property."""

    semantic_id: str
    value: float | str
    unit: str


class BaSyxAASAdapter:
    """Translates between Eclipse BaSyx AAS v3.1.2 Submodels and DriftBridge SignalObservations."""

    def build_supplier_submodel(
        self,
        *,
        asset_id: str,
        properties: dict[str, PropertySpec],
        model_version: str = "1.0.0",
        submodel_id: str | None = None,
    ) -> aas_model.Submodel:
        elements: list[aas_model.SubmodelElement] = []
        for id_short, spec in properties.items():
            val_type = datatypes.String if isinstance(spec.value, str) else datatypes.Double
            prop = aas_model.Property(
                id_short=id_short,
                value_type=val_type,
                value=spec.value,
                semantic_id=aas_model.ExternalReference(
                    key=(
                        aas_model.Key(
                            type_=aas_model.KeyTypes.GLOBAL_REFERENCE,
                            value=spec.semantic_id,
                        ),
                    )
                ),
                qualifier=(
                    aas_model.Qualifier(
                        type_=DRIFTBRIDGE_UNIT_QUALIFIER,
                        value_type=datatypes.String,
                        value=spec.unit,
                    ),
                ),
            )
            elements.append(prop)

        aas_ver, aas_rev = _parse_aas_version_revision(model_version)
        return aas_model.Submodel(
            id_=submodel_id or f"{asset_id}/submodels/telemetry",
            id_short="TelemetrySubmodel",
            administration=aas_model.AdministrativeInformation(version=aas_ver, revision=aas_rev),
            qualifier=(
                aas_model.Qualifier(
                    type_=DRIFTBRIDGE_MODEL_VERSION_QUALIFIER,
                    value_type=datatypes.String,
                    value=model_version,
                ),
            ),
            submodel_element=elements,
        )

    def extract_observation(
        self,
        *,
        submodel: aas_model.Submodel,
        property_id_short: str,
        mapping_id: str,
        reference_signals: dict[str, float] | None = None,
        timestamp: datetime | None = None,
    ) -> SignalObservation:
        elem = submodel.get_referable(property_id_short)
        if not isinstance(elem, aas_model.Property):
            raise TypeError(
                f"AAS element {property_id_short!r} is not a Property (got {type(elem).__name__})."
            )
        if elem.value is None:
            raise ValueError(f"AAS Property {property_id_short!r} has None value.")

        semantic_iri = f"{submodel.id}#{property_id_short}"
        if elem.semantic_id is not None and elem.semantic_id.key:
            semantic_iri = elem.semantic_id.key[0].value

        unit_val: str | None = None
        for qual in elem.qualifier:
            if qual.type == DRIFTBRIDGE_UNIT_QUALIFIER and qual.value is not None:
                unit_val = str(qual.value)
                break

        model_ver = "1.0.0"
        for sm_qual in submodel.qualifier:
            if sm_qual.type == DRIFTBRIDGE_MODEL_VERSION_QUALIFIER and sm_qual.value is not None:
                model_ver = str(sm_qual.value)
                break
        else:
            if submodel.administration is not None and submodel.administration.version:
                rev = submodel.administration.revision or "0"
                model_ver = f"{submodel.administration.version}.{rev}.0"

        raw: float | str = elem.value if isinstance(elem.value, str) else float(elem.value)
        return SignalObservation(
            mapping_id=mapping_id,
            timestamp=timestamp or utc_now(),
            raw_value=raw,
            source_iri=semantic_iri,
            source_model_version=model_ver,
            source_unit=unit_val,
            reference_signals=dict(reference_signals or {}),
        )

    def apply_translation_to_submodel(
        self,
        target_submodel: aas_model.Submodel,
        property_id_short: str,
        value: float | str | UnknownSemanticValue,
    ) -> aas_model.Property:
        """Write a translated value or an explicit QUARANTINED_BOTTOM (⊥) qualifier onto target AAS."""
        existing = None
        for elem in list(target_submodel.submodel_element):
            if elem.id_short == property_id_short:
                existing = elem
                break
        if existing is not None:
            target_submodel.submodel_element.remove(existing)

        if is_unknown(value):
            prop = aas_model.Property(
                id_short=property_id_short,
                value_type=datatypes.String,
                value=None,
                qualifier=(
                    aas_model.Qualifier(
                        type_=DRIFTBRIDGE_SEMANTIC_STATUS_QUALIFIER,
                        value_type=datatypes.String,
                        value="QUARANTINED_BOTTOM",
                    ),
                    aas_model.Qualifier(
                        type_=DRIFTBRIDGE_QUARANTINE_REASON_QUALIFIER,
                        value_type=datatypes.String,
                        value=value.reason,
                    ),
                ),
            )
        else:
            val_type = datatypes.String if isinstance(value, str) else datatypes.Double
            prop = aas_model.Property(
                id_short=property_id_short,
                value_type=val_type,
                value=value,
                qualifier=(
                    aas_model.Qualifier(
                        type_=DRIFTBRIDGE_SEMANTIC_STATUS_QUALIFIER,
                        value_type=datatypes.String,
                        value="ACTIVE",
                    ),
                ),
            )

        target_submodel.submodel_element.add(prop)
        return prop
