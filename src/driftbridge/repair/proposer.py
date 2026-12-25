"""Neuro-symbolic candidate mapping proposer driven by scoped A2A attestations and baseline residuals."""

from __future__ import annotations

from typing import Protocol

import numpy as np
from pydantic import BaseModel

from driftbridge.core.models import (
    BaselineSnapshot,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.negotiation.a2a_protocol import SignedSemanticAttestation
from driftbridge.validation.ucum import UcumValidationMode, UcumValidator


class RepairCandidate(BaseModel):
    """Proposed repaired mapping hypothesis awaiting deterministic symbolic gate evaluation."""

    mapping_id: str
    proposed_record: MappingRecord
    proposer_name: str = "neuro-symbolic-deterministic"
    validation_mode: UcumValidationMode = UcumValidationMode.EXACT
    rationale: str = ""
    attestation: SignedSemanticAttestation | None = None


class RepairProposer(Protocol):
    """Pluggable protocol allowing deterministic or LLM-backed candidate proposers."""

    def propose(
        self,
        current: MappingRecord,
        attestation: SignedSemanticAttestation,
        recent_observations: list[SignalObservation],
        baseline: BaselineSnapshot | None = None,
    ) -> RepairCandidate: ...


class NeuroSymbolicRepairProposer:
    """Synthesizes repaired mappings from partner-attested metadata, UCUM algebra, and baseline fits."""

    def __init__(self, ucum_validator: UcumValidator | None = None) -> None:
        self._ucum = ucum_validator or UcumValidator()

    def propose(
        self,
        current: MappingRecord,
        attestation: SignedSemanticAttestation,
        recent_observations: list[SignalObservation],
        baseline: BaselineSnapshot | None = None,
    ) -> RepairCandidate:
        disclosed = attestation.disclosed_fields
        next_version = current.version + 1
        new_model_version = disclosed.get("model_version", attestation.model_version)

        # Case 1: Categorical / IRI collision repair (S07)
        if current.value_type == ValueType.CATEGORICAL:
            new_iri = disclosed.get("iri_canonical", current.source_iri)
            proposed = current.model_copy(
                update={
                    "version": next_version,
                    "source_iri": new_iri,
                    "expected_context_iri": new_iri,
                    "source_model_version": new_model_version,
                    "transform_expr": "x",
                    "status": MappingStatus.REPAIR_CANDIDATE,
                    "justification": "semapv:CompositeMatching",
                    "previous_version_iri": current.resource_iri,
                }
            )
            return RepairCandidate(
                mapping_id=current.mapping_id,
                proposed_record=proposed,
                validation_mode=UcumValidationMode.CATEGORICAL,
                rationale=f"Disambiguated categorical IRI to attested canonical IRI {new_iri!r}.",
                attestation=attestation,
            )

        new_unit = disclosed.get("unit", current.source_unit)
        new_sign = disclosed.get("sign_convention", current.sign_convention)
        new_boundary = disclosed.get("boundary_definition", current.boundary_definition)
        new_agg = disclosed.get("aggregation_window", current.aggregation_window)

        # Case 2: Attested sign convention inversion (S09)
        if new_sign != current.sign_convention:
            base_expr = self._ucum.synthesize_transform(new_unit, current.target_unit) or "x"
            expr = "-x" if base_expr == "x" else f"-({base_expr})"
            proposed = current.model_copy(
                update={
                    "version": next_version,
                    "source_unit": new_unit,
                    "source_model_version": new_model_version,
                    "sign_convention": new_sign,
                    "transform_expr": expr,
                    "status": MappingStatus.REPAIR_CANDIDATE,
                    "justification": "semapv:CompositeMatching",
                    "previous_version_iri": current.resource_iri,
                }
            )
            return RepairCandidate(
                mapping_id=current.mapping_id,
                proposed_record=proposed,
                validation_mode=UcumValidationMode.SIGN_FLIPPED,
                rationale=f"Sign convention changed {current.sign_convention!r} -> {new_sign!r}; synthesized {expr!r}.",
                attestation=attestation,
            )

        # Case 3: Attested unit / time-base / cost-basis / SAMM version unit shift (S01-S04, S06, S08, S10)
        if new_unit != current.source_unit:
            synthesized = self._ucum.synthesize_transform(new_unit, current.target_unit)
            expr = synthesized if synthesized is not None else current.transform_expr
            proposed = current.model_copy(
                update={
                    "version": next_version,
                    "source_unit": new_unit,
                    "source_model_version": new_model_version,
                    "boundary_definition": new_boundary,
                    "aggregation_window": new_agg,
                    "transform_expr": expr,
                    "status": MappingStatus.REPAIR_CANDIDATE,
                    "justification": "semapv:CompositeMatching",
                    "previous_version_iri": current.resource_iri,
                }
            )
            return RepairCandidate(
                mapping_id=current.mapping_id,
                proposed_record=proposed,
                validation_mode=UcumValidationMode.EXACT,
                rationale=f"UCUM unit changed {current.source_unit!r} -> {new_unit!r}; synthesized {expr!r}.",
                attestation=attestation,
            )

        # Case 4: Attested conceptual boundary or aggregation window shift (S05, S11)
        if new_boundary != current.boundary_definition or new_agg != current.aggregation_window:
            prefer_mult = (
                new_agg != current.aggregation_window
                and new_boundary == current.boundary_definition
            )
            expr = self._fit_empirical_correction(
                recent_observations,
                baseline,
                prefer_multiplicative=prefer_mult,
            )
            proposed = current.model_copy(
                update={
                    "version": next_version,
                    "source_unit": new_unit,
                    "source_model_version": new_model_version,
                    "boundary_definition": new_boundary,
                    "aggregation_window": new_agg,
                    "transform_expr": expr,
                    "status": MappingStatus.REPAIR_CANDIDATE,
                    "justification": "semapv:CompositeMatching",
                    "previous_version_iri": current.resource_iri,
                }
            )
            return RepairCandidate(
                mapping_id=current.mapping_id,
                proposed_record=proposed,
                validation_mode=UcumValidationMode.DIMENSIONALITY_ONLY,
                rationale=(
                    f"Non-unit semantic shift (boundary={new_boundary!r}, agg={new_agg!r}); "
                    f"empirically fitted correction {expr!r} for human-governed review."
                ),
                attestation=attestation,
            )

        # Fallback: version bump or unchanged unit with attested metadata
        proposed = current.model_copy(
            update={
                "version": next_version,
                "source_model_version": new_model_version,
                "status": MappingStatus.REPAIR_CANDIDATE,
                "justification": "semapv:CompositeMatching",
                "previous_version_iri": current.resource_iri,
            }
        )
        return RepairCandidate(
            mapping_id=current.mapping_id,
            proposed_record=proposed,
            validation_mode=UcumValidationMode.EXACT,
            rationale="Aligned model version metadata with partner attestation.",
            attestation=attestation,
        )

    def _fit_empirical_correction(
        self,
        recent_observations: list[SignalObservation],
        baseline: BaselineSnapshot | None,
        *,
        prefer_multiplicative: bool = False,
    ) -> str:
        """Fit a clean additive or multiplicative correction against BaselineSnapshot."""
        raws: list[float] = []
        targets: list[float] = []

        for obs in recent_observations:
            if isinstance(obs.raw_value, str):
                continue
            raw_val = float(obs.raw_value)
            target_val = self._expected_target(obs, baseline)
            if target_val is not None:
                raws.append(raw_val)
                targets.append(target_val)

        if not raws:
            return "x"

        raw_arr = np.asarray(raws, dtype=float)
        tgt_arr = np.asarray(targets, dtype=float)

        # Compare additive fit (x + delta) vs multiplicative fit (x * scale)
        delta = float(np.median(tgt_arr - raw_arr))
        add_err = float(np.mean(np.abs((raw_arr + delta) - tgt_arr)))

        valid_nonzero = np.abs(raw_arr) > 1e-6
        if np.any(valid_nonzero):
            scale = float(np.median(tgt_arr[valid_nonzero] / raw_arr[valid_nonzero]))
            mul_err = float(np.mean(np.abs((raw_arr * scale) - tgt_arr)))
        else:
            scale = 1.0
            mul_err = float("inf")

        if mul_err < add_err - 1e-6 or (prefer_multiplicative and abs(mul_err - add_err) <= 1e-6 and mul_err < float("inf")):
            return f"x * {scale:.6f}"
        if delta >= 0:
            return f"x + {delta:.6f}"
        return f"x - {abs(delta):.6f}"

    @staticmethod
    def _expected_target(
        obs: SignalObservation,
        baseline: BaselineSnapshot | None,
    ) -> float | None:
        if baseline is None:
            return None
        estimates: list[float] = []
        for ref_name, ref_val in obs.reference_signals.items():
            if ref_name in baseline.ref_ratios and abs(ref_val) >= 1e-6:
                estimates.append(baseline.ref_ratios[ref_name] * ref_val)
        if estimates:
            return float(np.median(np.asarray(estimates, dtype=float)))
        return baseline.mapped_median
