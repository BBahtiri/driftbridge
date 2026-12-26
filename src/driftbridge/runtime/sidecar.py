"""Unified DriftBridgeSidecar orchestrating R1-R5 end-to-end."""

from __future__ import annotations

import time
from collections import deque
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from driftbridge.adapters.rl_protection import MappingHealthChannel
from driftbridge.core.models import (
    DriftClassification,
    EcosystemEnvelope,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.core.provenance import ProvenanceRecord
from driftbridge.core.sentinel import UnknownSemanticValue
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError
from driftbridge.detection.discriminator import CrossSignalDriftDetector, DetectionResult
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.privacy_budget import (
    PrivacyBudgetExceededError,
    PrivacyBudgetTracker,
    ScopeViolationError,
)
from driftbridge.registry.oxigraph_store import OxigraphMappingRegistry
from driftbridge.repair.acceptance_gate import AcceptanceGate, GateVerdict, RepairDecision
from driftbridge.repair.proposer import NeuroSymbolicRepairProposer, RepairProposer
from driftbridge.runtime.state_store import SidecarStateStore
from driftbridge.runtime.telemetry import SidecarMetrics


class TranslationResponse(BaseModel):
    """Full auditable sidecar response for a translated or quarantined (⊥) signal."""

    mapping_id: str
    mapping_version: int
    status: MappingStatus
    value: float | str | None = None
    quarantined: bool
    sentinel_json_ld: dict[str, Any] | None = None
    detection: DetectionResult
    repair_decision: RepairDecision | None = None
    disclosure_units_used: int = 0
    provenance_envelope: EcosystemEnvelope


class DriftBridgeSidecar:
    """LCIM Level 5 runtime orchestrating Registry (R1), ⊥ Sentinel (R2), Detection (R3), Repair (R4), and RL Health (R5)."""

    def __init__(
        self,
        *,
        registry: OxigraphMappingRegistry | None = None,
        detector: CrossSignalDriftDetector | None = None,
        negotiator: A2ASemanticNegotiator | None = None,
        proposer: RepairProposer | None = None,
        acceptance_gate: AcceptanceGate | None = None,
        health_channel: MappingHealthChannel | None = None,
        partner_secret: str = "driftbridge-shared-secret",
        max_privacy_budget: int = 6,
        data_dir: Path | str | None = None,
        state_store: SidecarStateStore | None = None,
        metrics: SidecarMetrics | None = None,
    ) -> None:
        self._data_dir = Path(data_dir) if data_dir is not None else None
        if self._data_dir is not None:
            self._data_dir.mkdir(parents=True, exist_ok=True)
        self._owns_registry = registry is None and self._data_dir is not None
        if registry is not None:
            self.registry = registry
        elif self._data_dir is not None:
            self.registry = OxigraphMappingRegistry(store_path=str(self._data_dir / "oxigraph"))
        else:
            self.registry = OxigraphMappingRegistry()

        self._owns_state_store = state_store is None and self._data_dir is not None
        self._state_store: SidecarStateStore | None = (
            state_store
            if state_store is not None
            else (SidecarStateStore(self._data_dir / "state.db") if self._data_dir is not None else None)
        )

        self.detector = detector or CrossSignalDriftDetector()
        self.negotiator = negotiator
        self.proposer = proposer or NeuroSymbolicRepairProposer()
        self.acceptance_gate = acceptance_gate or AcceptanceGate()
        self.health_channel = health_channel or MappingHealthChannel(recovery_cooldown_steps=0)
        self.metrics = metrics or SidecarMetrics()
        self._partner_secret = partner_secret
        self._max_privacy_budget = max_privacy_budget
        self._evaluator = SafeTransformEvaluator()

        self._recent_post_drift: dict[str, deque[SignalObservation]] = {}
        self._pending_decisions: dict[str, RepairDecision] = {}
        self._last_recommended_scopes: dict[str, list[str]] = {}

        self._hydrate_persistent_state()

    def _hydrate_persistent_state(self) -> None:
        """Restore persisted provenance, pending repairs, baselines, and health status on startup."""
        for rec in self.registry.list_mappings():
            self.health_channel.update_status(rec.mapping_id, rec.status)

        if self._state_store is None:
            return

        self.registry.provenance.hydrate(self._state_store.load_provenance())
        self.registry.provenance.set_on_event(self._state_store.append_provenance)

        self._pending_decisions.update(self._state_store.load_pending_decisions())
        for mid, obs_list in self._state_store.load_recent_observations().items():
            self._recent_post_drift[mid] = deque(obs_list[-15:], maxlen=15)

        for mid, snap in self._state_store.load_detector_baselines().items():
            latest = self.registry.get_latest(mid)
            is_non_active = latest is not None and latest.status != MappingStatus.ACTIVE
            self.detector.restore_baseline_snapshot(snap, freeze=is_non_active)

    def _persist_baseline(self, mapping_id: str) -> None:
        if self._state_store is None:
            return
        snap = self.detector.get_baseline_snapshot(mapping_id)
        if snap is not None:
            self._state_store.save_detector_baseline(snap)

    def _persist_recent_obs(self, mapping_id: str) -> None:
        if self._state_store is None:
            return
        buf = self._recent_post_drift.get(mapping_id)
        if buf is not None:
            self._state_store.save_recent_observations(mapping_id, list(buf))

    def close(self) -> None:
        """Release SQLite and Oxigraph persistence resources cleanly."""
        if self._state_store is not None and self._owns_state_store:
            self._state_store.close()
        if self._owns_registry:
            self.registry.close()

    def register_mapping(self, record: MappingRecord, actor: str = "system") -> MappingRecord:
        stored = self.registry.register(record, actor=actor)
        self.health_channel.update_status(stored.mapping_id, stored.status)
        return stored

    def get_mapping_status(self, mapping_id: str) -> MappingRecord | None:
        return self.registry.get_latest(mapping_id)

    def list_mappings(self, status: MappingStatus | None = None) -> list[MappingRecord]:
        return self.registry.list_mappings(status=status)

    def list_quarantined_mappings(self) -> list[MappingRecord]:
        return [
            m
            for m in self.registry.list_mappings()
            if m.status
            in (MappingStatus.QUARANTINED, MappingStatus.PENDING_APPROVAL, MappingStatus.SUSPECT)
        ]

    def list_pending_repairs(self) -> dict[str, RepairDecision]:
        """Return a snapshot of all repair candidates currently awaiting human steward approval."""
        return dict(self._pending_decisions)

    def inspect_provenance(self, mapping_id: str) -> list[ProvenanceRecord]:
        return self.registry.provenance.list_events(entity_prefix=mapping_id)

    def get_health_channel(self) -> MappingHealthChannel:
        return self.health_channel

    def render_prometheus_metrics(self) -> str:
        """Render current Prometheus metrics including live mapping status gauges."""
        counts: dict[str, int] = {}
        for rec in self.registry.list_mappings():
            key = rec.status.value
            counts[key] = counts.get(key, 0) + 1
        return self.metrics.render_prometheus(
            status_counts=counts,
            pending_approvals=len(self._pending_decisions),
        )

    def process_observation(
        self,
        obs: SignalObservation,
        auto_repair: bool = True,
        budget: PrivacyBudgetTracker | None = None,
        *,
        traceparent: str | None = None,
    ) -> TranslationResponse:
        t0 = time.perf_counter()
        latest = self.registry.get_latest(obs.mapping_id)
        if latest is None:
            raise KeyError(f"Mapping {obs.mapping_id!r} is not registered.")

        # Already quarantined / pending approval -> emit ⊥ without leaking values
        if latest.status != MappingStatus.ACTIVE:
            buf = self._recent_post_drift.setdefault(obs.mapping_id, deque(maxlen=15))
            buf.append(obs)
            self._persist_recent_obs(obs.mapping_id)
            self.health_channel.update_status(obs.mapping_id, latest.status)
            reason = f"Mapping is currently {latest.status.value}; failing closed with ⊥."
            sentinel = UnknownSemanticValue(
                mapping_id=obs.mapping_id,
                status=latest.status,
                reason=reason,
            )
            prov = self.registry.provenance.record_event(
                entity_iri=latest.resource_iri,
                agent_iri="driftbridge-sidecar",
                action="EMIT_QUARANTINE_SENTINEL",
                details={"mapping_id": obs.mapping_id, "status": latest.status.value},
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.metrics.record_observation(DriftClassification.DRIFT_CONFIRMED.value, elapsed_ms)
            self.metrics.record_quarantine(obs.mapping_id)
            return TranslationResponse(
                mapping_id=obs.mapping_id,
                mapping_version=latest.version,
                status=latest.status,
                value=None,
                quarantined=True,
                sentinel_json_ld=sentinel.to_json_ld(),
                detection=DetectionResult(
                    classification=DriftClassification.DRIFT_CONFIRMED,
                    mapping_id=obs.mapping_id,
                    reasons=[reason],
                ),
                repair_decision=self._pending_decisions.get(obs.mapping_id),
                disclosure_units_used=0,
                provenance_envelope=self.registry.provenance.to_envelope(
                    prov, traceparent=traceparent
                ),
            )

        detection = self.detector.observe(latest, obs)

        # Healthy or Genuine Physical Disruption -> translate normally, keep ACTIVE & RL HEALTHY
        if detection.classification in (
            DriftClassification.HEALTHY,
            DriftClassification.PHYSICAL_DISRUPTION,
        ):
            try:
                translated = self._evaluator.evaluate(
                    latest.transform_expr,
                    obs.raw_value,
                    value_type=latest.value_type,
                )
            except TransformEvaluationError as exc:
                # Fail closed to ⊥ even if transform execution fails unexpectedly (Critical #3)
                detection = DetectionResult(
                    classification=DriftClassification.DRIFT_CONFIRMED,
                    mapping_id=obs.mapping_id,
                    reasons=[f"Transform execution failed: {exc}"],
                    deterministic_trigger=True,
                    recommended_scopes=["unit", "model_version"],
                )
            else:
                self.health_channel.update_status(obs.mapping_id, MappingStatus.ACTIVE)
                self._persist_baseline(obs.mapping_id)
                action = (
                    "PHYSICAL_DISRUPTION_OBSERVED"
                    if detection.classification == DriftClassification.PHYSICAL_DISRUPTION
                    else "TRANSLATE_SIGNAL"
                )
                prov = self.registry.provenance.record_event(
                    entity_iri=latest.resource_iri,
                    agent_iri="driftbridge-sidecar",
                    action=action,
                    details={
                        "mapping_id": obs.mapping_id,
                        "version": latest.version,
                        "classification": detection.classification.value,
                    },
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.metrics.record_observation(detection.classification.value, elapsed_ms)
                return TranslationResponse(
                    mapping_id=obs.mapping_id,
                    mapping_version=latest.version,
                    status=MappingStatus.ACTIVE,
                    value=translated,
                    quarantined=False,
                    sentinel_json_ld=None,
                    detection=detection,
                    repair_decision=None,
                    disclosure_units_used=0,
                    provenance_envelope=self.registry.provenance.to_envelope(
                        prov, traceparent=traceparent
                    ),
                )

        # DRIFT_CONFIRMED or SUSPECT -> Quarantine immediately & emit ⊥ for this step!
        reason = "; ".join(detection.reasons) or "Semantic drift detected."
        quarantined_rec = self.registry.transition_status(
            obs.mapping_id,
            MappingStatus.QUARANTINED,
            reason=reason,
            actor="driftbridge-detector",
        )
        self.health_channel.update_status(obs.mapping_id, MappingStatus.QUARANTINED)

        post_buf = self._recent_post_drift.setdefault(obs.mapping_id, deque(maxlen=15))
        post_buf.clear()
        post_buf.append(obs)
        self._persist_recent_obs(obs.mapping_id)
        self._persist_baseline(obs.mapping_id)
        self._last_recommended_scopes[obs.mapping_id] = list(detection.recommended_scopes)

        sentinel = UnknownSemanticValue(
            mapping_id=obs.mapping_id,
            status=MappingStatus.QUARANTINED,
            reason=reason,
        )

        decision: RepairDecision | None = None
        disclosure_used = 0
        repair_error: str | None = None
        if auto_repair and self.negotiator is not None:
            tracker = budget or PrivacyBudgetTracker(max_budget=self._max_privacy_budget)
            spent_before = tracker.spent
            try:
                # Defer health_channel recovery until t_drift + 1 so RL sees QUARANTINED on t_drift (Important #6)
                decision = self.request_repair(
                    obs.mapping_id,
                    budget=tracker,
                    _defer_health_recovery=True,
                )
            except (
                KeyError,
                RuntimeError,
                ValueError,
                httpx.HTTPError,
                PrivacyBudgetExceededError,
                ScopeViolationError,
            ) as exc:
                # Fail closed to ⊥ on partner/network/budget failures (Critical #4)
                repair_error = str(exc)
                self.metrics.record_repair("ERROR", disclosure_units=tracker.spent - spent_before)
                self.registry.provenance.record_event(
                    entity_iri=quarantined_rec.resource_iri,
                    agent_iri="driftbridge-sidecar",
                    action="REPAIR_ATTEMPT_FAILED",
                    details={"mapping_id": obs.mapping_id, "error": repair_error},
                )
            disclosure_used = tracker.spent - spent_before

        prov = self.registry.provenance.record_event(
            entity_iri=quarantined_rec.resource_iri,
            agent_iri="driftbridge-sidecar",
            action="QUARANTINE_ON_DRIFT",
            details={
                "mapping_id": obs.mapping_id,
                "version": quarantined_rec.version,
                "classification": detection.classification.value,
                "disclosure_units_used": disclosure_used,
                "repair_verdict": decision.verdict.value if decision else None,
                "repair_error": repair_error,
            },
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.metrics.record_observation(detection.classification.value, elapsed_ms)
        self.metrics.record_quarantine(obs.mapping_id)
        # Always fail-closed (⊥) on the drift-detection step itself; promoted v2 serves t+1!
        return TranslationResponse(
            mapping_id=obs.mapping_id,
            mapping_version=quarantined_rec.version,
            status=MappingStatus.QUARANTINED,
            value=None,
            quarantined=True,
            sentinel_json_ld=sentinel.to_json_ld(),
            detection=detection,
            repair_decision=decision,
            disclosure_units_used=disclosure_used,
            provenance_envelope=self.registry.provenance.to_envelope(
                prov, traceparent=traceparent
            ),
        )

    def request_repair(
        self,
        mapping_id: str,
        budget: PrivacyBudgetTracker | None = None,
        *,
        _defer_health_recovery: bool = False,
    ) -> RepairDecision:
        if self.negotiator is None:
            raise RuntimeError("No A2ASemanticNegotiator configured on DriftBridgeSidecar.")
        latest = self.registry.get_latest(mapping_id)
        if latest is None:
            raise KeyError(f"Unknown mapping_id: {mapping_id!r}")

        tracker = budget or PrivacyBudgetTracker(max_budget=self._max_privacy_budget)
        spent_before = tracker.spent
        raw_scopes = list(self._last_recommended_scopes.get(mapping_id) or ["unit", "time_base"])
        # Minimal-disclosure optimization: avoid spending time_base on non-rate dimensionless/scalar units
        if (
            raw_scopes == ["unit", "time_base"]
            and "/" not in latest.source_unit
            and latest.source_unit not in ("s", "min", "h", "d")
            and latest.value_type == ValueType.NUMERIC
        ):
            raw_scopes = ["unit"]

        attestation = self.negotiator.negotiate_staged(
            latest,
            initial_scopes=raw_scopes,
            budget=tracker,
            session_id=tracker.session_id,
        )
        recent_obs = list(self._recent_post_drift.get(mapping_id, ()))
        baseline = self.detector.get_baseline_snapshot(mapping_id)

        candidate = self.proposer.propose(latest, attestation, recent_obs, baseline=baseline)
        decision = self.acceptance_gate.evaluate(
            candidate,
            recent_obs,
            partner_secret=self._partner_secret,
            baseline=baseline,
            current=latest,
        )

        if decision.verdict == GateVerdict.PROMOTE and decision.prospective_record is not None:
            promoted = self.registry.promote_new_version(
                mapping_id,
                decision.prospective_record,
                actor="driftbridge-acceptance-gate",
                reason="; ".join(decision.reasons),
            )
            self.detector.rebaseline(mapping_id, preserve_mapped_baseline=True)
            self._persist_baseline(mapping_id)
            if not _defer_health_recovery:
                self.health_channel.update_status(mapping_id, promoted.status)
            self._pending_decisions.pop(mapping_id, None)
            if self._state_store is not None:
                self._state_store.delete_pending_decision(mapping_id)
        elif decision.verdict == GateVerdict.ESCALATE_HUMAN and decision.prospective_record is not None:
            self.registry.transition_status(
                mapping_id,
                MappingStatus.PENDING_APPROVAL,
                reason="; ".join(decision.reasons),
                actor="driftbridge-acceptance-gate",
            )
            self.health_channel.update_status(mapping_id, MappingStatus.PENDING_APPROVAL)
            self._pending_decisions[mapping_id] = decision
            if self._state_store is not None:
                self._state_store.save_pending_decision(mapping_id, decision)
        else:
            self.registry.transition_status(
                mapping_id,
                MappingStatus.QUARANTINED,
                reason=f"Repair rejected: {'; '.join(decision.reasons)}",
                actor="driftbridge-acceptance-gate",
            )
            self.health_channel.update_status(mapping_id, MappingStatus.QUARANTINED)
            self._pending_decisions.pop(mapping_id, None)
            if self._state_store is not None:
                self._state_store.delete_pending_decision(mapping_id)

        self.metrics.record_repair(
            decision.verdict.value,
            disclosure_units=tracker.spent - spent_before,
        )
        return decision

    def approve_repair(self, mapping_id: str, steward: str) -> MappingRecord:
        from driftbridge.runtime.auth import sign_steward_receipt

        decision = self._pending_decisions.get(mapping_id)
        if decision is None or decision.prospective_record is None:
            raise ValueError(f"No pending repair candidate awaiting approval for {mapping_id!r}.")
        promoted = self.registry.promote_new_version(
            mapping_id,
            decision.prospective_record,
            actor=steward,
            reason=f"Approved by steward {steward!r}",
        )
        receipt = sign_steward_receipt(
            mapping_id=mapping_id,
            version=promoted.version,
            action="APPROVE",
            steward=steward,
            signing_secret=self._partner_secret,
        )
        self.registry.provenance.record_event(
            entity_iri=promoted.resource_iri,
            agent_iri=steward,
            action="STEWARD_APPROVE_REPAIR",
            details={
                "mapping_id": mapping_id,
                "version": promoted.version,
                "steward": steward,
                "approval_receipt": receipt,
                "transform_expr": promoted.transform_expr,
            },
        )
        self.detector.rebaseline(mapping_id, preserve_mapped_baseline=True)
        self._persist_baseline(mapping_id)
        self.health_channel.update_status(mapping_id, promoted.status)
        self._pending_decisions.pop(mapping_id, None)
        if self._state_store is not None:
            self._state_store.delete_pending_decision(mapping_id)
        self.metrics.record_steward_action("approve")
        return promoted

    def reject_repair(self, mapping_id: str, steward: str, reason: str) -> MappingRecord:
        from driftbridge.runtime.auth import sign_steward_receipt

        rec = self.registry.transition_status(
            mapping_id,
            MappingStatus.QUARANTINED,
            reason=f"Rejected by steward {steward!r}: {reason}",
            actor=steward,
        )
        self._pending_decisions.pop(mapping_id, None)
        if self._state_store is not None:
            self._state_store.delete_pending_decision(mapping_id)
        receipt = sign_steward_receipt(
            mapping_id=mapping_id,
            version=rec.version,
            action="REJECT",
            steward=steward,
            signing_secret=self._partner_secret,
        )
        self.registry.provenance.record_event(
            entity_iri=rec.resource_iri,
            agent_iri=steward,
            action="STEWARD_REJECT_REPAIR",
            details={
                "mapping_id": mapping_id,
                "version": rec.version,
                "steward": steward,
                "reason": reason,
                "approval_receipt": receipt,
            },
        )
        self.health_channel.update_status(mapping_id, MappingStatus.QUARANTINED)
        self.metrics.record_steward_action("reject")
        return rec
