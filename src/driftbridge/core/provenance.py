"""PROV-O provenance graph builder and audit logger for DriftBridge."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from driftbridge.core.models import (
    EcosystemEnvelope,
    compute_evidence_hash,
    utc_now,
    validate_iri,
)

PROV_NS = "http://www.w3.org/ns/prov#"
DB_NS = "https://w3id.org/driftbridge/vocab#"
XSD_NS = "http://www.w3.org/2001/XMLSchema#"


def _ttl_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


class ProvenanceRecord(BaseModel):
    """Auditable PROV-O event linking an agent, activity, entity, and evidence hash."""

    activity_iri: str = Field(
        default_factory=lambda: f"https://w3id.org/driftbridge/activity/{uuid.uuid4().hex[:12]}"
    )
    entity_iri: str
    agent_iri: str
    action: str
    was_derived_from: list[str] = Field(default_factory=list)
    evidence_hash: str
    timestamp: datetime = Field(default_factory=utc_now)
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("activity_iri", "entity_iri")
    @classmethod
    def _validate_iris(cls, v: str) -> str:
        return validate_iri(v)

    @field_validator("was_derived_from")
    @classmethod
    def _validate_derived_iris(cls, values: list[str]) -> list[str]:
        return [validate_iri(v) for v in values]


class ProvenanceLogger:
    """Append-only PROV-O provenance log with RDF 1.1 Turtle and EcosystemEnvelope export."""

    def __init__(self, on_event: Any = None) -> None:
        self._events: list[ProvenanceRecord] = []
        self._seen_ids: set[str] = set()
        self._on_event = on_event

    def set_on_event(self, callback: Any) -> None:
        """Attach a persistence hook invoked for every newly recorded provenance event."""
        self._on_event = callback

    def hydrate(self, records: list[ProvenanceRecord]) -> None:
        """Restore persisted provenance records on sidecar startup without re-emitting hooks."""
        for rec in records:
            if rec.activity_iri not in self._seen_ids:
                self._events.append(rec)
                self._seen_ids.add(rec.activity_iri)

    def record_event(
        self,
        *,
        entity_iri: str,
        agent_iri: str,
        action: str,
        details: dict[str, Any] | None = None,
        was_derived_from: list[str] | None = None,
        timestamp: datetime | None = None,
    ) -> ProvenanceRecord:
        payload = details or {}
        rec = ProvenanceRecord(
            entity_iri=entity_iri,
            agent_iri=agent_iri,
            action=action,
            was_derived_from=list(was_derived_from or []),
            evidence_hash=compute_evidence_hash(
                {
                    "entity_iri": entity_iri,
                    "agent_iri": agent_iri,
                    "action": action,
                    "details": payload,
                }
            ),
            timestamp=timestamp or utc_now(),
            details=payload,
        )
        self._events.append(rec)
        self._seen_ids.add(rec.activity_iri)
        if self._on_event is not None:
            self._on_event(rec)
        return rec

    def list_events(self, entity_prefix: str | None = None) -> list[ProvenanceRecord]:
        if entity_prefix is None:
            return list(self._events)
        return [
            e
            for e in self._events
            if e.entity_iri.startswith(entity_prefix)
            or e.details.get("mapping_id") == entity_prefix
        ]

    def to_rdf_turtle(self, record: ProvenanceRecord) -> str:
        act_iri = validate_iri(record.activity_iri)
        ent_iri = validate_iri(record.entity_iri)
        lines = [
            f"@prefix prov: <{PROV_NS}> .",
            f"@prefix db: <{DB_NS}> .",
            f"@prefix xsd: <{XSD_NS}> .",
            "",
            f"<{act_iri}> a prov:Activity ;",
            f'    db:action "{_ttl_escape(record.action)}" ;',
            f'    prov:wasAssociatedWith "{_ttl_escape(record.agent_iri)}" ;',
            f'    prov:startedAtTime "{record.timestamp.isoformat()}"^^xsd:dateTime ;',
            f'    db:evidenceHash "{_ttl_escape(record.evidence_hash)}" ;',
            f'    db:detailsJson "{_ttl_escape(json.dumps(record.details, sort_keys=True, default=str))}" .',
            "",
            f"<{ent_iri}> a prov:Entity ;",
            f"    prov:wasGeneratedBy <{act_iri}> ;",
            f'    prov:wasAttributedTo "{_ttl_escape(record.agent_iri)}" ;',
            f'    prov:generatedAtTime "{record.timestamp.isoformat()}"^^xsd:dateTime .',
        ]
        for parent_iri in record.was_derived_from:
            lines.append(f"<{ent_iri}> prov:wasDerivedFrom <{validate_iri(parent_iri)}> .")
        return "\n".join(lines) + "\n"

    def to_envelope(
        self,
        record: ProvenanceRecord,
        traceparent: str | None = None,
    ) -> EcosystemEnvelope:
        return EcosystemEnvelope(
            provenance_iri=record.activity_iri,
            evidence_hash=record.evidence_hash,
            traceparent=traceparent,
            created_at=record.timestamp,
            payload={
                "action": record.action,
                "entity_iri": record.entity_iri,
                "agent_iri": record.agent_iri,
                "was_derived_from": record.was_derived_from,
                "details": record.details,
            },
        )
