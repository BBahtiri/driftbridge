"""Role-based API authentication (RBAC) and HMAC steward governance receipts for DriftBridge v0.3."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Callable, Mapping
from enum import StrEnum

from fastapi import HTTPException, Request
from pydantic import BaseModel


class AuthRole(StrEnum):
    """Role hierarchy for DriftBridge sidecar HTTP governance endpoints."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    STEWARD = "steward"
    ADMIN = "admin"


_ROLE_GRANTS: dict[AuthRole, set[AuthRole]] = {
    AuthRole.VIEWER: {AuthRole.VIEWER},
    AuthRole.OPERATOR: {AuthRole.VIEWER, AuthRole.OPERATOR},
    AuthRole.STEWARD: {AuthRole.VIEWER, AuthRole.STEWARD},
    AuthRole.ADMIN: {AuthRole.VIEWER, AuthRole.OPERATOR, AuthRole.STEWARD, AuthRole.ADMIN},
}


class TokenConfig:
    """Configured API token bound to a principal identity and role (secret redacted in repr)."""

    def __init__(self, *, role: AuthRole, principal: str, token: str) -> None:
        if not principal or not principal.strip():
            raise ValueError("Token principal must be non-empty.")
        if not token or not token.strip():
            raise ValueError("API token secret must be non-empty.")
        self.role = role
        self.principal = principal.strip()
        self._token = token.strip()

    @property
    def token(self) -> str:
        return self._token

    def __repr__(self) -> str:
        return f"TokenConfig(role={self.role.value!r}, principal={self.principal!r}, token='***')"


class TokenPrincipal(BaseModel):
    """Verified caller identity attached to authenticated FastAPI requests."""

    principal: str
    role: AuthRole


def _parse_tokens_spec(raw: str) -> list[TokenConfig]:
    """Parse DRIFTBRIDGE_API_TOKENS from either JSON array or comma-separated `role:principal:secret`."""
    cleaned = raw.strip()
    if not cleaned:
        return []

    if cleaned.startswith("["):
        items = json.loads(cleaned)
        if not isinstance(items, list):
            raise ValueError("JSON DRIFTBRIDGE_API_TOKENS must be a list of token objects.")
        configs: list[TokenConfig] = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Each DRIFTBRIDGE_API_TOKENS JSON entry must be an object.")
            configs.append(
                TokenConfig(
                    role=AuthRole(str(item["role"]).strip().lower()),
                    principal=str(item["principal"]),
                    token=str(item["token"]),
                )
            )
        return configs

    configs = []
    for chunk in cleaned.split(","):
        entry = chunk.strip()
        if not entry:
            continue
        parts = entry.split(":", 2)
        if len(parts) != 3:
            raise ValueError(
                "Each DRIFTBRIDGE_API_TOKENS entry must follow 'role:principal:secret' format."
            )
        role_str, principal, secret = parts
        configs.append(
            TokenConfig(
                role=AuthRole(role_str.strip().lower()),
                principal=principal,
                token=secret,
            )
        )
    return configs


class AuthManager:
    """Constant-time RBAC authenticator for DriftBridgeSidecar HTTP endpoints (off by default)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        tokens: list[TokenConfig] | None = None,
    ) -> None:
        self.enabled = enabled
        self._tokens: list[TokenConfig] = list(tokens or [])
        if self.enabled and not self._tokens:
            raise ValueError(
                "DRIFTBRIDGE_AUTH_MODE=required requires at least one configured API token "
                "in DRIFTBRIDGE_API_TOKENS."
            )

    def __repr__(self) -> str:
        return f"AuthManager(enabled={self.enabled!r}, token_count={len(self._tokens)})"

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        auth_mode_override: str | None = None,
    ) -> AuthManager:
        source = os.environ if env is None else env
        mode_raw = (
            auth_mode_override
            if auth_mode_override is not None
            else source.get("DRIFTBRIDGE_AUTH_MODE", "")
        )
        mode = mode_raw.strip().lower()
        tokens = _parse_tokens_spec(source.get("DRIFTBRIDGE_API_TOKENS", ""))

        if mode in ("", "disabled", "off", "false"):
            # Explicit override "disabled" keeps auth off; otherwise tokens activate auth cleanly.
            if auth_mode_override is not None and mode in ("disabled", "off", "false"):
                return cls(enabled=False, tokens=[])
            if mode == "" and tokens:
                return cls(enabled=True, tokens=tokens)
            return cls(enabled=False, tokens=[])

        if mode in ("required", "enabled", "on", "true"):
            return cls(enabled=True, tokens=tokens)

        raise ValueError(
            f"Invalid DRIFTBRIDGE_AUTH_MODE={mode_raw!r}. Use 'disabled' or 'required'."
        )

    def authenticate_token(self, raw_token: str | None) -> TokenPrincipal | None:
        if not raw_token:
            return None
        candidate = raw_token.strip()
        if not candidate:
            return None
        matched: TokenPrincipal | None = None
        # Constant-time scan over every configured token
        for cfg in self._tokens:
            if hmac.compare_digest(candidate, cfg.token):
                matched = TokenPrincipal(principal=cfg.principal, role=cfg.role)
        return matched

    def authenticate_request(self, request: Request) -> TokenPrincipal | None:
        auth_header = request.headers.get("authorization", "").strip()
        if auth_header.lower().startswith("bearer "):
            bearer = auth_header[7:].strip()
            principal = self.authenticate_token(bearer)
            if principal is not None:
                return principal
        api_key = request.headers.get("x-api-key", "").strip()
        if api_key:
            return self.authenticate_token(api_key)
        return None

    def enforce(self, request: Request, required: AuthRole) -> TokenPrincipal | None:
        """Enforce `required` role on `request` when auth is enabled; return verified principal or None."""
        if not self.enabled:
            return None
        principal = self.authenticate_request(request)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid API token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if required not in _ROLE_GRANTS[principal.role]:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Principal {principal.principal!r} with role {principal.role.value!r} "
                    f"lacks required {required.value!r} permission."
                ),
            )
        return principal

    def require_role(self, required: AuthRole) -> Callable[[Request], TokenPrincipal | None]:
        """Return a FastAPI dependency enforcing `required` role when auth is enabled."""

        def _dependency(request: Request) -> TokenPrincipal | None:
            return self.enforce(request, required)

        return _dependency


def _canonical_steward_payload(
    *,
    mapping_id: str,
    version: int,
    action: str,
    steward: str,
) -> bytes:
    payload = {
        "action": action.strip().upper(),
        "mapping_id": mapping_id,
        "steward": steward,
        "version": int(version),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_steward_receipt(
    *,
    mapping_id: str,
    version: int,
    action: str,
    steward: str,
    signing_secret: str,
) -> str:
    """Create a tamper-evident HMAC-SHA256 receipt binding a steward governance decision."""
    return hmac.new(
        signing_secret.encode("utf-8"),
        _canonical_steward_payload(
            mapping_id=mapping_id,
            version=version,
            action=action,
            steward=steward,
        ),
        hashlib.sha256,
    ).hexdigest()


def verify_steward_receipt(
    *,
    receipt: str,
    mapping_id: str,
    version: int,
    action: str,
    steward: str,
    signing_secret: str,
) -> bool:
    """Verify a steward governance HMAC-SHA256 receipt in constant time."""
    expected = sign_steward_receipt(
        mapping_id=mapping_id,
        version=version,
        action=action,
        steward=steward,
        signing_secret=signing_secret,
    )
    return hmac.compare_digest(receipt, expected)
