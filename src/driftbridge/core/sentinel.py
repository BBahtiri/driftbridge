"""R2: Algebraically explicit UnknownSemanticValue (⊥) quarantine sentinel."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, TypeGuard

from driftbridge.core.models import MappingStatus

UNKNOWN_SEMANTIC_VALUE_TYPE = "https://w3id.org/driftbridge/vocab#UnknownSemanticValue"


class SemanticQuarantineError(RuntimeError):
    """Raised when downstream code attempts unsafe coercion or ordering on ⊥."""


@dataclass(frozen=True, eq=False)
class UnknownSemanticValue:
    """Explicit non-translation sentinel (⊥) strictly distinct from 0, 0.0, None, or NaN."""

    mapping_id: str
    status: MappingStatus = MappingStatus.QUARANTINED
    reason: str = "Semantic mapping quarantined"
    quarantined_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    lineage: tuple[str, ...] = field(default_factory=tuple)
    symbol: Literal["⊥"] = "⊥"

    def _propagate(self, op_desc: str) -> UnknownSemanticValue:
        return UnknownSemanticValue(
            mapping_id=self.mapping_id,
            status=self.status,
            reason=self.reason,
            quarantined_at=self.quarantined_at,
            lineage=(*self.lineage, op_desc),
        )

    def __float__(self) -> float:
        raise SemanticQuarantineError(
            f"Cannot coerce UnknownSemanticValue (⊥) for '{self.mapping_id}' to float: {self.reason}"
        )

    def __int__(self) -> int:
        raise SemanticQuarantineError(
            f"Cannot coerce UnknownSemanticValue (⊥) for '{self.mapping_id}' to int: {self.reason}"
        )

    def __bool__(self) -> bool:
        raise SemanticQuarantineError(
            f"Cannot evaluate truthiness of UnknownSemanticValue (⊥) for '{self.mapping_id}'; "
            "check is_unknown(value) explicitly."
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, UnknownSemanticValue):
            return False
        return (
            self.mapping_id == other.mapping_id
            and self.status == other.status
            and self.reason == other.reason
            and self.quarantined_at == other.quarantined_at
            and self.lineage == other.lineage
        )

    def __hash__(self) -> int:
        return hash((self.mapping_id, self.status, self.reason, self.quarantined_at, self.lineage))

    def _forbid_ordering(self, op: str) -> Any:
        raise SemanticQuarantineError(
            f"Ordering comparison '{op}' is forbidden on UnknownSemanticValue (⊥) "
            f"for '{self.mapping_id}'."
        )

    def __lt__(self, other: object) -> bool:
        return self._forbid_ordering("<")

    def __le__(self, other: object) -> bool:
        return self._forbid_ordering("<=")

    def __gt__(self, other: object) -> bool:
        return self._forbid_ordering(">")

    def __ge__(self, other: object) -> bool:
        return self._forbid_ordering(">=")

    def __add__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"⊥ + {other!r}")

    def __radd__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"{other!r} + ⊥")

    def __sub__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"⊥ - {other!r}")

    def __rsub__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"{other!r} - ⊥")

    def __mul__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"⊥ * {other!r}")

    def __rmul__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"{other!r} * ⊥")

    def __truediv__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"⊥ / {other!r}")

    def __rtruediv__(self, other: object) -> UnknownSemanticValue:
        return self._propagate(f"{other!r} / ⊥")

    def __neg__(self) -> UnknownSemanticValue:
        return self._propagate("-⊥")

    def __pos__(self) -> UnknownSemanticValue:
        return self._propagate("+⊥")

    def to_json_ld(self) -> dict[str, Any]:
        return {
            "@type": UNKNOWN_SEMANTIC_VALUE_TYPE,
            "symbol": self.symbol,
            "mapping_id": self.mapping_id,
            "status": self.status.value,
            "reason": self.reason,
            "quarantined_at": self.quarantined_at.isoformat(),
            "lineage": list(self.lineage),
        }

    def to_mcp_payload(self) -> dict[str, Any]:
        return {
            "is_quarantined": True,
            "value": None,
            "semantic_value": self.to_json_ld(),
        }


def is_unknown(value: Any) -> TypeGuard[UnknownSemanticValue]:
    """Explicitly test whether a value is the quarantine sentinel ⊥."""
    return isinstance(value, UnknownSemanticValue)
