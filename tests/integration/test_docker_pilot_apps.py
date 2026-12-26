"""Offline ASGI tests for the upgraded v0.3 Docker pilot supplier & assembler apps (Task 5)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from docker.supplier_app import app as supplier_app


def test_supplier_app_serves_basyx_aas_and_catenax_samm_and_supports_all_drift_modes() -> None:
    client = TestClient(supplier_app)

    # Reset to clean baseline
    r0 = client.post("/inject-drift", json={"mode": "reset"})
    assert r0.status_code == 200

    # 1. BaSyx AAS telemetry
    aas_obs = client.get("/aas/telemetry")
    assert aas_obs.status_code == 200
    assert aas_obs.json()["raw_value"] == 800.0

    # 2. Catena-X SAMM 2.2.0 telemetry
    samm_obs = client.get("/samm/telemetry")
    assert samm_obs.status_code == 200
    samm_data = samm_obs.json()
    assert samm_data["mapping_id"] == "catenax:week_capacity->oem:hourly_capacity"
    assert samm_data["source_model_version"] == "2.0.0"
    assert samm_data["raw_value"] == 800.0

    # 3. SAMM version bump drift
    r_samm = client.post("/inject-drift", json={"mode": "samm_version_bump"})
    assert r_samm.status_code == 200
    samm_drifted = client.get("/samm/telemetry").json()
    assert samm_drifted["source_model_version"] == "3.0.0"
    assert samm_drifted["raw_value"] == 100.0

    # 4. Boundary shift drift (triggers ESCALATE_HUMAN -> PENDING_APPROVAL!)
    r_bnd = client.post("/inject-drift", json={"mode": "boundary_shift"})
    assert r_bnd.status_code == 200
    assert r_bnd.json()["state"]["boundary_definition"] == "gross_including_maintenance"

    # Reset cleanly so global state is tidy
    client.post("/inject-drift", json={"mode": "reset"})
