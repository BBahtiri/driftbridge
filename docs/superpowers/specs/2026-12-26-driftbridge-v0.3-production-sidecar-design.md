# DriftBridge v0.3 — Production Sidecar & Governed Steward Pilot Design

**Date:** 2026-12-26  
**Branch:** `feat/driftbridge-v0.3-production-sidecar`  
**Status:** Approved by user

## 1. Intent & Why

Take DriftBridge from an in-memory research sidecar to a crash-safe, auditable, observable production sidecar with interactive human steward governance and a live multi-company Docker Compose pilot (covering both BaSyx AAS v3.1.2 and Catena-X SAMM 2.2.0 streams, including a live sidecar restart mid-approval).

## 2. Goals, Non-Goals & Anti-Goals

- **Goals:**
  1. Crash-safe disk persistence (`--data-dir`) for Oxigraph RDF 1.2 mappings, pending steward repair tickets, PROV-O provenance history, detector baseline snapshots, and post-drift observations across sidecar restarts.
  2. Role-based API authentication (`viewer`, `operator`, `steward`, `admin`), **disabled by default** for bare `driftbridge sidecar serve` and enabled via `DRIFTBRIDGE_AUTH_MODE=required` or configured API tokens (enabled in Docker Compose pilot). Audited steward identity is derived strictly from the verified token and recorded with an HMAC-SHA256 approval receipt.
  3. Zero-dependency Prometheus `/metrics` exposition and W3C `traceparent` propagation into `EcosystemEnvelope.traceparent` and HTTP response headers.
  4. Zero-build-step interactive **Steward Governance Console** served at `GET /ui` backed by `GET /repairs/pending`, `/repairs/{id}/approve`, `/repairs/{id}/reject`, `/provenance/{id}`, and `/metrics`.
  5. Live 3-company Docker Compose pilot (`supplier-aas`, `driftbridge-sidecar`, `assembler-scheduler`) verifying AAS + Catena-X SAMM telemetry, physical-outage negative control, auto-repair, human-steward escalation, live sidecar container restart persistence, RBAC enforcement, `/ui`, and `/metrics`.
- **Non-Goals:** Multi-node horizontal Raft clustering, external PostgreSQL/OAuth2 IdP deployments, or Node/React frontend build toolchains.
- **Anti-Goals:** Breaking zero-config local dev/testing (auth MUST default to `disabled` when unconfigured), leaking secrets in logs/reprs/errors, trusting body-supplied `steward` identity when auth is enabled, or silently falling back to open access when `DRIFTBRIDGE_AUTH_MODE=required` has zero tokens.

## 3. Approaches Considered

1. **Selected — Self-contained Sidecar (`--data-dir`: Oxigraph RocksDB + SQLite WAL, embedded FastAPI `/ui`, stdlib Prometheus/traceparent):** Single Python container, one mounted volume, zero external DB or Node build chain, atomic crash-safe recovery for relational/JSON runtime state alongside Oxigraph RDF 1.2 graphs.
2. **External Infra Stack (Postgres + React container + OTel Collector):** Heavy multi-container operational burden premature before external partner deployment.
3. **Pure RDF/Oxigraph-Only Persistence:** Awkward and fragile for serializing full Pydantic `RepairDecision` blobs, baseline windows, and steward receipts as RDF quads.

## 4. Key Contracts & Defaults

- **Persistence Layout (`<data-dir>`):**
  - `<data-dir>/oxigraph/` → `OxigraphMappingRegistry(store_path=...)`
  - `<data-dir>/state.db` → SQLite WAL (`pending_repairs`, `provenance_events`, `detector_baselines`, `recent_observations`)
- **Auth Defaults:**
  - `DRIFTBRIDGE_AUTH_MODE` defaults to `"disabled"` unless explicitly set to `"required"` or tokens are provided via `DRIFTBRIDGE_API_TOKENS`.
  - Token format: comma-separated `role:principal:secret` entries (or JSON array of `{role, principal, token}`).
  - Constant-time comparison via `hmac.compare_digest`.
  - When `DRIFTBRIDGE_AUTH_MODE=required` and no tokens are configured, startup raises `ValueError` (fail closed).
- **Observability:**
  - `GET /metrics` returns `text/plain; version=0.0.4; charset=utf-8`.
  - Incoming W3C `traceparent` (`00-<32hex>-<16hex>-<2hex>`) is validated, propagated into `EcosystemEnvelope.traceparent`, and returned on response `traceparent` header; invalid/missing headers generate a fresh W3C `traceparent`.
- **Steward UI (`GET /ui`):**
  - Self-contained HTML/CSS/JS with zero external CDN requests and strict XSS-safe DOM rendering (`textContent` / escaping).
