"""Core domain models and shared ecosystem envelopes for DriftBridge (LCIM-5)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def compute_evidence_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest over canonical JSON."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MappingStatus(StrEnum):
    """Lifecycle states of a versioned inter-twin semantic mapping."""

    ACTIVE = "ACTIVE"
    SUSPECT = "SUSPECT"
    QUARANTINED = "QUARANTINED"
    REPAIR_CANDIDATE = "REPAIR_CANDIDATE"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    DEPRECATED = "DEPRECATED"


class ValueType(StrEnum):
    """Semantic value domain of a mapped signal."""

    NUMERIC = "NUMERIC"
    CATEGORICAL = "CATEGORICAL"


class ImpactLevel(StrEnum):
    """Operational impact tier governing auto-promotion vs human-steward escalation."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class DriftClassification(StrEnum):
    """Outcome of R3 cross-signal drift detection and fault discrimination."""

    HEALTHY = "HEALTHY"
    SUSPECT = "SUSPECT"
    DRIFT_CONFIRMED = "DRIFT_CONFIRMED"
    PHYSICAL_DISRUPTION = "PHYSICAL_DISRUPTION"


_IRI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_IRI_FORBIDDEN_RE = re.compile(r'[\x00-\x20<>"{}|^`\\]')


def validate_iri(value: str) -> str:
    """Strictly validate an RFC 3987 / Turtle IRIREF string to prevent RDF/Turtle injection."""
    if not isinstance(value, str) or not value:
        raise ValueError("IRI must be a non-empty string.")
    if not _IRI_SCHEME_RE.match(value):
        raise ValueError(f"IRI must begin with a valid scheme (e.g. https:, urn:): {value!r}")
    if _IRI_FORBIDDEN_RE.search(value):
        raise ValueError(f"IRI contains illegal RFC 3987 / Turtle IRIREF character(s): {value!r}")
    return value


class MappingRecord(BaseModel):
    """Versioned SSSOM + RDF 1.2 + PROV-O semantic mapping record."""

    mapping_id: str = Field(..., min_length=1)
    version: int = Field(default=1, ge=1)
    source_iri: str = Field(..., min_length=1)
    target_iri: str = Field(..., min_length=1)
    predicate_iri: str = Field(default="http://www.w3.org/2004/02/skos/core#exactMatch")
    source_model_version: str = Field(default="1.0.0", min_length=1)
    target_model_version: str = Field(default="1.0.0", min_length=1)
    source_unit: str = Field(..., min_length=1)
    target_unit: str = Field(..., min_length=1)
    transform_expr: str = Field(default="x", min_length=1)
    value_type: ValueType = Field(default=ValueType.NUMERIC)
    allow_negative: bool = Field(default=False)
    expected_context_iri: str | None = Field(default=None)
    boundary_definition: str = Field(default="default", min_length=1)
    sign_convention: str = Field(default="positive_outflow", min_length=1)
    aggregation_window: str = Field(default="instantaneous", min_length=1)
    status: MappingStatus = Field(default=MappingStatus.ACTIVE)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    impact_level: ImpactLevel = Field(default=ImpactLevel.MEDIUM)
    justification: str = Field(default="semapv:ManualMappingCuration", min_length=1)
    evidence_score: float | None = Field(default=None, ge=0.0, le=1.0)
    attestation_id: str | None = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
    created_by: str = Field(default="system", min_length=1)
    previous_version_iri: str | None = Field(default=None)

    @field_validator("source_iri", "target_iri", "predicate_iri")
    @classmethod
    def _validate_required_iris(cls, v: str) -> str:
        return validate_iri(v)

    @field_validator("expected_context_iri", "previous_version_iri")
    @classmethod
    def _validate_optional_iris(cls, v: str | None) -> str | None:
        return None if v is None else validate_iri(v)

    @property
    def _iri_slug(self) -> str:
        return re.sub(r"[^A-Za-z0-9._-]", "_", self.mapping_id)

    @property
    def resource_iri(self) -> str:
        return f"https://w3id.org/driftbridge/mapping/{self._iri_slug}/v{self.version}"

    @property
    def graph_iri(self) -> str:
        return f"https://w3id.org/driftbridge/graph/mapping/{self._iri_slug}/v{self.version}"


class SignalObservation(BaseModel):
    """Single observed message crossing a federated twin boundary."""

    mapping_id: str = Field(..., min_length=1)
    timestamp: datetime = Field(default_factory=utc_now)
    raw_value: float | str
    source_iri: str = Field(..., min_length=1)
    source_model_version: str = Field(default="1.0.0", min_length=1)
    source_unit: str | None = Field(default=None)
    context_iri: str | None = Field(default=None)
    reference_signals: dict[str, float] = Field(default_factory=dict)


class BaselineSnapshot(BaseModel):
    """Frozen pre-drift baseline statistics for scale-invariant residual verification."""

    mapping_id: str
    sample_count: int = Field(..., ge=1)
    mapped_median: float
    mapped_mad: float = Field(..., ge=0.0)
    mapped_min: float
    mapped_max: float
    ref_ratios: dict[str, float] = Field(default_factory=dict)
    ref_ratio_sigmas: dict[str, float] = Field(default_factory=dict)
    baseline_sign: int | None = Field(default=None)


class DriftAlert(BaseModel):
    """Structured R3 detection alert emitted for semantic drift or physical disruption."""

    alert_id: str = Field(default_factory=lambda: f"alert-{uuid.uuid4().hex[:12]}")
    mapping_id: str
    classification: DriftClassification
    reasons: list[str] = Field(default_factory=list)
    recommended_scopes: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=utc_now)


class QuarantineReceipt(BaseModel):
    """Machine-readable receipt emitted whenever a mapping enters quarantine (⊥)."""

    mapping_id: str
    mapping_version: int
    status: MappingStatus
    reason: str
    quarantined_at: datetime = Field(default_factory=utc_now)
    symbol: Literal["⊥"] = "⊥"


class EvidenceBundle(BaseModel):
    """Decomposed evidence score inputs for the R4 conjunctive acceptance gate."""

    attestation_valid: bool
    attestation_id: str | None = None
    residual_score: float = Field(..., ge=0.0, le=1.0)
    unit_exact_score: float = Field(..., ge=0.0, le=1.0)
    composite_score: float = Field(..., ge=0.0, le=1.0)


class EcosystemEnvelope(BaseModel):
    """Shared provenance & evidence envelope for DriftBridge / ForkTwin / CovenantDT interop."""

    schema_version: Literal["driftbridge.ecosystem.v1"] = "driftbridge.ecosystem.v1"
    event_id: str = Field(default_factory=lambda: f"evt-{uuid.uuid4().hex[:12]}")
    traceparent: str | None = Field(default=None)
    producer: Literal["driftbridge"] = "driftbridge"
    provenance_iri: str
    evidence_hash: str
    created_at: datetime = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def wrap(
        cls,
        *,
        provenance_iri: str,
        payload: dict[str, Any],
        traceparent: str | None = None,
    ) -> EcosystemEnvelope:
        return cls(
            provenance_iri=provenance_iri,
            evidence_hash=compute_evidence_hash(payload),
            traceparent=traceparent,
            payload=payload,
        )


@runtime_checkable
class SidecarProtocol(Protocol):
    """Shared runtime interface consumed by MCP, HTTP API, and benchmark adapters."""

    def process_observation(
        self,
        obs: SignalObservation,
        auto_repair: bool = True,
        budget: Any | None = None,
    ) -> Any: ...

    def get_mapping_status(self, mapping_id: str) -> MappingRecord | None: ...

    def list_mappings(self, status: MappingStatus | None = None) -> list[MappingRecord]: ...

    def list_quarantined_mappings(self) -> list[MappingRecord]: ...

    def inspect_provenance(self, mapping_id: str) -> list[Any]: ...

    def request_repair(self, mapping_id: str, budget: Any | None = None) -> Any: ...

    def approve_repair(self, mapping_id: str, steward: str) -> MappingRecord: ...

    def reject_repair(self, mapping_id: str, steward: str, reason: str) -> MappingRecord: ...
