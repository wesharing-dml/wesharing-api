"""JWT validation and credential-free authentication diagnostics."""

import json
import logging
import math
import time
from contextvars import ContextVar
from uuid import UUID

import jwt
from fastapi import HTTPException

logger = logging.getLogger(__name__)
auth_trace: ContextVar[dict | None] = ContextVar("auth_trace", default=None)


def diagnostic_id(value: str | None) -> str | None:
    try:
        return str(UUID(value)) if value and len(value) <= 36 else None
    except (ValueError, AttributeError):
        return None


def log_auth_event(event: str, *, user_id=None, code=None, token_kind=None, expires_at=None, reason=None):
    context = auth_trace.get()
    if context is not None and type(user_id) is int and user_id > 0:
        context["user_id"] = user_id
    payload = {"event": event, **(context or {})}
    for key, value in {"user_id": user_id, "code": code, "token_kind": token_kind, "expires_at": expires_at, "reason": reason}.items():
        if value is not None:
            payload[key] = value
    logger.info("AUTH_TRACE %s", json.dumps(payload, separators=(",", ":")))


def auth_error(code: str, reason: str, *, user_id=None) -> HTTPException:
    messages = {"AUTH_REQUIRED": "Authorization header missing or invalid", "TOKEN_EXPIRED": "Token has expired", "INVALID_TOKEN": "Invalid token"}
    error = HTTPException(401, detail={"code": code, "content": messages[code]})
    error.auth_reason = reason
    error.verified_user_id = user_id
    return error


def decode_session_token(token: str, key: str, *, token_kind: str = "access") -> dict:
    """Validate signatures before extracting even diagnostic account identifiers.

    Legacy access JWTs without auth_type remain accepted. Refresh JWTs must have
    explicit type and issuance time. Expired claims never authorize a request.
    """
    try:
        payload = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            audience="PTC",
            issuer="PTC",
            options={"verify_exp": False, "require": ["exp", "user_id"] + (["iat"] if token_kind == "refresh" else [])},
        )
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError) as exc:
        reason = "INVALID_SIGNATURE" if isinstance(exc, jwt.InvalidSignatureError) else "INVALID_CLAIMS"
        raise auth_error("INVALID_TOKEN", reason) from None
    user_id = payload.get("user_id")
    if type(user_id) is not int or user_id <= 0:
        raise auth_error("INVALID_TOKEN", "INVALID_SUBJECT")
    if payload.get("auth_type", "access") != token_kind:
        raise auth_error("INVALID_TOKEN", "INVALID_TOKEN_TYPE")
    expiration = payload["exp"]
    if type(expiration) not in (int, float) or not math.isfinite(expiration) or expiration > 253402300799:
        raise auth_error("INVALID_TOKEN", "INVALID_EXPIRATION")
    if token_kind == "refresh" and type(payload["iat"]) not in (int, float):
        raise auth_error("INVALID_TOKEN", "INVALID_ISSUED_AT")
    if expiration <= time.time():
        raise auth_error("TOKEN_EXPIRED", "EXPIRED", user_id=user_id)
    return payload


def decode_access_header(authorization: str | None, key: str) -> dict:
    if not isinstance(authorization, str) or not authorization.strip():
        raise auth_error("AUTH_REQUIRED", "HEADER_MISSING")
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise auth_error("AUTH_REQUIRED", "HEADER_INVALID")
    return decode_session_token(parts[1], key)
