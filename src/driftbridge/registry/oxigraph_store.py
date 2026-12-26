"""R1: Oxigraph-backed W3C RDF 1.2 + SSSOM + PROV-O versioned semantic mapping registry."""

from __future__ import annotations

import contextlib
import uuid
from datetime import datetime
from typing import Any

import pyoxigraph as ox

from driftbridge.core.models import (
    ImpactLevel,
    MappingRecord,
    MappingStatus,
    ValueType,
    utc_now,
)
from driftbridge.core.provenance import ProvenanceLogger, ProvenanceRecord
from driftbridge.registry.rdf_serializer import (
    DB_NS,
    PROV_NS,
    RDF_NS,
    SSSOM_NS,
    XSD_NS,
    mapping_record_to_rdf11_turtle,
)

_RDF_REIFIES = ox.NamedNode(f"{RDF_NS}reifies")
_DB_TRANSFORM_EXPR = ox.NamedNode(f"{DB_NS}transformExpr")
_DB_STATUS = ox.NamedNode(f"{DB_NS}status")
_DB_REASON = ox.NamedNode(f"{DB_NS}reason")
_PROV_GENERATED_BY = ox.NamedNode(f"{PROV_NS}wasGeneratedBy")
_PROV_ATTRIBUTED_TO = ox.NamedNode(f"{PROV_NS}wasAttributedTo")
_PROV_GENERATED_AT = ox.NamedNode(f"{PROV_NS}generatedAtTime")
_XSD_DATETIME = ox.NamedNode(f"{XSD_NS}dateTime")


class OxigraphMappingRegistry:
    """Versioned semantic mapping registry storing SSSOM + RDF 1.2 reifiers + PROV-O in Oxigraph."""

    def __init__(self, store_path: str | None = None) -> None:
        self._store_path = store_path
        self._store: ox.Store | None = ox.Store(store_path) if store_path else ox.Store()
        self._records: dict[str, dict[int, MappingRecord]] = {}
        self.provenance = ProvenanceLogger()
        if store_path is not None:
            self._hydrate_from_store()

    def close(self) -> None:
        """Flush and release the underlying Oxigraph/RocksDB store lock cleanly."""
        if self._store is not None:
            with contextlib.suppress(Exception):
                self._store.flush()
            self._store = None

    def register(self, record: MappingRecord, actor: str = "system") -> MappingRecord:
        versions = self._records.setdefault(record.mapping_id, {})
        if record.version in versions:
            raise ValueError(
                f"Mapping '{record.mapping_id}' version {record.version} already exists."
            )
        stored = record.model_copy(
            update={"created_by": actor if record.created_by == "system" else record.created_by}
        )
        versions[stored.version] = stored
        prov_rec = self.provenance.record_event(
            entity_iri=stored.resource_iri,
            agent_iri=actor,
            action="REGISTER_MAPPING",
            details={
                "mapping_id": stored.mapping_id,
                "version": stored.version,
                "status": stored.status.value,
                "transform_expr": stored.transform_expr,
            },
        )
        self._write_record_graph(stored, prov_rec, reason="initial registration", update_only_status=False)
        return stored

    def get_active(self, mapping_id: str) -> MappingRecord | None:
        versions = self._records.get(mapping_id)
        if not versions:
            return None
        for ver in sorted(versions.keys(), reverse=True):
            rec = versions[ver]
            if rec.status == MappingStatus.ACTIVE:
                return rec
        return None

    def get_latest(self, mapping_id: str) -> MappingRecord | None:
        versions = self._records.get(mapping_id)
        if not versions:
            return None
        latest_ver = max(versions.keys())
        return versions[latest_ver]

    def get_version(self, mapping_id: str, version: int) -> MappingRecord | None:
        return self._records.get(mapping_id, {}).get(version)

    def list_mappings(self, status: MappingStatus | None = None) -> list[MappingRecord]:
        results: list[MappingRecord] = []
        for mapping_id in sorted(self._records.keys()):
            latest = self.get_latest(mapping_id)
            if latest is None:
                continue
            if status is None or latest.status == status:
                results.append(latest)
        return results

    def history(self, mapping_id: str) -> list[MappingRecord]:
        versions = self._records.get(mapping_id, {})
        return [versions[v] for v in sorted(versions.keys())]

    def transition_status(
        self,
        mapping_id: str,
        new_status: MappingStatus,
        reason: str,
        actor: str,
    ) -> MappingRecord:
        latest = self.get_latest(mapping_id)
        if latest is None:
            raise KeyError(f"Unknown mapping_id: {mapping_id!r}")

        updated = latest.model_copy(update={"status": new_status})
        self._records[mapping_id][updated.version] = updated
        prov_rec = self.provenance.record_event(
            entity_iri=updated.resource_iri,
            agent_iri=actor,
            action=f"TRANSITION_{new_status.value}",
            details={
                "mapping_id": mapping_id,
                "version": updated.version,
                "from_status": latest.status.value,
                "to_status": new_status.value,
                "reason": reason,
            },
        )
        self._write_record_graph(updated, prov_rec, reason=reason, update_only_status=True)
        return updated

    def promote_new_version(
        self,
        mapping_id: str,
        updated: MappingRecord,
        actor: str,
        reason: str,
    ) -> MappingRecord:
        prev = self.get_latest(mapping_id)
        if prev is None:
            raise KeyError(f"Unknown mapping_id: {mapping_id!r}")

        deprecated_prev = prev.model_copy(update={"status": MappingStatus.DEPRECATED})
        self._records[mapping_id][prev.version] = deprecated_prev
        dep_prov = self.provenance.record_event(
            entity_iri=deprecated_prev.resource_iri,
            agent_iri=actor,
            action="DEPRECATE_MAPPING",
            details={
                "mapping_id": mapping_id,
                "version": deprecated_prev.version,
                "reason": f"Superseded by v{prev.version + 1}: {reason}",
            },
        )
        self._write_record_graph(
            deprecated_prev,
            dep_prov,
            reason=f"Superseded by v{prev.version + 1}",
            update_only_status=True,
        )

        next_version = prev.version + 1
        promoted = updated.model_copy(
            update={
                "mapping_id": mapping_id,
                "version": next_version,
                "status": MappingStatus.ACTIVE,
                "created_at": utc_now(),
                "created_by": actor,
                "previous_version_iri": prev.resource_iri,
            }
        )
        self._records[mapping_id][next_version] = promoted
        promo_prov = self.provenance.record_event(
            entity_iri=promoted.resource_iri,
            agent_iri=actor,
            action="PROMOTE_MAPPING",
            was_derived_from=[prev.resource_iri],
            details={
                "mapping_id": mapping_id,
                "version": next_version,
                "transform_expr": promoted.transform_expr,
                "source_unit": promoted.source_unit,
                "evidence_score": promoted.evidence_score,
                "attestation_id": promoted.attestation_id,
                "reason": reason,
            },
        )
        self._write_record_graph(promoted, promo_prov, reason=reason, update_only_status=False)
        return promoted

    def sparql_query(self, query: str) -> list[dict[str, str]]:
        solutions = self._store.query(query)
        rows: list[dict[str, str]] = []
        variables = list(solutions.variables)  # type: ignore[union-attr]
        for solution in solutions:  # type: ignore[union-attr]
            row: dict[str, str] = {}
            for var in variables:
                term: Any = solution[var]
                if term is not None:
                    row[var.value] = term.value if hasattr(term, "value") else str(term)
            rows.append(row)
        return rows

    def export_turtle(self, mapping_id: str | None = None) -> str:
        """Export canonical RDF 1.1 Turtle (rdflib/pyshacl safe) for target mapping(s)."""
        records: list[MappingRecord]
        if mapping_id is not None:
            latest = self.get_latest(mapping_id)
            records = [latest] if latest is not None else []
        else:
            records = [rec for versions in self._records.values() for rec in versions.values()]

        if not records:
            return f"@prefix db: <{DB_NS}> .\n"

        prefix_lines: list[str] = []
        body_blocks: list[str] = []
        for idx, rec in enumerate(records):
            ttl = mapping_record_to_rdf11_turtle(rec)
            lines = ttl.splitlines()
            if idx == 0:
                prefix_lines = [ln for ln in lines if ln.startswith("@prefix")]
            body_blocks.append("\n".join(ln for ln in lines if not ln.startswith("@prefix")).strip())
        return "\n".join(prefix_lines) + "\n\n" + "\n\n".join(body_blocks) + "\n"

    def export_rdf12_trig(self, mapping_id: str | None = None) -> str:
        """Export full W3C RDF 1.2 TriG including append-only rdf:reifies statement provenance."""
        if mapping_id is None:
            return self._store.dump(format=ox.RdfFormat.TRIG).decode("utf-8")

        tmp_store = ox.Store()
        for rec in self.history(mapping_id):
            graph = ox.NamedNode(rec.graph_iri)
            for quad in self._store.quads_for_pattern(None, None, None, graph):
                tmp_store.add(quad)
        return tmp_store.dump(format=ox.RdfFormat.TRIG).decode("utf-8")

    def export_sssom_tsv(self) -> str:
        """Export current latest mappings in standard SSSOM TSV format."""
        headers = [
            "subject_id",
            "predicate_id",
            "object_id",
            "mapping_justification",
            "confidence",
            "mapping_id",
            "version",
            "status",
            "source_unit",
            "target_unit",
            "transform_expr",
        ]
        lines = ["\t".join(headers)]
        for rec in self.list_mappings():
            lines.append(
                "\t".join(
                    [
                        rec.source_iri,
                        rec.predicate_iri,
                        rec.target_iri,
                        rec.justification,
                        f"{rec.confidence:.4f}",
                        rec.mapping_id,
                        str(rec.version),
                        rec.status.value,
                        rec.source_unit,
                        rec.target_unit,
                        rec.transform_expr,
                    ]
                )
            )
        return "\n".join(lines) + "\n"

    def _hydrate_from_store(self) -> None:
        """Reconstruct in-memory MappingRecord cache from a persistent Oxigraph store."""
        rows = self.sparql_query(
            f"""
            PREFIX db: <{DB_NS}>
            PREFIX sssom: <{SSSOM_NS}>
            PREFIX prov: <{PROV_NS}>
            SELECT ?mappingId ?version ?sourceIri ?targetIri ?predicateIri
                   ?justification ?confidence ?sourceModelVersion ?targetModelVersion
                   ?sourceUnit ?targetUnit ?transformExpr ?valueType ?allowNegative
                   ?boundaryDefinition ?signConvention ?aggregationWindow ?status
                   ?impactLevel ?createdAt ?createdBy ?expectedContextIri
                   ?evidenceScore ?attestationId ?previousVersionIri
            WHERE {{
              GRAPH ?g {{
                ?m a db:SemanticMapping ;
                   db:mappingId ?mappingId ;
                   db:version ?version ;
                   sssom:subject_id ?sourceIri ;
                   sssom:object_id ?targetIri ;
                   sssom:predicate_id ?predicateIri ;
                   sssom:mapping_justification ?justification ;
                   sssom:confidence ?confidence ;
                   db:sourceModelVersion ?sourceModelVersion ;
                   db:targetModelVersion ?targetModelVersion ;
                   db:sourceUnit ?sourceUnit ;
                   db:targetUnit ?targetUnit ;
                   db:transformExpr ?transformExpr ;
                   db:valueType ?valueType ;
                   db:allowNegative ?allowNegative ;
                   db:boundaryDefinition ?boundaryDefinition ;
                   db:signConvention ?signConvention ;
                   db:aggregationWindow ?aggregationWindow ;
                   db:status ?status ;
                   db:impactLevel ?impactLevel ;
                   prov:generatedAtTime ?createdAt ;
                   prov:wasAttributedTo ?createdBy .
                OPTIONAL {{ ?m db:expectedContextIri ?expectedContextIri }}
                OPTIONAL {{ ?m db:evidenceScore ?evidenceScore }}
                OPTIONAL {{ ?m db:attestationId ?attestationId }}
                OPTIONAL {{ ?m prov:wasRevisionOf ?previousVersionIri }}
              }}
            }}
            """
        )
        for row in rows:
            rec = MappingRecord(
                mapping_id=row["mappingId"],
                version=int(row["version"]),
                source_iri=row["sourceIri"],
                target_iri=row["targetIri"],
                predicate_iri=row["predicateIri"],
                justification=row["justification"],
                confidence=float(row["confidence"]),
                source_model_version=row["sourceModelVersion"],
                target_model_version=row["targetModelVersion"],
                source_unit=row["sourceUnit"],
                target_unit=row["targetUnit"],
                transform_expr=row["transformExpr"],
                value_type=ValueType(row["valueType"]),
                allow_negative=row["allowNegative"].lower() == "true",
                boundary_definition=row["boundaryDefinition"],
                sign_convention=row["signConvention"],
                aggregation_window=row["aggregationWindow"],
                status=MappingStatus(row["status"]),
                impact_level=ImpactLevel(row["impactLevel"]),
                created_at=datetime.fromisoformat(row["createdAt"]),
                created_by=row["createdBy"],
                expected_context_iri=row.get("expectedContextIri"),
                evidence_score=float(row["evidenceScore"]) if "evidenceScore" in row else None,
                attestation_id=row.get("attestationId"),
                previous_version_iri=row.get("previousVersionIri"),
            )
            self._records.setdefault(rec.mapping_id, {})[rec.version] = rec

    def _write_record_graph(
        self,
        record: MappingRecord,
        prov_rec: ProvenanceRecord,
        reason: str,
        *,
        update_only_status: bool,
    ) -> None:
        graph = ox.NamedNode(record.graph_iri)
        mapping_node = ox.NamedNode(record.resource_iri)

        if update_only_status:
            # Preserve append-only RDF 1.2 reifier lineage; replace only the current db:status triple
            for old_quad in list(self._store.quads_for_pattern(mapping_node, _DB_STATUS, None, graph)):
                self._store.remove(old_quad)
            self._store.add(ox.Quad(mapping_node, _DB_STATUS, ox.Literal(record.status.value), graph))
        else:
            self._store.remove_graph(graph)
            rdf11_ttl = mapping_record_to_rdf11_turtle(record)
            self._store.load(
                input=rdf11_ttl.encode("utf-8"),
                format=ox.RdfFormat.TURTLE,
                to_graph=graph,
            )

        # Attach append-only W3C RDF 1.2 statement-level reifier (Triple strictly in OBJECT position)
        status_stmt = ox.Triple(
            mapping_node,
            _DB_STATUS,
            ox.Literal(record.status.value),
        )
        stmts: list[ox.Triple] = [status_stmt]
        if not update_only_status:
            stmts.insert(
                0,
                ox.Triple(mapping_node, _DB_TRANSFORM_EXPR, ox.Literal(record.transform_expr)),
            )

        activity_node = ox.NamedNode(prov_rec.activity_iri)
        ts_lit = ox.Literal(prov_rec.timestamp.isoformat(), datatype=_XSD_DATETIME)
        for stmt in stmts:
            reifier = ox.NamedNode(
                f"https://w3id.org/driftbridge/reifier/{uuid.uuid4().hex[:12]}"
            )
            self._store.add(ox.Quad(reifier, _RDF_REIFIES, stmt, graph))
            self._store.add(ox.Quad(reifier, _PROV_GENERATED_BY, activity_node, graph))
            self._store.add(ox.Quad(reifier, _PROV_ATTRIBUTED_TO, ox.Literal(prov_rec.agent_iri), graph))
            self._store.add(ox.Quad(reifier, _PROV_GENERATED_AT, ts_lit, graph))
            self._store.add(ox.Quad(reifier, _DB_REASON, ox.Literal(reason), graph))
