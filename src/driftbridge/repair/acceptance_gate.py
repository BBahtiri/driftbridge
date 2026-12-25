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
)
from driftbridge.negotiation.a2a_protocol import verify_attestation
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
    ) -> RepairDecision:
        reasons: list[str] = []

        # 1. Cryptographic partner attestation check
        att = candidate.attestation
        if att is None:
            attestation_valid = False
            attestation_id: str | None = None
            reasons.append("Missing partner semantic attestation.")
        else:
            attestation_valid = verify_attestation(att, partner_secret)
            attestation_id = att.attestation_id if attestation_valid else None
            if not attestation_valid:
                reasons.append("Cryptographic partner attestation signature verification failed.")

        s_attest = 1.0 if attestation_valid else 0.0

        # 2. UCUM dimensional + probe check (using candidate.validation_mode)
        proposed = candidate.proposed_record
        ucum_res = self._ucum.validate_mapping_transform(
            source_unit=proposed.source_unit,
            target_unit=proposed.target_unit,
            transform_expr=proposed.transform_expr,
            mode=candidate.validation_mode,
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
                and candidate.validation_mode != UcumValidationMode.DIMENSIONALITY_ONLY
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
