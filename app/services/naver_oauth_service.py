"""Naver OAuth authorization-code exchange without persisting provider tokens."""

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


NAVER_SERVICE_NAME = "naver_oauth"


def _configured_redirect_uri(request_redirect_uri: str | None) -> str:
    configured = config.NAVER_OAUTH_REDIRECT_URI
    if not config.NAVER_OAUTH_CLIENT_ID or not config.NAVER_OAUTH_CLIENT_SECRET or not configured:
        raise OAuthProviderError(
            "NAVER_CONFIGURATION_MISSING",
            "네이버 로그인 환경 설정이 완료되지 않았습니다.",
            status_code=503,
        )
    requested = (request_redirect_uri or configured).strip()
    if requested != configured:
        raise OAuthProviderError(
            "NAVER_REDIRECT_URI_MISMATCH",
            "네이버 로그인 callback URL이 서버 설정과 일치하지 않습니다.",
        )
    return configured


def _response_error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        return str(body.get("error") or body.get("resultcode") or body.get("code") or "") or None
    return None


def parse_naver_identity(payload: dict[str, Any]) -> OAuthIdentity:
    if str(payload.get("resultcode") or "") != "00":
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보를 확인하지 못했습니다.", status_code=502)
    profile = payload.get("response")
    if not isinstance(profile, dict):
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502)
    account_id = str(profile.get("id") or "").strip()
    if not account_id:
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 계정 식별자를 확인할 수 없습니다.", status_code=502)
    email = str(profile.get("email") or "").strip().lower()
    if not email:
        raise OAuthProviderError("NAVER_EMAIL_REQUIRED", "네이버 로그인에 필요한 이메일 동의가 필요합니다.")
    return OAuthIdentity(account_id=account_id, email=email)


async def exchange_naver_authorization_code(
    authorization_code: str,
    state: str,
    request_redirect_uri: str | None = None,
) -> OAuthIdentity:
    """Exchange a Naver authorization code for a validated local identity."""
    redirect_uri = _configured_redirect_uri(request_redirect_uri)
    token_params = {
        "grant_type": "authorization_code",
        "client_id": config.NAVER_OAUTH_CLIENT_ID,
        "client_secret": config.NAVER_OAUTH_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "code": authorization_code,
        "state": state,
    }
    started_at = log_external_request(
        NAVER_SERVICE_NAME,
        "GET",
        config.NAVER_OAUTH_TOKEN_URL,
        params={**token_params, "code": "***", "state": "***"},
        extra={"operation": "authorization_code_exchange"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.NAVER_OAUTH_TIMEOUT_SEC) as client:
            token_response = await client.get(config.NAVER_OAUTH_TOKEN_URL, params=token_params)
    except httpx.HTTPError as exc:
        log_external_exception(
            NAVER_SERVICE_NAME,
            "GET",
            config.NAVER_OAUTH_TOKEN_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "authorization_code_exchange"},
        )
        raise OAuthProviderError("NAVER_TOKEN_EXCHANGE_FAILED", "네이버 로그인 인증 처리에 실패했습니다.", status_code=502) from exc
    log_external_response(
        NAVER_SERVICE_NAME,
        "GET",
        config.NAVER_OAUTH_TOKEN_URL,
        status_code=token_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "authorization_code_exchange", "provider_error": _response_error_code(token_response)},
    )
    if token_response.is_error:
        raise OAuthProviderError("NAVER_TOKEN_EXCHANGE_FAILED", "네이버 인가 코드가 유효하지 않거나 만료되었습니다.")
    try:
        access_token = str(token_response.json().get("access_token") or "")
    except ValueError as exc:
        raise OAuthProviderError("NAVER_TOKEN_EXCHANGE_FAILED", "네이버 인증 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not access_token:
        raise OAuthProviderError("NAVER_TOKEN_EXCHANGE_FAILED", "네이버 인증 토큰을 받지 못했습니다.", status_code=502)

    return await get_naver_identity_from_access_token(access_token)


async def get_naver_identity_from_access_token(access_token: str) -> OAuthIdentity:
    """Validate a Naver native SDK access token through the profile API."""
    normalized_token = access_token.strip()
    if not normalized_token:
        raise OAuthProviderError("NAVER_ACCESS_TOKEN_INVALID", "네이버 access token이 올바르지 않습니다.")

    started_at = log_external_request(
        NAVER_SERVICE_NAME,
        "GET",
        config.NAVER_OAUTH_USER_INFO_URL,
        headers={"Authorization": "Bearer ***"},
        extra={"operation": "user_info_access_token"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.NAVER_OAUTH_TIMEOUT_SEC) as client:
            user_response = await client.get(
                config.NAVER_OAUTH_USER_INFO_URL,
                headers={"Authorization": f"Bearer {normalized_token}"},
            )
    except httpx.HTTPError as exc:
        log_external_exception(
            NAVER_SERVICE_NAME,
            "GET",
            config.NAVER_OAUTH_USER_INFO_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "user_info_access_token"},
        )
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보를 확인하지 못했습니다.", status_code=502) from exc
    log_external_response(
        NAVER_SERVICE_NAME,
        "GET",
        config.NAVER_OAUTH_USER_INFO_URL,
        status_code=user_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "user_info_access_token", "provider_error": _response_error_code(user_response)},
    )
    if user_response.is_error:
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보를 확인하지 못했습니다.", status_code=502)
    try:
        payload = user_response.json()
    except ValueError as exc:
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not isinstance(payload, dict):
        raise OAuthProviderError("NAVER_USER_INFO_FAILED", "네이버 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502)
    return parse_naver_identity(payload)
