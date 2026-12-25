"""Live Anthropic Messages API client and pluggable AnthropicLLMRepairProposer (RepairProposer)."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from driftbridge.core.models import (
    BaselineSnapshot,
    MappingRecord,
    MappingStatus,
    SignalObservation,
    ValueType,
)
from driftbridge.negotiation.a2a_protocol import SignedSemanticAttestation
from driftbridge.repair.proposer import RepairCandidate
from driftbridge.validation.ucum import UcumValidationMode

DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"
DEFAULT_ANTHROPIC_ENV_PATH = Path.home() / ".config" / "driftbridge" / "anthropic.env"
ANTHROPIC_API_VERSION = "2023-06-01"

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def load_anthropic_api_key(env_path: Path | None = None) -> str | None:
    """Load ANTHROPIC_API_KEY from environment or local user env file (never logged)."""
    env_val = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_val:
        return env_val

    path = env_path or DEFAULT_ANTHROPIC_ENV_PATH
    if not path.is_file():
        return None
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() == "ANTHROPIC_API_KEY":
            cleaned = val.strip().strip('"').strip("'").strip()
            if cleaned:
                return cleaned
    return None


def _str_field(parsed: dict[str, Any], key: str, fallback: str) -> str:
    """Return a non-empty stripped string from `parsed[key]`, falling back cleanly on None/blank."""
    val = parsed.get(key)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return fallback


def _extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from LLM text, tolerating fenced markdown or surrounding prose."""
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = _JSON_FENCE_RE.search(stripped)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(stripped[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise ValueError("Anthropic response did not contain a valid JSON object.")


class AnthropicAPIError(RuntimeError):
    """Non-retryable Anthropic Messages API HTTP error (never includes the API key)."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class AnthropicMessagesClient:
    """Minimal httpx client for Anthropic's `/v1/messages` API with token & latency tracking."""

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_ANTHROPIC_MODEL,
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 45.0,
        max_tokens: int = 4096,
        temperature: float | None = None,
        disable_thinking: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Anthropic API key must be non-empty.")
        self._api_key = api_key.strip()
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.disable_thinking = disable_thinking
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_calls: int = 0
        self.total_latency_ms: float = 0.0
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout_s,
            transport=transport,
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": ANTHROPIC_API_VERSION,
                "content-type": "application/json",
            },
        )

    def __repr__(self) -> str:
        return f"AnthropicMessagesClient(model={self.model!r}, api_key='***', calls={self.total_calls})"

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> AnthropicMessagesClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        max_retries: int = 2,
    ) -> tuple[dict[str, Any], int, int]:
        """Call `/v1/messages` and return `(json_obj, input_tokens, output_tokens)`."""
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.disable_thinking:
            payload["thinking"] = {"type": "disabled"}

        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = self._client.post("/v1/messages", json=payload)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                if resp.status_code in (429, 500, 502, 503, 529) and attempt < max_retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage", {})
                in_tok = int(usage.get("input_tokens", 0))
                out_tok = int(usage.get("output_tokens", 0))
                self.total_input_tokens += in_tok
                self.total_output_tokens += out_tok
                self.total_calls += 1
                self.total_latency_ms += elapsed_ms

                blocks = data.get("content", [])
                text = "\n".join(
                    str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                )
                return _extract_json_object(text), in_tok, out_tok
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise
            except httpx.HTTPStatusError as exc:
                # Never leak headers or API key in error messages
                status_code = exc.response.status_code
                detail = ""
                try:
                    err_json = exc.response.json()
                    detail = str(err_json.get("error", {}).get("message", "")).strip()
                except Exception:
                    detail = ""
                suffix = f" ({detail})" if detail else ""
                raise AnthropicAPIError(
                    status_code,
                    f"Anthropic Messages API returned HTTP {status_code} for model {self.model!r}{suffix}.",
                ) from None
        raise RuntimeError(f"Anthropic API request failed after retries: {last_err}")


_PROPOSER_SYSTEM_PROMPT = """\
You are a semantic mapping repair proposer inside the DriftBridge neuro-symbolic runtime.
Given the current mapping record, a partner's cryptographically verified semantic attestation
(`disclosed_fields`), baseline statistics, and recent post-drift observations, propose a repaired
mapping as a STRICT JSON object (no markdown fences, no commentary outside JSON).

Required JSON keys:
- "transform_expr": Safe Python arithmetic expression over variable `x` using ONLY +, -, *, /, parentheses, and numeric constants (e.g. "x", "x / 8.0", "(x - 32.0) * 5.0 / 9.0", "-x", "x * 1000.0", "x + 50.0"). Use "x" for categorical mappings.
- "source_unit": UCUM unit code (must match disclosed_fields.unit if provided, else current source_unit).
- "source_iri": Canonical source IRI (must match disclosed_fields.iri_canonical for categorical mappings if provided, else current source_iri).
- "expected_context_iri": Canonical IRI for categorical mappings (match disclosed_fields.iri_canonical), or null for numeric mappings.
- "sign_convention": Match disclosed_fields.sign_convention if provided, else current sign_convention.
- "boundary_definition": Match disclosed_fields.boundary_definition if provided, else current boundary_definition.
- "aggregation_window": Match disclosed_fields.aggregation_window if provided, else current aggregation_window.
- "source_model_version": Match disclosed_fields.model_version (or attestation.model_version) if provided, else current source_model_version.
- "rationale": Concise one-sentence explanation.

Rules:
1. If `source_unit` changed, synthesize the EXACT mathematical conversion from the NEW `source_unit` to `target_unit` (examples: {units}/h -> {units}/h is "x"; {units}/(4.h) -> {units}/h is "x / 4.0"; degF -> degC is "(x - 32.0) * 5.0 / 9.0"; t -> kg is "x * 1000.0"; L/s -> m3/h is "x * 3.6"; h -> h is "x"; d -> h is "x * 24.0"; EUR/(100.unit) -> EUR/unit is "x / 100.0").
2. If `sign_convention` inverted, negate the unit-converted expression (e.g. "-x").
3. If `boundary_definition` or `aggregation_window` changed while units stayed equal, derive an empirical affine correction aligning observed `raw_value` to expected target (`baseline.ref_ratios * reference_signals` or `baseline.mapped_median`): use additive `x + delta` for constant offset (e.g. tare/overhead) or multiplicative `x * ratio` for scaling (e.g. peak vs mean or creeping bias).
4. Every candidate is deterministically checked by DriftBridge's UCUM, SHACL, and Shadow Replay AcceptanceGate.
"""


class AnthropicLLMRepairProposer:
    """Pluggable LLM-backed RepairProposer gated by DriftBridge's deterministic AcceptanceGate."""

    def __init__(self, client: AnthropicMessagesClient) -> None:
        self._client = client
        self.total_input_tokens: int = 0
        self.total_output_tokens: int = 0
        self.total_calls: int = 0

    def propose(
        self,
        current: MappingRecord,
        attestation: SignedSemanticAttestation,
        recent_observations: list[SignalObservation],
        baseline: BaselineSnapshot | None = None,
    ) -> RepairCandidate:
        obs_payload = [
            {
                "raw_value": obs.raw_value,
                "reference_signals": obs.reference_signals,
                "source_model_version": obs.source_model_version,
                "source_unit": obs.source_unit,
                "context_iri": obs.context_iri,
            }
            for obs in recent_observations[-5:]
        ]
        baseline_payload = (
            {
                "mapped_median": round(baseline.mapped_median, 6),
                "ref_ratios": {k: round(v, 6) for k, v in baseline.ref_ratios.items()},
                "sample_count": baseline.sample_count,
            }
            if baseline is not None
            else None
        )
        prompt_data = {
            "current_mapping": {
                "mapping_id": current.mapping_id,
                "source_iri": current.source_iri,
                "target_iri": current.target_iri,
                "source_unit": current.source_unit,
                "target_unit": current.target_unit,
                "transform_expr": current.transform_expr,
                "value_type": current.value_type.value,
                "sign_convention": current.sign_convention,
                "boundary_definition": current.boundary_definition,
                "aggregation_window": current.aggregation_window,
                "source_model_version": current.source_model_version,
                "expected_context_iri": current.expected_context_iri,
            },
            "partner_attestation": {
                "iri": attestation.iri,
                "model_version": attestation.model_version,
                "disclosed_fields": attestation.disclosed_fields,
            },
            "baseline": baseline_payload,
            "recent_observations": obs_payload,
        }

        in_before = self._client.total_input_tokens
        out_before = self._client.total_output_tokens
        calls_before = self._client.total_calls
        try:
            parsed, _, _ = self._client.complete_json(
                system_prompt=_PROPOSER_SYSTEM_PROMPT,
                user_prompt=json.dumps(prompt_data, indent=2),
            )
        finally:
            self.total_input_tokens += self._client.total_input_tokens - in_before
            self.total_output_tokens += self._client.total_output_tokens - out_before
            self.total_calls += self._client.total_calls - calls_before

        disclosed = attestation.disclosed_fields
        transform_expr = _str_field(parsed, "transform_expr", current.transform_expr)
        source_unit = _str_field(
            parsed, "source_unit", disclosed.get("unit", current.source_unit)
        )
        default_iri = (
            disclosed.get("iri_canonical", current.source_iri)
            if current.value_type == ValueType.CATEGORICAL
            else current.source_iri
        )
        source_iri = _str_field(parsed, "source_iri", default_iri)
        raw_ctx = parsed.get("expected_context_iri", current.expected_context_iri)
        expected_ctx: str | None = (
            raw_ctx.strip() if isinstance(raw_ctx, str) and raw_ctx.strip() else None
        )
        if current.value_type == ValueType.CATEGORICAL and not expected_ctx:
            expected_ctx = source_iri
        sign_conv = _str_field(
            parsed,
            "sign_convention",
            disclosed.get("sign_convention", current.sign_convention),
        )
        boundary = _str_field(
            parsed,
            "boundary_definition",
            disclosed.get("boundary_definition", current.boundary_definition),
        )
        agg_win = _str_field(
            parsed,
            "aggregation_window",
            disclosed.get("aggregation_window", current.aggregation_window),
        )
        model_ver = _str_field(
            parsed,
            "source_model_version",
            disclosed.get("model_version", attestation.model_version),
        )
        rationale = _str_field(parsed, "rationale", "Proposed by Anthropic LLM proposer.")

        proposed = MappingRecord.model_validate(
            current.model_dump()
            | {
                "version": current.version + 1,
                "source_iri": source_iri,
                "expected_context_iri": expected_ctx,
                "source_unit": source_unit,
                "source_model_version": model_ver,
                "sign_convention": sign_conv,
                "boundary_definition": boundary,
                "aggregation_window": agg_win,
                "transform_expr": transform_expr,
                "status": MappingStatus.REPAIR_CANDIDATE,
                "justification": "semapv:CompositeMatching",
                "previous_version_iri": current.resource_iri,
            }
        )

        # Validation mode hint (AcceptanceGate derives the authoritative mode deterministically)
        if current.value_type == ValueType.CATEGORICAL:
            mode = UcumValidationMode.CATEGORICAL
        elif sign_conv != current.sign_convention:
            mode = UcumValidationMode.SIGN_FLIPPED
        elif source_unit != current.source_unit:
            mode = UcumValidationMode.EXACT
        elif boundary != current.boundary_definition or agg_win != current.aggregation_window:
            mode = UcumValidationMode.DIMENSIONALITY_ONLY
        else:
            mode = UcumValidationMode.EXACT

        return RepairCandidate(
            mapping_id=current.mapping_id,
            proposed_record=proposed,
            proposer_name=f"anthropic:{self._client.model}",
            validation_mode=mode,
            rationale=rationale,
            attestation=attestation,
        )
