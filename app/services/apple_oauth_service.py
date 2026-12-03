"""Apple native Sign in identity-token verification without storing provider tokens."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import jwt
from jwt.algorithms import RSAAlgorithm

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)
from app.services.social_oauth import OAuthIdentity, OAuthProviderError


APPLE_SERVICE_NAME = "apple_oauth"
_JWKS_CACHE_TTL_SEC = 60 * 60
_jwks_cache: tuple[float, list[dict[str, Any]]] | None = None


async def _get_apple_jwks(*, force_refresh: bool = False) -> list[dict[str, Any]]:
    global _jwks_cache
    now = time.monotonic()
    if not force_refresh and _jwks_cache and now - _jwks_cache[0] < _JWKS_CACHE_TTL_SEC:
        return _jwks_cache[1]

    started_at = log_external_request(
        APPLE_SERVICE_NAME,
        "GET",
        config.APPLE_OAUTH_JWKS_URL,
        extra={"operation": "jwks_fetch"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.APPLE_OAUTH_TIMEOUT_SEC) as client:
            response = await client.get(config.APPLE_OAUTH_JWKS_URL)
    except httpx.HTTPError as exc:
        log_external_exception(
            APPLE_SERVICE_NAME,
            "GET",
            config.APPLE_OAUTH_JWKS_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "jwks_fetch"},
        )
        raise OAuthProviderError("APPLE_JWKS_UNAVAILABLE", "Apple 공개키를 조회하지 못했습니다.", status_code=502) from exc
    log_external_response(
        APPLE_SERVICE_NAME,
        "GET",
        config.APPLE_OAUTH_JWKS_URL,
        status_code=response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "jwks_fetch"},
    )
    if response.is_error:
        raise OAuthProviderError("APPLE_JWKS_UNAVAILABLE", "Apple 공개키를 조회하지 못했습니다.", status_code=502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuthProviderError("APPLE_JWKS_UNAVAILABLE", "Apple 공개키 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    keys = payload.get("keys") if isinstance(payload, dict) else None
    if not isinstance(keys, list) or not all(isinstance(key, dict) for key in keys):
        raise OAuthProviderError("APPLE_JWKS_UNAVAILABLE", "Apple 공개키 응답 형식이 올바르지 않습니다.", status_code=502)
    _jwks_cache = (now, keys)
    return keys


def _validate_nonce(token_nonce: Any, request_nonce: str | None) -> None:
    if not request_nonce:
        return
    if not isinstance(token_nonce, str):
        raise OAuthProviderError("APPLE_NONCE_MISMATCH", "Apple 로그인 nonce를 검증하지 못했습니다.")
    normalized_nonce = request_nonce.strip()
    hashed_nonce = hashlib.sha256(normalized_nonce.encode("utf-8")).hexdigest()
    if not (
        hmac.compare_digest(token_nonce, normalized_nonce)
        or hmac.compare_digest(token_nonce, hashed_nonce)
    ):
        raise OAuthProviderError("APPLE_NONCE_MISMATCH", "Apple 로그인 nonce가 일치하지 않습니다.")


async def get_apple_identity_from_identity_token(
    identity_token: str,
    nonce: str | None = None,
) -> OAuthIdentity:
    """Validate an Apple identity token and return the immutable Apple subject."""
    if not config.APPLE_OAUTH_CLIENT_IDS:
        raise OAuthProviderError(
            "APPLE_CONFIGURATION_MISSING",
            "Apple 로그인 환경 설정이 완료되지 않았습니다.",
            status_code=503,
        )
    normalized_token = identity_token.strip()
    if not normalized_token:
        raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple identity token이 올바르지 않습니다.")
    try:
        header = jwt.get_unverified_header(normalized_token)
    except jwt.InvalidTokenError as exc:
        raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple identity token 형식이 올바르지 않습니다.") from exc
    key_id = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(key_id, str) or not key_id:
        raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple identity token 헤더가 올바르지 않습니다.")

    jwks = await _get_apple_jwks()
    jwk = next((item for item in jwks if item.get("kid") == key_id and item.get("kty") == "RSA"), None)
    if not jwk:
        # Apple may rotate keys between cached requests. Retry once with a
        # fresh JWKS document before rejecting the token.
        jwks = await _get_apple_jwks(force_refresh=True)
        jwk = next((item for item in jwks if item.get("kid") == key_id and item.get("kty") == "RSA"), None)
        if not jwk:
            raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple identity token 서명키를 확인할 수 없습니다.")
    try:
        signing_key = RSAAlgorithm.from_jwk(json.dumps(jwk))
        payload = jwt.decode(
            normalized_token,
            signing_key,
            algorithms=["RS256"],
            audience=list(config.APPLE_OAUTH_CLIENT_IDS),
            issuer=config.APPLE_OAUTH_ISSUER,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple identity token 검증에 실패했습니다.") from exc

    _validate_nonce(payload.get("nonce"), nonce)
    account_id = str(payload.get("sub") or "").strip()
    if not account_id:
        raise OAuthProviderError("APPLE_IDENTITY_TOKEN_INVALID", "Apple 계정 식별자를 확인할 수 없습니다.")
    email = str(payload.get("email") or "").strip().lower()
    email_verified = payload.get("email_verified")
    if email and str(email_verified).lower() not in {"true", "1"}:
        raise OAuthProviderError("APPLE_EMAIL_NOT_VERIFIED", "Apple 이메일 인증 상태를 확인할 수 없습니다.")
    return OAuthIdentity(account_id=account_id, email=email or None)
