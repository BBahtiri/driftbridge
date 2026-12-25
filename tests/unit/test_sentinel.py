"""Unit tests for algebraically explicit UnknownSemanticValue (⊥) sentinel (Task 1)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from driftbridge.core.models import MappingStatus
from driftbridge.core.sentinel import (
    UNKNOWN_SEMANTIC_VALUE_TYPE,
    SemanticQuarantineError,
    UnknownSemanticValue,
    is_unknown,
)


def _make_sentinel() -> UnknownSemanticValue:
    return UnknownSemanticValue(
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        status=MappingStatus.QUARANTINED,
        reason="Unannounced unit shift detected (8x drop with constant deliveries)",
        quarantined_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
    )


def test_sentinel_rejects_coercion_and_ordering() -> None:
    u = _make_sentinel()

    assert is_unknown(u) is True
    assert is_unknown(0.0) is False
    assert is_unknown(None) is False
    assert u.symbol == "⊥"

    # Strictly distinct from numeric zero, float zero, empty string, and None
    assert (u == 0) is False
    assert (u == 0.0) is False
    assert (u is None) is False
    assert (u == None) is False  # noqa: E711
    assert (u == "") is False

    # Never silently coerces to float, int, or bool
    with pytest.raises(SemanticQuarantineError):
        float(u)
    with pytest.raises(SemanticQuarantineError):
        int(u)
    with pytest.raises(SemanticQuarantineError):
        bool(u)

    # Never allows ordering comparisons that could silently branch schedulers
    with pytest.raises(SemanticQuarantineError):
        _ = u < 50
    with pytest.raises(SemanticQuarantineError):
        _ = u <= 0
    with pytest.raises(SemanticQuarantineError):
        _ = u > 10
    with pytest.raises(SemanticQuarantineError):
        _ = u >= 0


def test_sentinel_algebraic_propagation_and_serialization() -> None:
    u = _make_sentinel()

    u_add = u + 10
    u_radd = 10 + u
    u_mul = 10 * u
    u_div = u / 2
    u_rdiv = 100 / u
    u_sub = u - 5
    u_rsub = 5 - u
    u_neg = -u

    for propagated in (u_add, u_radd, u_mul, u_div, u_rdiv, u_sub, u_rsub, u_neg):
        assert is_unknown(propagated)
        assert propagated.symbol == "⊥"
        assert len(propagated.lineage) >= 1

    json_ld = u.to_json_ld()
    assert json_ld["@type"] == UNKNOWN_SEMANTIC_VALUE_TYPE
    assert json_ld["symbol"] == "⊥"
    assert json_ld["mapping_id"] == u.mapping_id
    assert json_ld["status"] == "QUARANTINED"

    mcp_payload = u.to_mcp_payload()
    assert mcp_payload["is_quarantined"] is True
    assert mcp_payload["semantic_value"]["@type"] == UNKNOWN_SEMANTIC_VALUE_TYPE
    assert mcp_payload["semantic_value"]["symbol"] == "⊥"
