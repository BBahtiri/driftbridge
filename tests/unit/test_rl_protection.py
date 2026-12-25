"""Unit tests for R5 MappingHealth channel and RL PolicyUpdateGate protection wrapper (Task 8)."""

from __future__ import annotations

import numpy as np

from driftbridge.adapters.rl_protection import (
    DriftProtectedEnvWrapper,
    MappingHealthChannel,
    MappingHealthState,
    PolicyUpdateGate,
)
from driftbridge.core.models import MappingStatus
from driftbridge.core.sentinel import UnknownSemanticValue


class _SupplyChainSimEnv:
    """Minimal Gymnasium-like environment where optimal order = 0.8 * true_hourly_capacity."""

    def __init__(self) -> None:
        self.t = 0
        self.true_capacity = 100.0
        self.current_obs: list[float | UnknownSemanticValue] = [100.0]

    def reset(self) -> tuple[list[float | UnknownSemanticValue], dict[str, object]]:
        self.t = 0
        self.current_obs = [100.0]
        return self.current_obs, {}

    def step(
        self,
        action: float,
        *,
        observed_capacity: float | UnknownSemanticValue,
    ) -> tuple[list[float | UnknownSemanticValue], float, bool, bool, dict[str, object]]:
        self.t += 1
        target_order = 0.8 * self.true_capacity
        reward = -abs(action - target_order)
        self.current_obs = [observed_capacity]
        return self.current_obs, reward, self.t >= 60, False, {}


def test_rl_wrapper_freezes_updates_during_quarantine() -> None:
    mapping_ids = ["supplier:capacity"]
    channel = MappingHealthChannel(recovery_cooldown_steps=0)
    channel.update_status("supplier:capacity", MappingStatus.ACTIVE)
    gate = PolicyUpdateGate()

    env_protected = _SupplyChainSimEnv()
    wrapper = DriftProtectedEnvWrapper(
        env=env_protected,
        health_channel=channel,
        mapping_ids=mapping_ids,
        policy_gate=gate,
    )

    # Linear policy: action = theta * obs_capacity; oracle theta* = 0.80
    theta_protected = 0.78
    theta_unprotected = 0.78
    lr = 0.0005

    wrapper.reset()
    weights_during_quarantine: list[float] = []

    for step in range(60):
        in_drift_window = 20 <= step <= 30  # 11 steps inclusive
        if in_drift_window:
            channel.update_status("supplier:capacity", MappingStatus.QUARANTINED)
            obs_prot: float | UnknownSemanticValue = UnknownSemanticValue(
                mapping_id="supplier:capacity",
                status=MappingStatus.QUARANTINED,
                reason="Unit drift quarantined",
            )
            obs_corrupted = 12.5  # Corrupted 8x drop without DriftBridge
        else:
            channel.update_status("supplier:capacity", MappingStatus.ACTIVE)
            obs_prot = 100.0
            obs_corrupted = 100.0

        # Protected learner step
        safe_obs_val = 100.0 if in_drift_window else float(obs_prot)  # fallback hold value
        action_prot = theta_protected * safe_obs_val
        masked_obs, _reward, _term, _trunc, info = wrapper.step(
            action_prot,
            observed_capacity=obs_prot,
        )
        assert "mapping_health" in info
        assert "update_allowed" in info
        assert "feature_mask" in info
        assert "quarantined_features" in info

        if in_drift_window:
            assert info["update_allowed"] is False
            assert info["mapping_health"]["supplier:capacity"] == MappingHealthState.QUARANTINED
            assert info["quarantined_features"] == ["supplier:capacity"]
            assert np.allclose(info["feature_mask"], np.array([0.0]))
            assert np.allclose(masked_obs, np.array([0.0]))
        else:
            assert info["update_allowed"] is True
            assert info["quarantined_features"] == []
            assert np.allclose(info["feature_mask"], np.array([1.0]))
            # Gradient update only when gate permits
            pred = theta_protected * float(masked_obs[0])
            err = 80.0 - pred
            theta_protected += lr * err * (float(masked_obs[0]) / 100.0)

        if in_drift_window:
            weights_during_quarantine.append(theta_protected)

        # Unprotected learner updates blindly on corrupted 12.5 capacity -> distorts theta!
        pred_unp = theta_unprotected * obs_corrupted
        err_unp = 80.0 - pred_unp
        theta_unprotected += lr * err_unp * (obs_corrupted / 100.0)

    # Exactly 11 steps blocked (steps 20..30 inclusive)
    assert gate.blocked_updates == 11
    assert gate.allowed_updates == 49
    # Weights remained bitwise identical throughout the entire quarantine window
    assert len(set(weights_during_quarantine)) == 1
    # Protected learner stays much closer to oracle theta* = 0.80 than unprotected learner
    assert abs(theta_protected - 0.80) < abs(theta_unprotected - 0.80)
