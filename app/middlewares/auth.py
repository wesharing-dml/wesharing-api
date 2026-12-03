from fastapi import Request, HTTPException
import logging
import time
from uuid import uuid4
from typing import Optional
from starlette.middleware.base import BaseHTTPMiddleware

from ..config.base_config import config
from ..schemas.chats import DIDVerificationResponse
from ..services.did_auth_service import verify_did_token_with_authledger
from ..services.auth_session_service import auth_trace, decode_access_header, diagnostic_id, log_auth_event

logger = logging.getLogger(__name__)

JWT_SECRET_KEY = config.JWT_SECRET_KEY


def _is_development_logging_enabled() -> bool:
    env = (getattr(config, "ENVIRONMENT", "") or "").strip().lower()
    profile = (getattr(config, "ENV_PROFILE", "") or "").strip().lower()
    return env in {"local", "dev", "develop", "development"} or profile in {"local", "dev", "develop", "development"}


def _mask_authorization_header(authorization: Optional[str]) -> str:
    if not authorization:
        return ""
    return "***"


class AuthMiddleware(BaseHTTPMiddleware):
    """JWT 토큰과 DID 토큰을 모두 검증하고 사용자 정보를 request에 저장하는 미들웨어"""

    def __init__(self, app):
        super().__init__(app)
        self.exempt_paths = [
            "/docs",
            "/openapi.json",
            "/redoc",
            "/.well-known",
            "/entry/check-in",
            "/open",
            "/health",
            "/users/signup",
            "/users/signin",
            "/users/validate_code",
            "/users/validate_signin_code",
            "/api/users/signup",
            "/api/users/signin",
            "/api/users/validate_code",
            "/api/users/validate_signin_code",
            "/users/oauth/kakao",
            "/api/users/oauth/kakao",
            "/users/oauth/naver",
            "/api/users/oauth/naver",
            "/users/oauth/google",
            "/api/users/oauth/google",
            "/users/oauth/apple",
            "/api/users/oauth/apple",
            "/api/users/token/refresh",
        ]

    async def dispatch(self, request: Request, call_next):
        started = time.perf_counter()
        request_id = getattr(request.state, "request_id", None) or str(uuid4())
        authorization = request.headers.get("Authorization")
        context = {"request_id": request_id, "client_trace_id": diagnostic_id(request.headers.get("X-Client-Trace-ID")),
                   "method": request.method, "authorization_present": bool(authorization), "auth_state": "NOT_CHECKED"}
        token = auth_trace.set(context)
        request.state.request_id = request_id
        response = None
        try:
            if not any(request.url.path.startswith(path) for path in self.exempt_paths):
                jwt_user_data = self._extract_user_from_jwt_token(authorization)
                request.state.user = jwt_user_data
                request.state.did_data = await self._verify_did_token(request.headers.get("did_token"))
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            if request.url.path.rstrip("/") == "/api/users/token/refresh":
                response.headers["Cache-Control"] = "no-store"
                response.headers["Pragma"] = "no-cache"
            return response
        finally:
            route = request.scope.get("route")
            context.update(path=getattr(route, "path", "unmatched"),
                           status=response.status_code if response is not None else "exception",
                           elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            log_auth_event("request_completed")
            auth_trace.reset(token)

    def _extract_user_from_jwt_token(self, authorization: Optional[str]) -> Optional[dict]:
        """JWT 토큰에서 사용자 정보 추출"""
        try:
            payload = decode_access_header(authorization, JWT_SECRET_KEY)
            context = auth_trace.get()
            if context is not None:
                context.update(user_id=payload["user_id"], auth_state="VALID")
            return {"user_id": payload["user_id"], "email": payload.get("email"), "auth_type": "jwt"}
        except HTTPException as exc:
            context = auth_trace.get()
            if context is not None:
                context.update(auth_state=exc.auth_reason, auth_code=exc.detail["code"])
                if exc.verified_user_id is not None:
                    context["user_id"] = exc.verified_user_id
            return None

    async def _verify_did_token(self, did_token: Optional[str]) -> DIDVerificationResponse:
        """DID 토큰 검증 (auth.py의 verify_did_token 로직 활용)"""
        return await verify_did_token_with_authledger(did_token)


def get_current_user(request: Request) -> Optional[dict]:
    """request에서 현재 JWT 사용자 정보 가져오기"""
    return getattr(request.state, "user", None)


def get_did_data(request: Request) -> Optional[DIDVerificationResponse]:
    """request에서 DID 검증 정보 가져오기"""
    return getattr(request.state, "did_data", None)


def get_user_identifier(request: Request) -> Optional[str]:
    """JWT 또는 DID에서 사용자 식별자 생성 (u_{user_id} 형태)"""
    # JWT 사용자 정보 우선 확인
    jwt_user = get_current_user(request)
    if jwt_user and jwt_user.get("user_id"):
        return f"u_{jwt_user['user_id']}"

    # DID 데이터에서 anonymous_id 사용
    did_data = get_did_data(request)
    if did_data and did_data.anonymous_id:
        return did_data.anonymous_id

    return None


def require_auth(request: Request) -> dict:
    """인증이 필요한 엔드포인트에서 사용할 dependency"""
    user = get_current_user(request)
    if not user:
        raise HTTPException(
            status_code=401,
            detail={"code": "AUTH_REQUIRED", "content": "Authentication required"},
        )
    return user
