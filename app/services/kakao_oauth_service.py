"""Kakao OAuth authorization-code exchange without persisting provider tokens."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

import httpx

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)


KAKAO_SERVICE_NAME = "kakao_oauth"
logger = logging.getLogger(__name__)


class KakaoOAuthError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class KakaoOAuthIdentity:
    account_id: str
    email: str


def _configured_redirect_uri(request_redirect_uri: str | None) -> str:
    configured = config.KAKAO_OAUTH_REDIRECT_URI
    if not config.KAKAO_OAUTH_REST_API_KEY or not configured:
        raise KakaoOAuthError(
            "KAKAO_CONFIGURATION_MISSING",
            "카카오 로그인 환경 설정이 완료되지 않았습니다.",
            status_code=503,
        )

    requested = (request_redirect_uri or configured).strip()
    if requested != configured:
        raise KakaoOAuthError(
            "KAKAO_REDIRECT_URI_MISMATCH",
            "카카오 로그인 redirect URI가 서버 설정과 일치하지 않습니다.",
        )
    return configured


def _response_error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        return str(body.get("error") or body.get("code") or "") or None
    return None


def parse_kakao_identity(payload: dict[str, Any]) -> KakaoOAuthIdentity:
    """Validate only the identity values needed for the local account link."""
    account_id = str(payload.get("id") or "").strip()
    if not account_id:
        raise KakaoOAuthError("KAKAO_ACCOUNT_ID_MISSING", "카카오 계정 식별자를 확인할 수 없습니다.", status_code=502)

    kakao_account = payload.get("kakao_account")
    if not isinstance(kakao_account, dict):
        raise KakaoOAuthError(
            "KAKAO_EMAIL_REQUIRED",
            "카카오 로그인에 필요한 이메일 동의 정보를 확인할 수 없습니다.",
        )

    email = str(kakao_account.get("email") or "").strip().lower()
    if not email:
        raise KakaoOAuthError(
            "KAKAO_EMAIL_REQUIRED",
            "카카오 로그인에 필요한 이메일 동의가 필요합니다.",
        )
    if kakao_account.get("is_email_valid") is False or kakao_account.get("is_email_verified") is False:
        raise KakaoOAuthError(
            "KAKAO_EMAIL_REQUIRED",
            "카카오에서 검증된 이메일 정보가 필요합니다.",
        )

    # Keep provider PII out of logs while preserving enough diagnostics to
    # distinguish an SDK/account-consent issue from a local account link.
    logger.info("카카오 사용자 정보 확인 email_domain=%s", email.rpartition("@")[2])
    return KakaoOAuthIdentity(account_id=account_id, email=email)


async def exchange_kakao_authorization_code(
    authorization_code: str,
    request_redirect_uri: str | None = None,
) -> KakaoOAuthIdentity:
    """Exchange an authorization code and return the Kakao account identity.

    Provider access/refresh tokens live only inside this function. They are not
    persisted, returned to the client, or written to logs.
    """
    redirect_uri = _configured_redirect_uri(request_redirect_uri)
    token_payload: dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": config.KAKAO_OAUTH_REST_API_KEY,
        "redirect_uri": redirect_uri,
        "code": authorization_code,
    }
    if config.KAKAO_OAUTH_CLIENT_SECRET:
        token_payload["client_secret"] = config.KAKAO_OAUTH_CLIENT_SECRET
    logged_token_payload = {**token_payload, "code": "***"}

    started_at = log_external_request(
        KAKAO_SERVICE_NAME,
        "POST",
        config.KAKAO_OAUTH_TOKEN_URL,
        payload=logged_token_payload,
        extra={"operation": "authorization_code_exchange"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.KAKAO_OAUTH_TIMEOUT_SEC) as client:
            token_response = await client.post(
                config.KAKAO_OAUTH_TOKEN_URL,
                data=token_payload,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
            )
    except httpx.HTTPError as exc:
        log_external_exception(
            KAKAO_SERVICE_NAME,
            "POST",
            config.KAKAO_OAUTH_TOKEN_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "authorization_code_exchange"},
        )
        raise KakaoOAuthError("KAKAO_TOKEN_EXCHANGE_FAILED", "카카오 로그인 인증 처리에 실패했습니다.", status_code=502) from exc

    log_external_response(
        KAKAO_SERVICE_NAME,
        "POST",
        config.KAKAO_OAUTH_TOKEN_URL,
        status_code=token_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "authorization_code_exchange", "provider_error": _response_error_code(token_response)},
    )
    if token_response.is_error:
        raise KakaoOAuthError("KAKAO_TOKEN_EXCHANGE_FAILED", "카카오 인가 코드가 유효하지 않거나 만료되었습니다.")

    try:
        access_token = str(token_response.json().get("access_token") or "")
    except ValueError as exc:
        raise KakaoOAuthError("KAKAO_TOKEN_EXCHANGE_FAILED", "카카오 인증 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not access_token:
        raise KakaoOAuthError("KAKAO_TOKEN_EXCHANGE_FAILED", "카카오 인증 토큰을 받지 못했습니다.", status_code=502)

    return await get_kakao_identity_from_access_token(access_token)


async def get_kakao_identity_from_access_token(access_token: str) -> KakaoOAuthIdentity:
    """Validate a native Kakao SDK access token through Kakao user-info API."""
    normalized_token = access_token.strip()
    if not normalized_token:
        raise KakaoOAuthError("KAKAO_ACCESS_TOKEN_INVALID", "카카오 access token이 올바르지 않습니다.")

    started_at = log_external_request(
        KAKAO_SERVICE_NAME,
        "GET",
        config.KAKAO_OAUTH_USER_INFO_URL,
        headers={"Authorization": "Bearer ***"},
        extra={"operation": "user_info"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.KAKAO_OAUTH_TIMEOUT_SEC) as client:
            user_response = await client.get(
                config.KAKAO_OAUTH_USER_INFO_URL,
                headers={"Authorization": f"Bearer {normalized_token}"},
            )
    except httpx.HTTPError as exc:
        log_external_exception(
            KAKAO_SERVICE_NAME,
            "GET",
            config.KAKAO_OAUTH_USER_INFO_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "user_info"},
        )
        raise KakaoOAuthError("KAKAO_USER_INFO_FAILED", "카카오 사용자 정보를 확인하지 못했습니다.", status_code=502) from exc

    log_external_response(
        KAKAO_SERVICE_NAME,
        "GET",
        config.KAKAO_OAUTH_USER_INFO_URL,
        status_code=user_response.status_code,
        elapsed_ms=elapsed_ms_since(started_at),
        extra={"operation": "user_info", "provider_error": _response_error_code(user_response)},
    )
    if user_response.is_error:
        raise KakaoOAuthError("KAKAO_USER_INFO_FAILED", "카카오 사용자 정보를 확인하지 못했습니다.", status_code=502)

    try:
        user_payload = user_response.json()
    except ValueError as exc:
        raise KakaoOAuthError("KAKAO_USER_INFO_FAILED", "카카오 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502) from exc
    if not isinstance(user_payload, dict):
        raise KakaoOAuthError("KAKAO_USER_INFO_FAILED", "카카오 사용자 정보 응답 형식이 올바르지 않습니다.", status_code=502)
    return parse_kakao_identity(user_payload)
