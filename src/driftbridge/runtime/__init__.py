"""Unified DriftBridge sidecar runtime, SQLite WAL persistence, RBAC auth, telemetry, and Steward UI."""

from driftbridge.runtime.api import create_sidecar_app
from driftbridge.runtime.auth import (
    AuthManager,
    AuthRole,
    TokenConfig,
    TokenPrincipal,
    sign_steward_receipt,
    verify_steward_receipt,
)
from driftbridge.runtime.sidecar import DriftBridgeSidecar, TranslationResponse
from driftbridge.runtime.state_store import SidecarStateStore
from driftbridge.runtime.steward_ui import render_steward_console_html
from driftbridge.runtime.telemetry import SidecarMetrics, resolve_traceparent

__all__ = [
    "AuthManager",
    "AuthRole",
    "DriftBridgeSidecar",
    "SidecarMetrics",
    "SidecarStateStore",
    "TokenConfig",
    "TokenPrincipal",
    "TranslationResponse",
    "create_sidecar_app",
    "render_steward_console_html",
    "resolve_traceparent",
    "sign_steward_receipt",
    "verify_steward_receipt",
]
