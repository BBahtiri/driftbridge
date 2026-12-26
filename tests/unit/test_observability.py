"""Unit tests for v0.3 Prometheus /metrics exposition and W3C traceparent propagation (Task 3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from driftbridge.core.models import ImpactLevel, MappingRecord, SignalObservation
from driftbridge.negotiation.a2a_protocol import A2ASemanticNegotiator
from driftbridge.negotiation.responder import PartnerSemanticResponder
from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.sidecar import DriftBridgeSidecar
from driftbridge.runtime.telemetry import SidecarMetrics, resolve_traceparent


def test_resolve_traceparent_preserves_valid_and_replaces_malformed_headers() -> None:
    valid = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert resolve_traceparent(valid) == valid

    # Malformed / header-injection / zero-trace-id inputs MUST generate a fresh valid traceparent
    for bad in (
        None,
        "",
        "not-a-traceparent",
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01\r\nX-Evil: 1",
    ):
        fresh = resolve_traceparent(bad)
        assert fresh != bad
        parts = fresh.split("-")
        assert len(parts) == 4 and parts[0] == "00" and len(parts[1]) == 32 and len(parts[2]) == 16


def test_prometheus_metrics_escapes_labels_and_exposes_counters_histograms_gauges() -> None:
    metrics = SidecarMetrics()
    metrics.record_observation("HEALTHY", latency_ms=1.2)
    metrics.record_quarantine('map:"quoted"\nline')
    metrics.record_repair("PROMOTE", disclosure_units=2)
    metrics.record_steward_action("approve")

    text = metrics.render_prometheus(
        status_counts={"ACTIVE": 3, "QUARANTINED": 1},
        pending_approvals=1,
    )
    assert 'driftbridge_observations_total{classification="HEALTHY"} 1' in text
    assert 'driftbridge_quarantines_total{mapping_id="map:\\"quoted\\"\\nline"} 1' in text
    assert 'driftbridge_repairs_total{verdict="PROMOTE"} 1' in text
    assert "driftbridge_disclosure_units_total 2" in text
    assert 'driftbridge_steward_actions_total{action="approve"} 1' in text
    assert 'driftbridge_step_latency_ms_bucket{le="+Inf"} 1' in text
    assert "driftbridge_step_latency_ms_count 1" in text
    assert 'driftbridge_mappings_gauge{status="ACTIVE"} 3' in text
    assert "driftbridge_pending_approvals 1" in text


def test_http_api_propagates_traceparent_and_serves_prometheus_metrics() -> None:
    secret = "obs-secret"
    responder = PartnerSemanticResponder(
        agent_id="urn:agent:obs-supplier",
        name="Obs Supplier",
        signing_secret=secret,
    )
    responder.register_field_semantics(
        iri="urn:supplier:cap",
        model_version="1.0.0",
        metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
    )
    sidecar = DriftBridgeSidecar(
        negotiator=A2ASemanticNegotiator(responder=responder),
        partner_secret=secret,
    )
    mid = "supplier:cap->assembler:hourly"
    sidecar.register_mapping(
        MappingRecord(
            mapping_id=mid,
            source_iri="urn:supplier:cap",
            target_iri="urn:assembler:hourly",
            source_unit="{units}/(8.h)",
            target_unit="{units}/h",
            transform_expr="x / 8.0",
            impact_level=ImpactLevel.MEDIUM,
        )
    )
    app = create_sidecar_app(sidecar)
    client = TestClient(app)

    incoming_tp = "00-abcdef0123456789abcdef0123456789-1234567890abcdef-01"
    t0 = datetime(2026, 12, 26, 11, 0, 0, tzinfo=UTC)
    for step in range(10):
        resp = client.post(
            "/translate",
            json=SignalObservation(
                mapping_id=mid,
                timestamp=t0 + timedelta(minutes=step),
                raw_value=800.0,
                source_iri="urn:supplier:cap",
                source_model_version="1.0.0",
                reference_signals={"delivered_units": 95.0},
            ).model_dump(mode="json"),
            headers={"traceparent": incoming_tp},
        )
        assert resp.status_code == 200
        assert resp.headers.get("traceparent") == incoming_tp
        assert resp.json()["provenance_envelope"]["traceparent"] == incoming_tp

    # Inject shift-to-hour drift -> quarantine + PROMOTE repair
    responder.register_field_semantics(
        iri="urn:supplier:cap",
        model_version="1.0.0",
        metadata={"unit": "{units}/h", "time_base": "1h"},
    )
    drift_resp = client.post(
        "/translate",
        json=SignalObservation(
            mapping_id=mid,
            timestamp=t0 + timedelta(minutes=10),
            raw_value=100.0,
            source_iri="urn:supplier:cap",
            source_model_version="1.0.0",
            reference_signals={"delivered_units": 95.0},
        ).model_dump(mode="json"),
    )
    assert drift_resp.status_code == 200
    assert drift_resp.json()["quarantined"] is True
    assert drift_resp.headers.get("traceparent", "").startswith("00-")

    m_resp = client.get("/metrics")
    assert m_resp.status_code == 200
    assert "text/plain" in m_resp.headers.get("content-type", "")
    body = m_resp.text
    assert 'driftbridge_observations_total{classification="HEALTHY"} 10' in body
    assert 'driftbridge_observations_total{classification="DRIFT_CONFIRMED"} 1' in body
    assert f'driftbridge_quarantines_total{{mapping_id="{mid}"}} 1' in body
    assert 'driftbridge_repairs_total{verdict="PROMOTE"} 1' in body
    assert "driftbridge_disclosure_units_total 2" in body
    assert "driftbridge_step_latency_ms_count 11" in body
