"""Zero-dependency Prometheus metrics exposition and W3C traceparent utilities for DriftBridge v0.3."""

from __future__ import annotations

import re
import secrets
import threading

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

_TRACEPARENT_RE = re.compile(
    r"^(?P<version>[0-9a-f]{2})-(?P<trace_id>[0-9a-f]{32})-(?P<parent_id>[0-9a-f]{16})-(?P<flags>[0-9a-f]{2})$"
)

_LATENCY_BUCKETS_MS: tuple[float, ...] = (
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    25.0,
    50.0,
    100.0,
    500.0,
    2000.0,
)


def _escape_prom_label(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def resolve_traceparent(header: str | None) -> str:
    """Validate an incoming W3C Trace Context `traceparent` header or mint a fresh valid one."""
    if header is not None:
        raw = header.strip()
        if raw == header and "\n" not in raw and "\r" not in raw:
            m = _TRACEPARENT_RE.match(raw)
            if (
                m is not None
                and m.group("version") != "ff"
                and m.group("trace_id") != "0" * 32
                and m.group("parent_id") != "0" * 16
            ):
                return raw
    return f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"


class SidecarMetrics:
    """Thread-safe Prometheus text exposition registry for DriftBridge sidecar observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._observations: dict[str, int] = {}
        self._quarantines: dict[str, int] = {}
        self._repairs: dict[str, int] = {}
        self._steward_actions: dict[str, int] = {}
        self._disclosure_units_total: int = 0
        self._latency_bucket_counts: dict[float, int] = {b: 0 for b in _LATENCY_BUCKETS_MS}
        self._latency_inf_count: int = 0
        self._latency_sum_ms: float = 0.0

    def record_observation(self, classification: str, latency_ms: float) -> None:
        with self._lock:
            self._observations[classification] = self._observations.get(classification, 0) + 1
            safe_ms = max(0.0, float(latency_ms))
            self._latency_sum_ms += safe_ms
            self._latency_inf_count += 1
            for bound in _LATENCY_BUCKETS_MS:
                if safe_ms <= bound:
                    self._latency_bucket_counts[bound] += 1

    def record_quarantine(self, mapping_id: str) -> None:
        with self._lock:
            self._quarantines[mapping_id] = self._quarantines.get(mapping_id, 0) + 1

    def record_repair(self, verdict: str, disclosure_units: int = 0) -> None:
        with self._lock:
            self._repairs[verdict] = self._repairs.get(verdict, 0) + 1
            self._disclosure_units_total += max(0, int(disclosure_units))

    def record_steward_action(self, action: str) -> None:
        key = action.strip().lower()
        with self._lock:
            self._steward_actions[key] = self._steward_actions.get(key, 0) + 1

    def snapshot_summary(self) -> dict[str, object]:
        with self._lock:
            return {
                "observations_total": sum(self._observations.values()),
                "quarantines_total": sum(self._quarantines.values()),
                "disclosure_units_total": self._disclosure_units_total,
                "repairs_by_verdict": dict(self._repairs),
                "steward_actions": dict(self._steward_actions),
            }

    def render_prometheus(
        self,
        *,
        status_counts: dict[str, int],
        pending_approvals: int,
    ) -> str:
        """Render metrics in valid Prometheus text exposition format 0.0.4."""
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP driftbridge_observations_total Total observations processed by classification.")
            lines.append("# TYPE driftbridge_observations_total counter")
            for cls_name in sorted(self._observations):
                lbl = _escape_prom_label(cls_name)
                lines.append(
                    f'driftbridge_observations_total{{classification="{lbl}"}} {self._observations[cls_name]}'
                )

            lines.append("# HELP driftbridge_quarantines_total Total quarantine sentinel (⊥) emissions by mapping.")
            lines.append("# TYPE driftbridge_quarantines_total counter")
            for mid in sorted(self._quarantines):
                lbl = _escape_prom_label(mid)
                lines.append(
                    f'driftbridge_quarantines_total{{mapping_id="{lbl}"}} {self._quarantines[mid]}'
                )

            lines.append("# HELP driftbridge_repairs_total Total repair gate verdicts.")
            lines.append("# TYPE driftbridge_repairs_total counter")
            for verdict in sorted(self._repairs):
                lbl = _escape_prom_label(verdict)
                lines.append(f'driftbridge_repairs_total{{verdict="{lbl}"}} {self._repairs[verdict]}')

            lines.append("# HELP driftbridge_steward_actions_total Total human steward governance actions.")
            lines.append("# TYPE driftbridge_steward_actions_total counter")
            for action in sorted(self._steward_actions):
                lbl = _escape_prom_label(action)
                lines.append(
                    f'driftbridge_steward_actions_total{{action="{lbl}"}} {self._steward_actions[action]}'
                )

            lines.append("# HELP driftbridge_disclosure_units_total Cumulative A2A privacy disclosure units spent.")
            lines.append("# TYPE driftbridge_disclosure_units_total counter")
            lines.append(f"driftbridge_disclosure_units_total {self._disclosure_units_total}")

            lines.append("# HELP driftbridge_step_latency_ms Observation processing latency in milliseconds.")
            lines.append("# TYPE driftbridge_step_latency_ms histogram")
            for bound in _LATENCY_BUCKETS_MS:
                lines.append(
                    f'driftbridge_step_latency_ms_bucket{{le="{bound:g}"}} {self._latency_bucket_counts[bound]}'
                )
            lines.append(
                f'driftbridge_step_latency_ms_bucket{{le="+Inf"}} {self._latency_inf_count}'
            )
            lines.append(f"driftbridge_step_latency_ms_sum {self._latency_sum_ms:.6f}")
            lines.append(f"driftbridge_step_latency_ms_count {self._latency_inf_count}")

        lines.append("# HELP driftbridge_mappings_gauge Current number of registered mappings by status.")
        lines.append("# TYPE driftbridge_mappings_gauge gauge")
        for status_key in sorted(status_counts):
            lbl = _escape_prom_label(status_key)
            lines.append(f'driftbridge_mappings_gauge{{status="{lbl}"}} {status_counts[status_key]}')

        lines.append("# HELP driftbridge_pending_approvals Current repair candidates awaiting steward approval.")
        lines.append("# TYPE driftbridge_pending_approvals gauge")
        lines.append(f"driftbridge_pending_approvals {pending_approvals}")

        return "\n".join(lines) + "\n"
