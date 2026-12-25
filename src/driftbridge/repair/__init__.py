"""R4: Neuro-symbolic repair proposer, Safe_op shadow replay, and deterministic acceptance gate."""

from driftbridge.repair.acceptance_gate import AcceptanceGate, GateVerdict, RepairDecision
from driftbridge.repair.llm_proposer import (
    AnthropicLLMRepairProposer,
    AnthropicMessagesClient,
    load_anthropic_api_key,
)
from driftbridge.repair.proposer import (
    NeuroSymbolicRepairProposer,
    RepairCandidate,
    RepairProposer,
)
from driftbridge.repair.shadow_replay import ShadowReplayResult, ShadowReplayVerifier

__all__ = [
    "AcceptanceGate",
    "AnthropicLLMRepairProposer",
    "AnthropicMessagesClient",
    "GateVerdict",
    "NeuroSymbolicRepairProposer",
    "RepairCandidate",
    "RepairDecision",
    "RepairProposer",
    "ShadowReplayResult",
    "ShadowReplayVerifier",
    "load_anthropic_api_key",
]
