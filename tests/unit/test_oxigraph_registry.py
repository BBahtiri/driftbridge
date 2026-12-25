"""Unit tests for PROV-O provenance and Oxigraph RDF 1.2 + SSSOM registry (Task 2)."""

from __future__ import annotations

from datetime import UTC, datetime

import rdflib

from driftbridge.core.models import ImpactLevel, MappingRecord, MappingStatus
from driftbridge.core.provenance import ProvenanceLogger
from driftbridge.registry.oxigraph_store import OxigraphMappingRegistry
from driftbridge.registry.rdf_serializer import mapping_record_to_rdf11_turtle


def _sample_capacity_mapping() -> MappingRecord:
    return MappingRecord(
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        version=1,
        source_iri="urn:supplier:submodel:capacity#value",
        target_iri="urn:assembler:planning#hourly_throughput",
        source_model_version="1.0.0",
        target_model_version="1.0.0",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        status=MappingStatus.ACTIVE,
        confidence=1.0,
        impact_level=ImpactLevel.MEDIUM,
        created_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
        created_by="architect@assembler.example",
    )


def test_register_and_query_mapping_with_rdf12_reifier_provenance() -> None:
    registry = OxigraphMappingRegistry()
    record = _sample_capacity_mapping()
    registered = registry.register(record, actor="architect@assembler.example")

    assert registered.version == 1
    active = registry.get_active(record.mapping_id)
    assert active is not None
    assert active.transform_expr == "x / 8.0"
    assert registry.get_latest(record.mapping_id) == active

    rows = registry.sparql_query(
        """
        PREFIX sssom: <https://w3id.org/sssom/>
        PREFIX prov: <http://www.w3.org/ns/prov#>
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?m ?subj ?actor ?reifier WHERE {
          GRAPH ?g {
            ?m sssom:subject_id ?subj ;
               prov:wasAttributedTo ?actor .
            ?reifier rdf:reifies ?stmt .
          }
        }
        """
    )
    assert len(rows) >= 1
    assert rows[0]["subj"] == record.source_iri
    assert rows[0]["actor"] == "architect@assembler.example"

    # RDF 1.1 Turtle export must parse cleanly in rdflib (needed for pyshacl)
    turtle = registry.export_turtle(record.mapping_id)
    g = rdflib.Graph()
    g.parse(data=turtle, format="turtle")
    assert len(g) >= 10

    # Shared serializer matches registry RDF 1.1 output cleanly
    standalone_ttl = mapping_record_to_rdf11_turtle(record)
    g2 = rdflib.Graph()
    g2.parse(data=standalone_ttl, format="turtle")
    assert len(g2) >= 10

    # RDF 1.2 TriG export preserves rdf:reifies statement provenance
    trig = registry.export_rdf12_trig(record.mapping_id)
    assert "reifies" in trig or "<<" in trig


def test_versioned_promotion_from_quarantined_preserves_history() -> None:
    registry = OxigraphMappingRegistry()
    v1 = registry.register(_sample_capacity_mapping(), actor="architect@assembler.example")

    quarantined = registry.transition_status(
        v1.mapping_id,
        MappingStatus.QUARANTINED,
        reason="Detected 8x shift with steady deliveries",
        actor="driftbridge-detector",
    )
    assert quarantined.status == MappingStatus.QUARANTINED
    assert registry.get_active(v1.mapping_id) is None
    latest = registry.get_latest(v1.mapping_id)
    assert latest is not None
    assert latest.status == MappingStatus.QUARANTINED

    v2_candidate = v1.model_copy(
        update={
            "version": 2,
            "source_unit": "{units}/h",
            "transform_expr": "x",
            "status": MappingStatus.ACTIVE,
            "evidence_score": 0.94,
            "attestation_id": "att-supplier-001",
        }
    )
    v2 = registry.promote_new_version(
        v1.mapping_id,
        v2_candidate,
        actor="driftbridge-gate",
        reason="Verified via A2A attestation and shadow replay",
    )
    assert v2.version == 2
    assert v2.status == MappingStatus.ACTIVE
    assert v2.previous_version_iri == v1.resource_iri

    active = registry.get_active(v1.mapping_id)
    assert active is not None
    assert active.version == 2
    assert active.transform_expr == "x"

    old_v1 = registry.get_version(v1.mapping_id, 1)
    assert old_v1 is not None
    assert old_v1.status == MappingStatus.DEPRECATED

    hist = registry.history(v1.mapping_id)
    assert [m.version for m in hist] == [1, 2]


def test_sssom_tsv_export_and_provenance_envelope() -> None:
    registry = OxigraphMappingRegistry()
    v1 = registry.register(_sample_capacity_mapping())
    tsv = registry.export_sssom_tsv()
    lines = tsv.strip().splitlines()
    assert lines[0].startswith("subject_id\tpredicate_id\tobject_id\tmapping_justification\tconfidence")
    assert v1.source_iri in lines[1]
    assert v1.target_iri in lines[1]

    logger = ProvenanceLogger()
    rec = logger.record_event(
        entity_iri=v1.resource_iri,
        agent_iri="urn:agent:driftbridge",
        action="REGISTER_MAPPING",
        details={"mapping_id": v1.mapping_id, "version": 1},
    )
    env = logger.to_envelope(rec)
    assert env.schema_version == "driftbridge.ecosystem.v1"
    assert env.provenance_iri == rec.activity_iri
    assert len(env.evidence_hash) == 64

    prov_ttl = logger.to_rdf_turtle(rec)
    g = rdflib.Graph()
    g.parse(data=prov_ttl, format="turtle")
    assert len(g) >= 4
