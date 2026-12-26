"""Live end-to-end verification script for the 3-company DriftBridge v0.3 Docker Compose pilot."""

from __future__ import annotations

import subprocess
import sys
import time

import httpx

SUPPLIER_URL = "http://localhost:8001"
SIDECAR_URL = "http://localhost:8000"
ASSEMBLER_URL = "http://localhost:8002"

VIEWER_HEADERS = {"X-API-Key": "pilot-viewer-token"}
OPERATOR_HEADERS = {"X-API-Key": "pilot-operator-token"}
STEWARD_HEADERS = {"Authorization": "Bearer pilot-steward-token"}

AAS_MID = "supplier:capacity->assembler:hourly_throughput"


def _wait_healthy(client: httpx.Client, url: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = client.get(f"{url}/health", timeout=3.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.75)
    raise RuntimeError(f"Service at {url} failed to become healthy within {timeout_s}s.")


def main() -> None:
    with httpx.Client(timeout=20.0) as client:
        print("[1/9] Waiting for all 3 containers to report healthy...")
        for url in (SUPPLIER_URL, SIDECAR_URL, ASSEMBLER_URL):
            _wait_healthy(client, url)

        print("[2/9] Bootstrapping BaSyx AAS and Catena-X SAMM mappings...")
        boot = client.post(f"{ASSEMBLER_URL}/bootstrap")
        boot.raise_for_status()
        assert boot.json()["bootstrapped"] is True

        print("[3/9] Warming 10 BaSyx AAS + 10 Catena-X SAMM healthy ticks...")
        for _ in range(10):
            r1 = client.post(f"{ASSEMBLER_URL}/tick").json()
            assert r1["action"] == "EXECUTE_PLAN" and r1["scheduled_units"] == 80.0
            r2 = client.post(f"{ASSEMBLER_URL}/samm/tick").json()
            assert r2["action"] == "EXECUTE_PLAN" and r2["scheduled_units"] == 80.0

        print("[4/9] Negative control: injecting 87.5% genuine physical outage (MUST NOT false-alarm)...")
        client.post(f"{SUPPLIER_URL}/inject-drift", json={"mode": "physical_outage"}).raise_for_status()
        outage_tick = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert outage_tick["action"] == "EXECUTE_PLAN", outage_tick
        assert outage_tick["scheduled_units"] == 10.0
        client.post(f"{SUPPLIER_URL}/inject-drift", json={"mode": "reset"}).raise_for_status()
        assert client.post(f"{ASSEMBLER_URL}/tick").json()["scheduled_units"] == 80.0

        print("[5/9] Injecting unannounced BaSyx AAS shift-to-hour drift (⊥ -> auto-promote v2)...")
        client.post(f"{SUPPLIER_URL}/inject-drift", json={"mode": "shift_to_hour"}).raise_for_status()
        t_drift = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert t_drift["action"] == "SAFE_HOLD_ON_BOTTOM" and t_drift["symbol"] == "⊥"
        t_recover = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert t_recover["action"] == "EXECUTE_PLAN" and t_recover["mapping_version"] == 2
        assert t_recover["scheduled_units"] == 80.0

        print("[6/9] Injecting Catena-X SAMM 2.2.0 version bump v2.0.0->3.0.0 (⊥ -> auto-promote v2)...")
        client.post(f"{SUPPLIER_URL}/inject-drift", json={"mode": "samm_version_bump"}).raise_for_status()
        s_drift = client.post(f"{ASSEMBLER_URL}/samm/tick").json()
        assert s_drift["action"] == "SAFE_HOLD_ON_BOTTOM" and s_drift["symbol"] == "⊥"
        s_recover = client.post(f"{ASSEMBLER_URL}/samm/tick").json()
        assert s_recover["action"] == "EXECUTE_PLAN" and s_recover["mapping_version"] == 2
        assert s_recover["scheduled_units"] == 80.0

        print("[7/9] Injecting conceptual boundary_shift (escalates to PENDING_APPROVAL)...")
        client.post(f"{SUPPLIER_URL}/inject-drift", json={"mode": "boundary_shift"}).raise_for_status()
        b_drift = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert b_drift["action"] == "SAFE_HOLD_ON_BOTTOM"
        pending = client.get(f"{SIDECAR_URL}/repairs/pending", headers=VIEWER_HEADERS).json()
        assert len(pending) == 1 and pending[0]["mapping_id"] == AAS_MID

        print("[8/9] RESTARTING driftbridge-sidecar container mid-approval to verify SQLite+Oxigraph recovery...")
        subprocess.run(
            ["docker", "compose", "-f", "docker/docker-compose.yml", "restart", "driftbridge-sidecar"],
            check=True,
        )
        _wait_healthy(client, SIDECAR_URL)

        # Verify pending approval, ⊥ fail-closed behavior, and RBAC survived container restart!
        pending_after = client.get(f"{SIDECAR_URL}/repairs/pending", headers=VIEWER_HEADERS).json()
        assert len(pending_after) == 1 and pending_after[0]["mapping_id"] == AAS_MID
        still_held = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert still_held["action"] == "SAFE_HOLD_ON_BOTTOM"

        assert client.post(f"{SIDECAR_URL}/repairs/{AAS_MID}/approve", json={"steward": "spoof"}).status_code == 401
        assert (
            client.post(
                f"{SIDECAR_URL}/repairs/{AAS_MID}/approve",
                json={"steward": "spoof"},
                headers=OPERATOR_HEADERS,
            ).status_code
            == 403
        )
        approved = client.post(
            f"{SIDECAR_URL}/repairs/{AAS_MID}/approve",
            json={"steward": "fake-spoof"},
            headers=STEWARD_HEADERS,
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["version"] == 3
        assert approved.json()["created_by"] == "alice-steward"

        resumed = client.post(f"{ASSEMBLER_URL}/tick").json()
        assert resumed["action"] == "EXECUTE_PLAN" and resumed["mapping_version"] == 3
        assert abs(resumed["scheduled_units"] - 80.0) <= 1.0

        print("[9/9] Verifying Steward Governance UI (/ui), Prometheus (/metrics), and PROV-O receipts...")
        ui = client.get(f"{SIDECAR_URL}/ui")
        assert ui.status_code == 200 and "Steward Governance Console" in ui.text
        prom = client.get(f"{SIDECAR_URL}/metrics", headers=VIEWER_HEADERS)
        assert prom.status_code == 200 and "driftbridge_observations_total" in prom.text
        assert "driftbridge_steward_actions_total" in prom.text
        prov = client.get(f"{SIDECAR_URL}/provenance/{AAS_MID}", headers=VIEWER_HEADERS).json()
        assert any(
            ev["action"] == "STEWARD_APPROVE_REPAIR" and ev["agent_iri"] == "alice-steward"
            for ev in prov
        )

    print("ALL 9 LIVE DOCKER COMPOSE PILOT CHECKS PASSED!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"PILOT SMOKE FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
