"""Strict partial-disclosure scope enforcement and Privacy Disclosure Budget accounting."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

ALLOWED_SCOPES: frozenset[str] = frozenset(
    {
        "unit",
        "time_base",
        "boundary_definition",
        "sign_convention",
        "iri_canonical",
        "model_version",
        "aggregation_window",
    }
)

SCOPE_COSTS: dict[str, int] = {
    "unit": 1,
    "time_base": 1,
    "boundary_definition": 2,
    "sign_convention": 1,
    "iri_canonical": 1,
    "model_version": 1,
    "aggregation_window": 1,
}


class ScopeViolationError(PermissionError):
    """Raised when a negotiation query requests disallowed/over-broad semantic fields."""


class PrivacyBudgetExceededError(PermissionError):
    """Raised when a negotiation query would exceed the configured Privacy Disclosure Budget."""


def validate_scopes(scopes: Sequence[str]) -> list[str]:
    """Validate that every requested scope is strictly within ALLOWED_SCOPES."""
    if not scopes:
        raise ScopeViolationError("At least one allowed semantic scope must be requested.")
    dedup = list(dict.fromkeys(scopes))
    disallowed = [s for s in dedup if s not in ALLOWED_SCOPES]
    if disallowed:
        raise ScopeViolationError(
            f"Disallowed semantic disclosure scope(s): {disallowed}. "
            f"Permitted scopes: {sorted(ALLOWED_SCOPES)}."
        )
    return dedup


class PrivacyBudgetTracker:
    """Tracks cumulative disclosure units spent across a negotiation incident/session."""

    def __init__(self, max_budget: int = 6, session_id: str | None = None) -> None:
        if max_budget < 1:
            raise ValueError("max_budget must be >= 1.")
        self.max_budget = max_budget
        self.session_id = session_id or f"inc-{uuid.uuid4().hex[:12]}"
        self._spent = 0
        self._disclosed_per_iri: dict[str, set[str]] = {}

    @property
    def spent(self) -> int:
        return self._spent

    @property
    def remaining(self) -> int:
        return max(0, self.max_budget - self._spent)

    def estimate_cost(self, scopes: Sequence[str], iri: str | None = None) -> int:
        valid = validate_scopes(scopes)
        already = self._disclosed_per_iri.get(iri, set()) if iri else set()
        return sum(SCOPE_COSTS[s] for s in valid if s not in already)

    def consume(self, scopes: Sequence[str], iri: str | None = None) -> int:
        valid = validate_scopes(scopes)
        already = self._disclosed_per_iri.get(iri, set()) if iri else set()
        new_scopes = [s for s in valid if s not in already]
        cost = sum(SCOPE_COSTS[s] for s in new_scopes)
        if self._spent + cost > self.max_budget:
            raise PrivacyBudgetExceededError(
                f"Privacy disclosure budget exceeded: spent={self._spent}, "
                f"requested_cost={cost}, max_budget={self.max_budget}, scopes={new_scopes}."
            )
        self._spent += cost
        if iri is not None:
            self._disclosed_per_iri.setdefault(iri, set()).update(new_scopes)
        return cost
