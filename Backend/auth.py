"""API-key authentication. Every route except /health requires a valid key.

Keys come from env vars as comma-separated "user_id:api_key" pairs:
    USER_API_KEYS="alice:key-a,bob:key-b"     -> may call /chat
    ADMIN_API_KEYS="admin:key-admin"          -> may call /chat and /admin/*
Send the key as `Authorization: Bearer <key>` or `X-API-Key: <key>`.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from config import get_settings


@dataclass(frozen=True)
class Principal:
    user_id: str
    is_admin: bool


def parse_keys(raw: str) -> dict[str, str]:
    """'alice:k1,bob:k2' -> {'k1': 'alice', 'k2': 'bob'}. Malformed or blank entries are ignored."""
    keys: dict[str, str] = {}
    for entry in raw.split(","):
        user, sep, key = entry.strip().partition(":")
        if sep and user.strip() and key.strip():
            keys[key.strip()] = user.strip()
    return keys


def _match(presented: str, keys: dict[str, str]) -> str | None:
    found = None
    for key, user in keys.items():
        # Compare against every key in constant time; don't stop early.
        if hmac.compare_digest(presented.encode(), key.encode()):
            found = user
    return found


def _extract_key(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    api_key = request.headers.get("x-api-key", "").strip()
    return api_key or None


def authenticate(request: Request) -> Principal:
    settings = get_settings()
    presented = _extract_key(request)
    if not presented:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing API key",
                            headers={"WWW-Authenticate": "Bearer"})
    admin = _match(presented, parse_keys(settings.admin_api_keys))
    if admin:
        return Principal(admin, True)
    user = _match(presented, parse_keys(settings.user_api_keys))
    if user:
        return Principal(user, False)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key",
                        headers={"WWW-Authenticate": "Bearer"})


def require_user(principal: Principal = Depends(authenticate)) -> Principal:
    return principal


def require_admin(principal: Principal = Depends(authenticate)) -> Principal:
    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return principal
