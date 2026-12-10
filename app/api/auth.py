"""Authentication and authorisation from backend configuration only.

Identity and role come from the bearer token, mapped through server-side settings. Nothing in a
request body, query string or other header can set or change the role or actor name. Fails closed:
unset tokens authenticate nobody, and identical tokens refuse to start (they would collapse the
analyst/reviewer separation of duties).
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Depends, Request

from app.api.errors import ApiError
from app.config import Settings

ANALYST, REVIEWER = "analyst", "reviewer"


@dataclass(frozen=True)
class Identity:
    role: str
    actor: str


def validate_token_config(settings: Settings) -> None:
    a, r = settings.analyst_token, settings.reviewer_token
    if a and r and hmac.compare_digest(a.encode(), r.encode()):
        raise RuntimeError("ANALYST_TOKEN and REVIEWER_TOKEN must differ (separation of duties)")


def _match(presented: str, configured: str) -> bool:
    # constant-time comparison; an unset (empty) token never matches
    return bool(configured) and hmac.compare_digest(presented.encode(), configured.encode())


def authenticate(request: Request) -> Identity:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "unauthenticated", "missing or malformed Authorization: Bearer token")
    s: Settings = request.app.state.settings
    token = token.strip()
    if _match(token, s.analyst_token):
        return Identity(ANALYST, "analyst")
    if _match(token, s.reviewer_token):
        return Identity(REVIEWER, "reviewer")
    raise ApiError(401, "unauthenticated", "invalid token")


def require(*roles: str):
    def dep(identity: Identity = Depends(authenticate)) -> Identity:
        if identity.role not in roles:
            raise ApiError(403, "forbidden", f"role '{identity.role}' may not perform this action",
                           {"required_roles": list(roles)})
        return identity
    return dep
