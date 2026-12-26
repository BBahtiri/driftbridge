# DriftBridge v0.3 Production Sidecar & Governed Steward Pilot Plan

> **For agentic workers:** Implementing via native TDD task-by-task execution on `feat/driftbridge-v0.3-production-sidecar`, followed by whole-branch review and live Docker Compose verification.

**Goal:** Harden `DriftBridgeSidecar` into a crash-safe, RBAC-governed, Prometheus/traceparent-observable service with an embedded Steward Governance Console (`GET /ui`) and a live-verified 3-company Docker Compose pilot.

**Architecture:** Pair existing disk-backed `OxigraphMappingRegistry` with a SQLite WAL `SidecarStateStore` under one `--data-dir`; enforce constant-time role-based auth (`viewer`/`operator`/`steward`/`admin`, disabled by default) with HMAC steward receipts; expose zero-dependency Prometheus `/metrics`, W3C `traceparent`, and a self-contained `/ui` governance console from FastAPI.

**Tech Stack:** Python 3.12, `sqlite3` (WAL), `pyoxigraph`, `fastapi`, `uvicorn`, `httpx`, `typer`, `docker compose`, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-26-driftbridge-v0.3-production-sidecar-design.md`

## Global Constraints

- Auth defaults to **disabled** for bare `driftbridge sidecar serve`; activates when tokens are provided or `DRIFTBRIDGE_AUTH_MODE=required`.
- Zero secrets or raw tokens in logs, reprs, error messages, or git commits.
- All offline `pytest` suites remain 100% green without API keys or running Docker daemons.
- Every task follows strict RED→GREEN TDD with frequent scoped commits.

## Review Focus

1. **Mid-approval sidecar restart**: pending `RepairDecision`, `ProvenanceRecord` history, `BaselineSnapshot`, and `MappingHealthChannel` status MUST survive restart and fail closed to `⊥` until steward approves.
2. **Spoofed steward identity**: when auth is enabled, `POST /repairs/{id}/approve` with `{"steward": "fake"}` MUST ignore the body actor and record the token's verified `principal_id` + HMAC receipt.
3. **Fail-closed auth config**: `DRIFTBRIDGE_AUTH_MODE=required` with empty/missing token list MUST raise `ValueError` at startup.
4. **Malformed `traceparent` / Prometheus label injection**: invalid `traceparent` headers must be replaced by a fresh valid W3C `traceparent`; Prometheus label values must escape `\`, `"`, and `\n`.
5. **XSS in Steward Governance UI**: arbitrary mapping IDs/reasons containing `<script>` must never execute unescaped HTML in `/ui`.

---

### Task 1: Crash-Safe Persistence (`SidecarStateStore` + Restart Hydration)
- **Files:** Create `src/driftbridge/runtime/state_store.py`, modify `src/driftbridge/detection/discriminator.py`, `src/driftbridge/runtime/sidecar.py`, create `tests/unit/test_persistence_restart.py`.
- **Interfaces:** `SidecarStateStore(db_path: Path | str)` exposing `save_pending_decision`, `delete_pending_decision`, `load_pending_decisions`, `append_provenance`, `load_provenance`, `save_detector_baseline`, `load_detector_baselines`, `save_recent_observations`, `load_recent_observations`, `close`; `DriftBridgeSidecar(..., data_dir: Path | str | None = None)`.
- [ ] Write failing restart-recovery tests in `tests/unit/test_persistence_restart.py`, verify RED.
- [ ] Implement `SidecarStateStore` (SQLite WAL) and wire hydration/persistence in `CrossSignalDriftDetector` + `DriftBridgeSidecar`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 2: Steward Auth / RBAC & Signed Approval Receipts
- **Files:** Create `src/driftbridge/runtime/auth.py`, modify `src/driftbridge/runtime/sidecar.py`, `src/driftbridge/runtime/api.py`, create `tests/unit/test_auth_rbac.py`.
- **Interfaces:** `AuthRole`, `TokenPrincipal`, `AuthManager.from_env(...)`, `AuthManager.authenticate(request) -> TokenPrincipal | None`, `AuthManager.require_role(role)`, `sign_steward_receipt(...)`, `verify_steward_receipt(...)`.
- [ ] Write failing RBAC, spoofing, fail-closed config, and receipt verification tests in `tests/unit/test_auth_rbac.py`, verify RED.
- [ ] Implement `AuthManager` and wire into `create_sidecar_app` + `DriftBridgeSidecar` signed steward receipts.
- [ ] Verify GREEN + `ruff`, commit.

### Task 3: Observability — Prometheus `/metrics` & W3C `traceparent`
- **Files:** Create `src/driftbridge/runtime/telemetry.py`, modify `src/driftbridge/core/provenance.py`, `src/driftbridge/runtime/sidecar.py`, `src/driftbridge/runtime/api.py`, create `tests/unit/test_observability.py`.
- **Interfaces:** `SidecarMetrics` (`record_observation`, `record_quarantine`, `record_repair`, `record_steward_action`, `render_prometheus`), `resolve_traceparent(header: str | None) -> str`.
- [ ] Write failing Prometheus exposition, label-escaping, and `traceparent` propagation tests in `tests/unit/test_observability.py`, verify RED.
- [ ] Implement `telemetry.py` and wire into `DriftBridgeSidecar` and `create_sidecar_app` (`GET /metrics` + `traceparent` header middleware/plumbing).
- [ ] Verify GREEN + `ruff`, commit.

### Task 4: Steward Governance Web Console (`GET /ui`), `GET /repairs/pending`, and CLI Flags
- **Files:** Create `src/driftbridge/runtime/steward_ui.py`, modify `src/driftbridge/runtime/api.py`, `src/driftbridge/runtime/__init__.py`, `src/driftbridge/cli.py`, create `tests/integration/test_steward_api_ui.py`.
- **Interfaces:** `render_steward_console_html() -> str`, `GET /ui`, `GET /repairs/pending`, `driftbridge sidecar serve --data-dir --auth-mode --proposer --anthropic-model`.
- [ ] Write failing ASGI integration tests for `/ui`, `/repairs/pending`, XSS escaping, and CLI factory options in `tests/integration/test_steward_api_ui.py`, verify RED.
- [ ] Implement `steward_ui.py`, wire endpoints in `api.py`, and upgrade `cli.py sidecar serve`.
- [ ] Verify GREEN + `ruff`, commit.

### Task 5: Live 3-Company Docker Compose Pilot & Restart Smoke Test
- **Files:** Modify `docker/supplier_app.py`, `docker/assembler_app.py`, `docker/docker-compose.yml`, create `docker/smoke_pilot.py`, create `tests/integration/test_docker_pilot_apps.py`.
- **Interfaces:** Dual-stream BaSyx AAS (`/aas/telemetry`) + Catena-X SAMM 2.2.0 (`/samm/telemetry`), drift modes (`shift_to_hour`, `boundary_shift`, `samm_version_bump`, `physical_outage`, `reset`), `assembler-scheduler` `/bootstrap`, `/tick`, `/samm/tick`, persistent `sidecar_data:/data`, RBAC env vars.
- [ ] Write offline ASGI integration tests in `tests/integration/test_docker_pilot_apps.py`, verify RED.
- [ ] Upgrade `docker/` apps + compose file + `docker/smoke_pilot.py`, verify offline tests GREEN.
- [ ] Build and boot the REAL 3-container `docker compose` stack, run `docker/smoke_pilot.py` live (including real `docker compose restart driftbridge-sidecar` mid-approval!), then tear down cleanly (`docker compose down -v`). Commit.

### Task 6: Final Audit, Version Bump (`0.3.0`), README & PR #3
- **Files:** Modify `pyproject.toml`, `src/driftbridge/__init__.py`, `README.md`.
- [ ] Audit full branch diff (`fd9801b..HEAD`), fix any Critical/Important issues via TDD, bump version to `0.3.0`, update `README.md`.
- [ ] Run fresh `ruff check src tests docker` + `pytest -v` + live `docker compose` pilot verification.
- [ ] Push `feat/driftbridge-v0.3-production-sidecar` and open PR #3 with `.url.json` bookmark.
