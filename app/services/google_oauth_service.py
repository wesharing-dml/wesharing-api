"""Google OAuth authorization-code exchange without persisting provider tokens."""

from __future__ import annotations

from typing import Any

import httpx

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)
from app.services.social_oauth import OAuthIdentity, OAuthProviderError


GOOGLE_SERVICE_NAME = "google_oauth"


def _configured_redirect_uri(request_redirect_uri: str | None) -> str:
    configured = config.GOOGLE_OAUTH_REDIRECT_URI
    if not config.GOOGLE_OAUTH_CLIENT_ID or not configured:
        raise OAuthProviderError(
            "GOOGLE_CONFIGURATION_MISSING",
            "Google 로그인 환경 설정이 완료되지 않았습니다.",
            status_code=503,
        )
    requested = (request_redirect_uri or configured).strip()
    if requested != configured:
        raise OAuthProviderError(
            "GOOGLE_REDIRECT_URI_MISMATCH",
            "Google 로그인 redirect URI가 서버 설정과 일치하지 않습니다.",
        )
    return configured


def _response_error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        return str(body.get("error") or body.get("error_description") or body.get("code") or "") or None
    return None


def parse_google_identity(payload: dict[str, Any]) -> OAuthIdentity:
    account_id = str(payload.get("sub") or "").strip()
    if not account_id:
        raise OAuthProviderError("GOOGLE_USER_INFO_FAILED", "Google 계정 식별자를 확인할 수 없습니다.", status_code=502)
    email = str(payload.get("email") or "").strip().lower()
    if not email or payload.get("email_verified") is not True:
        raise OAuthProviderError("GOOGLE_EMAIL_REQUIRED", "Google에서 검증된 이메일 동의가 필요합니다.")
    return OAuthIdentity(account_id=account_id, email=email)


async def exchange_google_authorization_code(
    authorization_code: str,
    request_redirect_uri: str | None = None,
    code_verifier: str | None = None,
) -> OAuthIdentity:
    """Exchange a Google authorization code for a validated local identity."""
    redirect_uri = _configured_redirect_uri(request_redirect_uri)
    token_payload = {
        "code": authorization_code,
        "client_id": config.GOOGLE_OAUTH_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    if config.GOOGLE_OAUTH_CLIENT_SECRET:
        token_payload["client_secret"] = config.GOOGLE_OAUTH_CLIENT_SECRET
    if code_verifier:
        token_payload["code_verifier"] = code_verifier
    started_at = log_external_request(
        GOOGLE_SERVICE_NAME,
        "POST",
        config.GOOGLE_OAUTH_TOKEN_URL,
        payload={**token_payload, "code": "***", "code_verifier": "***" if code_verifier else None},
        extra={"operation": "authorization_code_exchange", "pkce": bool(code_verifier)},
    )
    try:
        async with httpx.AsyncClient(timeout=config.GOOGLE_OAUTH_TIMEOUT_SEC) as client:
            token_response = await client.post(
                config.GOOGLE_OAUTH_TOKEN_URL,
                data=token_payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except httpx.HTTPError as exc:
        log_external_exception(
            GOOGLE_SERVICE_NAME,
            "POST",
            config.GOOGLE_OAUTH_TOKEN_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "authorization_code_exchange"},
        )
        raise OAuthProviderError("GOOGLE_TOKEN_EXCHANGE_FAILED", "Google 로그인 인증 처리에 실패했습니다.", status_code=502) from exc
    log_external_response(
        GOOGLE_SERVICE_NAME,
        "POST",
        config.GOOGLE_OAUTH_TOKEN_URL,
        status_code=token_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "authorization_code_exchange", "provider_error": _response_error_code(token_response)},
    )
    if token_response.is_error:
        raise OAuthProviderError("GOOGLE_TOKEN_EXCHANGE_FAILED", "Google 인가 코드가 유효하지 않거나 만료되었습니다.")
    try:
        access_token = str(token_response.json().get("access_token") or "")
    except ValueError as exc:
        raise OAuthProviderError("GOOGLE_TOKEN_EXCHANGE_FAILED", "Google 인증 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not access_token:
        raise OAuthProviderError("GOOGLE_TOKEN_EXCHANGE_FAILED", "Google 인증 토큰을 받지 못했습니다.", status_code=502)

    return await get_google_identity_from_access_token(access_token)


async def get_google_identity_from_access_token(access_token: str) -> OAuthIdentity:
    """Validate a Google native SDK access token through the OIDC user-info API."""
    normalized_token = access_token.strip()
    if not normalized_token:
        raise OAuthProviderError("GOOGLE_ACCESS_TOKEN_INVALID", "Google access token이 올바르지 않습니다.")

    started_at = log_external_request(
        GOOGLE_SERVICE_NAME,
        "GET",
        config.GOOGLE_OAUTH_USER_INFO_URL,
        headers={"Authorization": "Bearer ***"},
        extra={"operation": "user_info_access_token"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.GOOGLE_OAUTH_TIMEOUT_SEC) as client:
            user_response = await client.get(
                config.GOOGLE_OAUTH_USER_INFO_URL,
                headers={"Authorization": f"Bearer {normalized_token}"},
            )
    except httpx.HTTPError as exc:
        log_external_exception(
            GOOGLE_SERVICE_NAME,
            "GET",
            config.GOOGLE_OAUTH_USER_INFO_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "user_info_access_token"},
        )
        raise OAuthProviderError("GOOGLE_USER_INFO_FAILED", "Google 사용자 정보를 확인하지 못했습니다.", status_code=502) from exc
    log_external_response(
        GOOGLE_SERVICE_NAME,
        "GET",
        config.GOOGLE_OAUTH_USER_INFO_URL,
        status_code=user_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "user_info_access_token", "provider_error": _response_error_code(user_response)},
    )
    if user_response.is_error:
        raise OAuthProviderError("GOOGLE_USER_INFO_FAILED", "Google 사용자 정보를 확인하지 못했습니다.", status_code=502)
    try:
        payload = user_response.json()
    except ValueError as exc:
        raise OAuthProviderError("GOOGLE_USER_INFO_FAILED", "Google 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not isinstance(payload, dict):
        raise OAuthProviderError("GOOGLE_USER_INFO_FAILED", "Google 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502)
    return parse_google_identity(payload)
