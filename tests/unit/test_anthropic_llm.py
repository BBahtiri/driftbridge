"""Offline unit tests for AnthropicMessagesClient, AnthropicLLMRepairProposer, and LLM benchmark baselines."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from driftbridge.benchmark.llm_baselines import (
    run_anthropic_llm_unconstrained,
    run_anthropic_llm_with_driftbridge_gate,
)
from driftbridge.benchmark.scenarios import ALL_SCENARIOS
from driftbridge.core.models import (
    BaselineSnapshot,
    ImpactLevel,
    MappingRecord,
    SignalObservation,
)
from driftbridge.negotiation.a2a_protocol import sign_attestation
from driftbridge.repair.acceptance_gate import AcceptanceGate, GateVerdict
from driftbridge.repair.llm_proposer import (
    AnthropicLLMRepairProposer,
    AnthropicMessagesClient,
    load_anthropic_api_key,
)


def _make_mock_transport(responses: list[dict[str, object]]) -> httpx.MockTransport:
    call_idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/messages"
        assert request.headers.get("anthropic-version") == "2023-06-01"
        assert request.headers.get("x-api-key") == "test-key-redacted"
        req_body = json.loads(request.content.decode("utf-8"))
        assert "temperature" not in req_body
        assert req_body["max_tokens"] >= 2048
        idx = min(call_idx["n"], len(responses) - 1)
        call_idx["n"] += 1
        payload = responses[idx]
        body = {
            "id": f"msg_mock_{idx}",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "usage": {"input_tokens": 180, "output_tokens": 60},
        }
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


def test_load_anthropic_api_key_reads_env_and_file_without_exposing_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "anthropic.env"
    env_file.write_text("# comment\nANTHROPIC_API_KEY='sk-test-from-file'\n", encoding="utf-8")

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert load_anthropic_api_key(env_path=env_file) == "sk-test-from-file"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-from-env")
    assert load_anthropic_api_key(env_path=env_file) == "sk-test-from-env"

    client = AnthropicMessagesClient(api_key="sk-secret-do-not-print")
    assert "sk-secret-do-not-print" not in repr(client)
    client.close()


def test_anthropic_llm_proposer_generates_gate_accepted_repair_candidate() -> None:
    transport = _make_mock_transport(
        [
            {
                "transform_expr": "x",
                "source_unit": "{units}/h",
                "source_iri": "urn:supplier:capacity",
                "expected_context_iri": None,
                "sign_convention": "positive_outflow",
                "boundary_definition": "standard",
                "aggregation_window": "instantaneous",
                "source_model_version": "1.0.0",
                "rationale": "Supplier switched from 8-hour shift units to hourly units.",
            }
        ]
    )
    client = AnthropicMessagesClient(
        api_key="test-key-redacted",
        model="claude-haiku-5-5",
        transport=transport,
    )
    proposer = AnthropicLLMRepairProposer(client)

    current = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        impact_level=ImpactLevel.MEDIUM,
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h", "time_base": "1h"},
        disclosure_cost=1,
        nonce="nonce-1",
        signing_secret="secret-123",
    )
    obs = [
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            reference_signals={"delivered_units": 95.0},
        )
    ]
    baseline = BaselineSnapshot(
        mapping_id="supplier:capacity",
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        sample_count=20,
    )

    candidate = proposer.propose(current, att, obs, baseline=baseline)
    assert candidate.proposed_record.transform_expr == "x"
    assert candidate.proposed_record.source_unit == "{units}/h"
    assert proposer.total_calls == 1
    assert proposer.total_input_tokens == 180
    assert proposer.total_output_tokens == 60

    gate = AcceptanceGate()
    decision = gate.evaluate(
        candidate,
        obs,
        partner_secret="secret-123",
        baseline=baseline,
        current=current,
    )
    assert decision.verdict == GateVerdict.PROMOTE
    client.close()


def test_driftbridge_gate_rejects_hallucinated_llm_transform_proposal() -> None:
    """Even when Claude hallucinates a wrong transform, DriftBridge's deterministic gate REJECTs it."""
    transport = _make_mock_transport(
        [
            {
                "transform_expr": "x * 8.0",  # Hallucinated wrong factor!
                "source_unit": "{units}/h",
                "source_iri": "urn:supplier:capacity",
                "rationale": "Hallucinated factor.",
            }
        ]
    )
    client = AnthropicMessagesClient(
        api_key="test-key-redacted",
        model="claude-haiku-5-5",
        transport=transport,
    )
    proposer = AnthropicLLMRepairProposer(client)
    current = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h"},
        disclosure_cost=1,
        nonce="nonce-2",
        signing_secret="secret-123",
    )
    obs = [
        SignalObservation(
            mapping_id="supplier:capacity",
            timestamp=datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
            raw_value=100.0,
            source_iri="urn:supplier:capacity",
            reference_signals={"delivered_units": 95.0},
        )
    ]
    baseline = BaselineSnapshot(
        mapping_id="supplier:capacity",
        mapped_median=100.0,
        mapped_mad=1.0,
        mapped_min=95.0,
        mapped_max=105.0,
        ref_ratios={"delivered_units": 100.0 / 95.0},
        sample_count=20,
    )

    candidate = proposer.propose(current, att, obs, baseline=baseline)
    decision = AcceptanceGate().evaluate(
        candidate,
        obs,
        partner_secret="secret-123",
        baseline=baseline,
        current=current,
    )
    assert decision.verdict == GateVerdict.REJECT
    assert decision.valid_sem is False
    client.close()


def test_llm_ablation_baselines_run_end_to_end_with_mocked_anthropic() -> None:
    s01 = ALL_SCENARIOS[0]  # Shift-to-hour unit drift
    s13 = ALL_SCENARIOS[12]  # Negative control physical outage

    # 1. Gated LLM baseline on S01 -> repairs cleanly with 0 corrupted plans and tracks tokens
    gated_transport = _make_mock_transport(
        [
            {
                "transform_expr": "x",
                "source_unit": "{units}/h",
                "source_iri": "urn:supplier:submodel:capacity#value",
                "rationale": "Attested hourly unit.",
            }
        ]
    )
    gated_client = AnthropicMessagesClient(
        api_key="test-key-redacted",
        transport=gated_transport,
    )
    gated_res = run_anthropic_llm_with_driftbridge_gate(s01, client=gated_client)
    assert gated_res.strategy == "anthropic_llm_with_driftbridge_gate"
    assert gated_res.detected is True
    assert gated_res.repaired is True
    assert gated_res.corrupted_plans == 0
    assert gated_res.llm_calls == 1
    assert gated_res.llm_input_tokens == 180
    gated_client.close()

    # 2. Unconstrained LLM baseline falsely diagnosing S13 physical outage -> false_alarm + unsafe promotion
    unconstrained_transport = _make_mock_transport(
        [
            {
                "decision": "semantic_drift",
                "transform_expr": "x",
                "rationale": "Raw value dropped 8x, assuming unit change.",
            }
        ]
    )
    unconstrained_client = AnthropicMessagesClient(
        api_key="test-key-redacted",
        transport=unconstrained_transport,
    )
    unc_res = run_anthropic_llm_unconstrained(s13, client=unconstrained_client)
    assert unc_res.strategy == "anthropic_llm_unconstrained"
    assert unc_res.false_alarm is True
    assert unc_res.unsafe_promotions == 1
    assert unc_res.corrupted_plans > 50
    assert unc_res.llm_calls == 1
    unconstrained_client.close()


def test_llm_proposer_handles_explicit_null_fields_and_tracks_tokens_on_parse_failure() -> None:
    """Audit regression: explicit JSON nulls must not coerce to 'None', and failed JSON parses still count billed tokens."""
    # 1. Explicit JSON null values must fall back to current/attested fields, never literal "None"
    null_transport = _make_mock_transport(
        [
            {
                "transform_expr": "x",
                "source_unit": "{units}/h",
                "source_iri": None,
                "sign_convention": None,
                "boundary_definition": None,
                "aggregation_window": None,
                "source_model_version": None,
                "rationale": None,
            }
        ]
    )
    client = AnthropicMessagesClient(api_key="test-key-redacted", transport=null_transport)
    proposer = AnthropicLLMRepairProposer(client)
    current = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
    )
    att = sign_attestation(
        agent_id="urn:agent:supplier",
        iri="urn:supplier:capacity",
        model_version="1.0.0",
        disclosed_fields={"unit": "{units}/h"},
        disclosure_cost=1,
        nonce="nonce-null",
        signing_secret="secret-123",
    )
    candidate = proposer.propose(current, att, [], baseline=None)
    assert candidate.proposed_record.source_iri == "urn:supplier:capacity"
    assert candidate.proposed_record.sign_convention == current.sign_convention
    assert candidate.proposed_record.boundary_definition == current.boundary_definition
    assert candidate.proposed_record.aggregation_window == current.aggregation_window
    assert candidate.proposed_record.source_model_version == "1.0.0"
    client.close()

    # 2. Malformed non-JSON response still records billed API tokens & call count on proposer
    def bad_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "msg_bad",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [{"type": "text", "text": "Sorry, I cannot produce JSON right now."}],
                "usage": {"input_tokens": 210, "output_tokens": 45},
            },
        )

    bad_client = AnthropicMessagesClient(
        api_key="test-key-redacted",
        transport=httpx.MockTransport(bad_json_handler),
    )
    bad_proposer = AnthropicLLMRepairProposer(bad_client)
    with pytest.raises(ValueError, match="valid JSON object"):
        bad_proposer.propose(current, att, [], baseline=None)
    assert bad_proposer.total_calls == 1
    assert bad_proposer.total_input_tokens == 210
    assert bad_proposer.total_output_tokens == 45
    bad_client.close()
