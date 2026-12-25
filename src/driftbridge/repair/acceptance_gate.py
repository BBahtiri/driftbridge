"""R4: Conjunctive neuro-symbolic AcceptanceGate (Valid_sem ∧ Safe_op ∧ Evidence ≥ η)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from driftbridge.core.models import (
    BaselineSnapshot,
    EvidenceBundle,
    ImpactLevel,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.negotiation.a2a_protocol import SignedSemanticAttestation, verify_attestation
from driftbridge.repair.proposer import RepairCandidate
from driftbridge.repair.shadow_replay import ShadowReplayResult, ShadowReplayVerifier
from driftbridge.validation.shacl_gate import ShaclValidationResult, ShaclValidator
from driftbridge.validation.ucum import (
    UcumValidationMode,
    UcumValidationResult,
    UcumValidator,
)


class GateVerdict(StrEnum):
    """Deterministic governance verdict emitted by AcceptanceGate."""

    PROMOTE = "PROMOTE"
    ESCALATE_HUMAN = "ESCALATE_HUMAN"
    REJECT = "REJECT"


class RepairDecision(BaseModel):
    """Full auditable decision record produced by AcceptanceGate.evaluate()."""

    verdict: GateVerdict
    valid_sem: bool
    safe_op: bool
    evidence: EvidenceBundle
    threshold_auto: float
    threshold_min: float
    shacl_result: ShaclValidationResult
    ucum_result: UcumValidationResult
    shadow_result: ShadowReplayResult
    prospective_record: MappingRecord | None = None
    reasons: list[str] = Field(default_factory=list)


class AcceptanceGate:
    """Enforces Accept(φ̂) ⇔ Valid_sem ∧ Safe_op ∧ Evidence(φ̂) ≥ η with human escalation."""

    def __init__(
        self,
        *,
        ucum_validator: UcumValidator | None = None,
        shacl_validator: ShaclValidator | None = None,
        shadow_verifier: ShadowReplayVerifier | None = None,
        threshold_min: float = 0.65,
        threshold_auto: float = 0.85,
    ) -> None:
        self._ucum = ucum_validator or UcumValidator()
        self._shacl = shacl_validator or ShaclValidator()
        self._shadow = shadow_verifier or ShadowReplayVerifier()
        self.threshold_min = threshold_min
        self.threshold_auto = threshold_auto

    def evaluate(
        self,
        candidate: RepairCandidate,
        recent_observations: list[SignalObservation],
        *,
        partner_secret: str,
        baseline: BaselineSnapshot | None = None,
        current: MappingRecord | None = None,
    ) -> RepairDecision:
        reasons: list[str] = []
        proposed = candidate.proposed_record

        # 1. Cryptographic partner attestation + IRI/field binding check (Critical #1)
        att = candidate.attestation
        if att is None:
            attestation_valid = False
            attestation_id: str | None = None
            reasons.append("Missing partner semantic attestation.")
        else:
            sig_ok = verify_attestation(att, partner_secret)
            if not sig_ok:
                attestation_valid = False
                attestation_id = None
                reasons.append("Cryptographic partner attestation signature verification failed.")
            else:
                binding_errors = self._verify_attestation_binding(att, proposed, current)
                if binding_errors:
                    attestation_valid = False
                    attestation_id = None
                    reasons.extend(binding_errors)
                else:
                    attestation_valid = True
                    attestation_id = att.attestation_id

        s_attest = 1.0 if attestation_valid else 0.0

        # 2. Derive validation mode deterministically from attested facts (never blindly trust proposer!)
        effective_mode = self._derive_validation_mode(att, proposed, current, candidate.validation_mode)

        ucum_res = self._ucum.validate_mapping_transform(
            source_unit=proposed.source_unit,
            target_unit=proposed.target_unit,
            transform_expr=proposed.transform_expr,
            mode=effective_mode,
        )
        if not ucum_res.valid:
            reasons.append(f"UCUM validation failed: {ucum_res.message}")

        # 3. Safe_op shadow replay
        shadow_res = self._shadow.verify(proposed, recent_observations, baseline=baseline)
        if not shadow_res.safe:
            reasons.append(f"Shadow replay failed: {shadow_res.details}")

        # 4. Composite Evidence Score E = 0.45*s_attest + 0.35*s_residual + 0.20*s_unit_exact
        s_residual = max(0.0, min(1.0, 1.0 - shadow_res.nrmse))
        s_unit_exact = (
            1.0
            if (
                ucum_res.valid
                and ucum_res.numerical_match
                and effective_mode != UcumValidationMode.DIMENSIONALITY_ONLY
            )
            else 0.0
        )
        composite = round(0.45 * s_attest + 0.35 * s_residual + 0.20 * s_unit_exact, 6)
        evidence = EvidenceBundle(
            attestation_valid=attestation_valid,
            attestation_id=attestation_id,
            residual_score=round(s_residual, 6),
            unit_exact_score=s_unit_exact,
            composite_score=composite,
        )

        # 5. Build prospective ACTIVE record populated with evidence & attestation for SHACL gate
        prospective_active = proposed.model_copy(
            update={
                "status": MappingStatus.ACTIVE,
                "evidence_score": composite,
                "attestation_id": attestation_id,
                "confidence": composite,
            }
        )
        shacl_res = self._shacl.validate_mapping(prospective_active)
        if not shacl_res.conforms:
            reasons.append(f"SHACL validation failed: {'; '.join(shacl_res.violations)}")

        valid_sem = bool(ucum_res.valid and shacl_res.conforms)
        safe_op = bool(shadow_res.safe)

        # 6. Conjunctive acceptance & governance policy
        if not attestation_valid or not valid_sem or not safe_op or composite < self.threshold_min:
            if composite < self.threshold_min:
                reasons.append(
                    f"Evidence score {composite:.3f} below minimum threshold η_min={self.threshold_min:.2f}."
                )
            return RepairDecision(
                verdict=GateVerdict.REJECT,
                valid_sem=valid_sem,
                safe_op=safe_op,
                evidence=evidence,
                threshold_auto=self.threshold_auto,
                threshold_min=self.threshold_min,
                shacl_result=shacl_res,
                ucum_result=ucum_res,
                shadow_result=shadow_res,
                prospective_record=None,
                reasons=reasons,
            )

        if proposed.impact_level == ImpactLevel.HIGH or composite < self.threshold_auto:
            if proposed.impact_level == ImpactLevel.HIGH:
                reasons.append("High-impact mapping requires human steward approval.")
            if composite < self.threshold_auto:
                reasons.append(
                    f"Evidence score {composite:.3f} in gray zone [{self.threshold_min:.2f}, "
                    f"{self.threshold_auto:.2f}); escalating to human steward."
                )
            return RepairDecision(
                verdict=GateVerdict.ESCALATE_HUMAN,
                valid_sem=True,
                safe_op=True,
                evidence=evidence,
                threshold_auto=self.threshold_auto,
                threshold_min=self.threshold_min,
                shacl_result=shacl_res,
                ucum_result=ucum_res,
                shadow_result=shadow_res,
                prospective_record=prospective_active,
                reasons=reasons,
            )

        reasons.append(
            f"All gates passed (Valid_sem=True, Safe_op=True, Evidence={composite:.3f} >= {self.threshold_auto:.2f})."
        )
        return RepairDecision(
            verdict=GateVerdict.PROMOTE,
            valid_sem=True,
            safe_op=True,
            evidence=evidence,
            threshold_auto=self.threshold_auto,
            threshold_min=self.threshold_min,
            shacl_result=shacl_res,
            ucum_result=ucum_res,
            shadow_result=shadow_res,
            prospective_record=prospective_active,
            reasons=reasons,
        )

    @staticmethod
    def _verify_attestation_binding(
        att: SignedSemanticAttestation,
        proposed: MappingRecord,
        current: MappingRecord | None,
    ) -> list[str]:
        """Verify that the partner attestation actually binds to this mapping IRI and fields."""
        errors: list[str] = []
        disclosed = att.disclosed_fields

        # Bind attestation IRI to current mapping (or proposed IRI / attested canonical IRI)
        if current is not None:
            if att.iri != current.source_iri:
                errors.append(
                    f"Attestation IRI {att.iri!r} does not match current mapping source_iri {current.source_iri!r}."
                )
        else:
            attested_canonical = disclosed.get("iri_canonical")
            if att.iri != proposed.source_iri and attested_canonical != proposed.source_iri:
                errors.append(
                    f"Attestation IRI {att.iri!r} does not match proposed source_iri {proposed.source_iri!r}."
                )

        # Bind every disclosed semantic field to proposed record fields
        if "unit" in disclosed and disclosed["unit"] != proposed.source_unit:
            errors.append(
                f"Proposed source_unit {proposed.source_unit!r} contradicts attested unit {disclosed['unit']!r}."
            )
        if "sign_convention" in disclosed and disclosed["sign_convention"] != proposed.sign_convention:
            errors.append(
                f"Proposed sign_convention {proposed.sign_convention!r} contradicts attested "
                f"{disclosed['sign_convention']!r}."
            )
        if (
            "boundary_definition" in disclosed
            and disclosed["boundary_definition"] != proposed.boundary_definition
        ):
            errors.append(
                f"Proposed boundary_definition {proposed.boundary_definition!r} contradicts attested "
                f"{disclosed['boundary_definition']!r}."
            )
        if (
            "aggregation_window" in disclosed
            and disclosed["aggregation_window"] != proposed.aggregation_window
        ):
            errors.append(
                f"Proposed aggregation_window {proposed.aggregation_window!r} contradicts attested "
                f"{disclosed['aggregation_window']!r}."
            )
        if "model_version" in disclosed and disclosed["model_version"] != proposed.source_model_version:
            errors.append(
                f"Proposed source_model_version {proposed.source_model_version!r} contradicts attested "
                f"{disclosed['model_version']!r}."
            )
        if (
            proposed.value_type == ValueType.CATEGORICAL
            and "iri_canonical" in disclosed
            and disclosed["iri_canonical"] != proposed.source_iri
        ):
            errors.append(
                f"Proposed categorical source_iri {proposed.source_iri!r} contradicts attested "
                f"iri_canonical {disclosed['iri_canonical']!r}."
            )

        return errors

    @staticmethod
    def _derive_validation_mode(
        att: SignedSemanticAttestation | None,
        proposed: MappingRecord,
        current: MappingRecord | None,
        hint_mode: UcumValidationMode,
    ) -> UcumValidationMode:
        """Deterministically derive UCUM validation mode from attested semantic diff."""
        if proposed.value_type == ValueType.CATEGORICAL:
            return UcumValidationMode.CATEGORICAL
        if att is None:
            return UcumValidationMode.EXACT

        disclosed = att.disclosed_fields
        if current is not None:
            if (
                "sign_convention" in disclosed
                and disclosed["sign_convention"] != current.sign_convention
            ):
                return UcumValidationMode.SIGN_FLIPPED
            if "unit" in disclosed and disclosed["unit"] != current.source_unit:
                return UcumValidationMode.EXACT
            if (
                "boundary_definition" in disclosed
                and disclosed["boundary_definition"] != current.boundary_definition
            ) or (
                "aggregation_window" in disclosed
                and disclosed["aggregation_window"] != current.aggregation_window
            ):
                return UcumValidationMode.DIMENSIONALITY_ONLY
            return UcumValidationMode.EXACT

        # Without `current`, only honor non-EXACT modes when backed by explicit attested scope fields
        if hint_mode == UcumValidationMode.SIGN_FLIPPED and "sign_convention" in disclosed:
            return UcumValidationMode.SIGN_FLIPPED
        if hint_mode == UcumValidationMode.DIMENSIONALITY_ONLY and (
            "boundary_definition" in disclosed or "aggregation_window" in disclosed
        ):
            return UcumValidationMode.DIMENSIONALITY_ONLY
        return UcumValidationMode.EXACT
