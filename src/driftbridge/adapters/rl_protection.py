"""R5: Adaptive learner protection channel (MappingHealth) and RL PolicyUpdateGate."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Any

import numpy as np

from driftbridge.core.models import MappingStatus
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown


class MappingHealthState(StrEnum):
    """Per-mapping semantic health state exposed to RL / adaptive learners."""

    HEALTHY = "HEALTHY"
    SUSPECT = "SUSPECT"
    QUARANTINED = "QUARANTINED"
    RECOVERING = "RECOVERING"


class MappingHealthChannel:
    """Tracks live semantic mapping health and generates feature masks for RL credit assignment."""

    def __init__(self, recovery_cooldown_steps: int = 0) -> None:
        if recovery_cooldown_steps < 0:
            raise ValueError("recovery_cooldown_steps must be >= 0.")
        self._recovery_cooldown_steps = recovery_cooldown_steps
        self._states: dict[str, MappingHealthState] = {}
        self._cooldown_remaining: dict[str, int] = {}

    def update_status(self, mapping_id: str, status: MappingStatus) -> None:
        prev = self._states.get(mapping_id, MappingHealthState.HEALTHY)
        if status == MappingStatus.ACTIVE:
            if prev in (MappingHealthState.QUARANTINED, MappingHealthState.SUSPECT):
                if self._recovery_cooldown_steps > 0:
                    self._states[mapping_id] = MappingHealthState.RECOVERING
                    self._cooldown_remaining[mapping_id] = self._recovery_cooldown_steps
                else:
                    self._states[mapping_id] = MappingHealthState.HEALTHY
                    self._cooldown_remaining[mapping_id] = 0
            elif prev == MappingHealthState.RECOVERING:
                rem = self._cooldown_remaining.get(mapping_id, 0) - 1
                if rem <= 0:
                    self._states[mapping_id] = MappingHealthState.HEALTHY
                    self._cooldown_remaining[mapping_id] = 0
                else:
                    self._cooldown_remaining[mapping_id] = rem
            else:
                self._states[mapping_id] = MappingHealthState.HEALTHY
        elif status == MappingStatus.SUSPECT:
            self._states[mapping_id] = MappingHealthState.SUSPECT
            self._cooldown_remaining[mapping_id] = 0
        else:
            # QUARANTINED, REPAIR_CANDIDATE, PENDING_APPROVAL, DEPRECATED -> block updates
            self._states[mapping_id] = MappingHealthState.QUARANTINED
            self._cooldown_remaining[mapping_id] = 0

    def get_health(self, mapping_id: str) -> MappingHealthState:
        return self._states.get(mapping_id, MappingHealthState.HEALTHY)

    def snapshot(self, mapping_ids: Sequence[str] | None = None) -> dict[str, MappingHealthState]:
        if mapping_ids is None:
            return dict(self._states)
        return {mid: self.get_health(mid) for mid in mapping_ids}

    def is_update_allowed(self, mapping_ids: Sequence[str]) -> bool:
        return all(self.get_health(mid) == MappingHealthState.HEALTHY for mid in mapping_ids)

    def feature_mask(self, mapping_ids: Sequence[str]) -> np.ndarray:
        return np.asarray(
            [1.0 if self.get_health(mid) == MappingHealthState.HEALTHY else 0.0 for mid in mapping_ids],
            dtype=float,
        )

    def quarantined_features(self, mapping_ids: Sequence[str]) -> list[str]:
        return [mid for mid in mapping_ids if self.get_health(mid) != MappingHealthState.HEALTHY]


class PolicyUpdateGate:
    """Separates semantic translation errors from RL policy/gradient credit assignment."""

    def __init__(self) -> None:
        self.blocked_updates: int = 0
        self.allowed_updates: int = 0

    def should_update(
        self,
        health_channel: MappingHealthChannel,
        mapping_ids: Sequence[str],
        observation_values: Sequence[float | str | UnknownSemanticValue],
    ) -> bool:
        has_unknown = any(is_unknown(v) for v in observation_values)
        channel_ok = health_channel.is_update_allowed(mapping_ids)
        if has_unknown or not channel_ok:
            self.blocked_updates += 1
            return False
        self.allowed_updates += 1
        return True


class DriftProtectedEnvWrapper:
    """Gymnasium-compatible wrapper masking ⊥ features and exposing MappingHealth & update gates."""

    def __init__(
        self,
        *,
        env: Any,
        health_channel: MappingHealthChannel,
        mapping_ids: Sequence[str],
        policy_gate: PolicyUpdateGate | None = None,
    ) -> None:
        self._env = env
        self.health_channel = health_channel
        self.mapping_ids = list(mapping_ids)
        self.policy_gate = policy_gate or PolicyUpdateGate()

    def reset(self, *args: Any, **kwargs: Any) -> tuple[np.ndarray, dict[str, Any]]:
        raw_obs, info = self._env.reset(*args, **kwargs)
        obs_seq = list(raw_obs) if isinstance(raw_obs, (list, tuple, np.ndarray)) else [raw_obs]
        masked_obs = self._mask_observation(obs_seq)
        enriched = dict(info)
        enriched["mapping_health"] = self.health_channel.snapshot(self.mapping_ids)
        enriched["feature_mask"] = self.health_channel.feature_mask(self.mapping_ids)
        enriched["quarantined_features"] = self.health_channel.quarantined_features(self.mapping_ids)
        enriched["update_allowed"] = self.health_channel.is_update_allowed(self.mapping_ids) and not any(
            is_unknown(v) for v in obs_seq
        )
        return masked_obs, enriched

    def step(
        self,
        action: Any,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        raw_obs, reward, terminated, truncated, info = self._env.step(action, *args, **kwargs)
        obs_seq = list(raw_obs) if isinstance(raw_obs, (list, tuple, np.ndarray)) else [raw_obs]

        update_allowed = self.policy_gate.should_update(
            self.health_channel,
            self.mapping_ids,
            obs_seq,
        )
        masked_obs = self._mask_observation(obs_seq)

        enriched = dict(info)
        enriched["mapping_health"] = self.health_channel.snapshot(self.mapping_ids)
        enriched["feature_mask"] = self.health_channel.feature_mask(self.mapping_ids)
        enriched["quarantined_features"] = self.health_channel.quarantined_features(self.mapping_ids)
        enriched["update_allowed"] = update_allowed
        return masked_obs, float(reward), bool(terminated), bool(truncated), enriched

    def _mask_observation(self, obs_seq: Sequence[Any]) -> np.ndarray:
        mask = self.health_channel.feature_mask(self.mapping_ids)
        out: list[float] = []
        for idx, val in enumerate(obs_seq):
            m = float(mask[idx]) if idx < len(mask) else 1.0
            if is_unknown(val) or m == 0.0:
                out.append(0.0)
            else:
                out.append(float(val))
        return np.asarray(out, dtype=float)
