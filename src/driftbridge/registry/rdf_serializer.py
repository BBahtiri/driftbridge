"""Canonical RDF 1.1 Turtle serializer shared by Oxigraph registry and SHACL validator."""

from __future__ import annotations

from driftbridge.core.models import MappingRecord, validate_iri

DB_NS = "https://w3id.org/driftbridge/vocab#"
SSSOM_NS = "https://w3id.org/sssom/"
PROV_NS = "http://www.w3.org/ns/prov#"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
SKOS_NS = "http://www.w3.org/2004/02/skos/core#"
XSD_NS = "http://www.w3.org/2001/XMLSchema#"


def ttl_escape(value: str) -> str:
    """Escape a Python string for safe Turtle double-quoted literals."""
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _iri_ref(iri: str) -> str:
    return f"<{validate_iri(iri)}>"


def mapping_record_to_rdf11_turtle(record: MappingRecord) -> str:
    """Serialize a MappingRecord to canonical RDF 1.1 Turtle compatible with rdflib/pyshacl."""
    lines = [
        f"@prefix db: <{DB_NS}> .",
        f"@prefix sssom: <{SSSOM_NS}> .",
        f"@prefix prov: <{PROV_NS}> .",
        f"@prefix skos: <{SKOS_NS}> .",
        f"@prefix xsd: <{XSD_NS}> .",
        "",
        f"{_iri_ref(record.resource_iri)} a db:SemanticMapping, prov:Entity ;",
        f'    db:mappingId "{ttl_escape(record.mapping_id)}" ;',
        f'    db:version "{record.version}"^^xsd:integer ;',
        f"    sssom:subject_id {_iri_ref(record.source_iri)} ;",
        f"    sssom:object_id {_iri_ref(record.target_iri)} ;",
        f"    sssom:predicate_id {_iri_ref(record.predicate_iri)} ;",
        f'    sssom:mapping_justification "{ttl_escape(record.justification)}" ;',
        f'    sssom:confidence "{record.confidence}"^^xsd:double ;',
        f'    db:sourceModelVersion "{ttl_escape(record.source_model_version)}" ;',
        f'    db:targetModelVersion "{ttl_escape(record.target_model_version)}" ;',
        f'    db:sourceUnit "{ttl_escape(record.source_unit)}" ;',
        f'    db:targetUnit "{ttl_escape(record.target_unit)}" ;',
        f'    db:transformExpr "{ttl_escape(record.transform_expr)}" ;',
        f'    db:valueType "{record.value_type.value}" ;',
        f'    db:allowNegative "{str(record.allow_negative).lower()}"^^xsd:boolean ;',
        f'    db:boundaryDefinition "{ttl_escape(record.boundary_definition)}" ;',
        f'    db:signConvention "{ttl_escape(record.sign_convention)}" ;',
        f'    db:aggregationWindow "{ttl_escape(record.aggregation_window)}" ;',
        f'    db:status "{record.status.value}" ;',
        f'    db:impactLevel "{record.impact_level.value}" ;',
        f'    prov:generatedAtTime "{record.created_at.isoformat()}"^^xsd:dateTime ;',
        f'    prov:wasAttributedTo "{ttl_escape(record.created_by)}"',
    ]
    if record.expected_context_iri is not None:
        lines[-1] += " ;"
        lines.append(f"    db:expectedContextIri {_iri_ref(record.expected_context_iri)}")
    if record.evidence_score is not None:
        lines[-1] += " ;"
        lines.append(f'    db:evidenceScore "{record.evidence_score}"^^xsd:double')
    if record.attestation_id is not None:
        lines[-1] += " ;"
        lines.append(f'    db:attestationId "{ttl_escape(record.attestation_id)}"')
    if record.previous_version_iri is not None:
        lines[-1] += " ;"
        lines.append(f"    prov:wasRevisionOf {_iri_ref(record.previous_version_iri)}")
    lines[-1] += " ."
    return "\n".join(lines) + "\n"
