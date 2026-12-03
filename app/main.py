from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
import logging
import json
from html import escape

from .routes.api import api_router
from .routes.health import router as health_router
from .config.base_config import config
from .config.brand import brand, validate_distribution_config
from .middlewares.auth import AuthMiddleware
from .middlewares.request_logging import RequestLoggingMiddleware
from .services.request_diagnostics import DiagnosticJSONResponse, install_log_safety, start_loop_monitor, stop_loop_monitor
from .constants.response_codes import ResponseCodes
from .services.deep_link_service import build_app_deep_link, build_universal_link
from .services.fcm_service import initialize_fcm
from .services.auth_session_service import log_auth_event
import app.models.relationships  # noqa: F401

LOG_LEVEL = config.LOG_LEVEL.upper()
if LOG_LEVEL not in ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]:
    LOG_LEVEL = "INFO"
logging.basicConfig(level=getattr(logging, LOG_LEVEL))
logger = logging.getLogger(__name__)
install_log_safety()
validate_distribution_config()

app = FastAPI(title="PTC-API Server", version="1.0.0", default_response_class=DiagnosticJSONResponse)
from .routes.qr_entry import router as qr_entry_router
app.include_router(qr_entry_router)
from .services.moderation_visibility_service import ModerationReadContextMiddleware
app.add_middleware(ModerationReadContextMiddleware)


AUTH_STATUS_CODES = {"AUTH_REQUIRED", "INVALID_TOKEN", "TOKEN_EXPIRED"}


def _is_operating_request(request):
    return any(marker in request.url.path for marker in ("/operating-", "/food-policy-notice", "/serious-confirmation", "/operating-fact-status", "/rule-submissions"))


def _validation_error_details(exc: RequestValidationError) -> list[dict]:
    """Return Pydantic errors without leaking exception objects into JSON responses."""
    return jsonable_encoder(
        exc.errors(),
        custom_encoder={ValueError: lambda error: str(error)},
    )


def _cors_middleware_kwargs() -> dict:
    origins = [origin.strip() for origin in config.CORS_ORIGINS if origin and origin.strip()]
    if "*" in origins:
        return {
            "allow_origins": [],
            "allow_origin_regex": ".*",
            "allow_credentials": True,
            "allow_methods": ["*"],
            "allow_headers": ["*"],
            "expose_headers": ["X-Request-ID"],
        }
    return {
        "allow_origins": origins,
        "allow_credentials": True,
        "allow_methods": ["*"],
        "allow_headers": ["*"],
        "expose_headers": ["X-Request-ID"],
    }


def _normalize_error_payload(*, status_code: int, detail, default_code: str, default_content: str, extra: dict | None = None):
    payload = {"success": False}
    if isinstance(detail, dict):
        code = ResponseCodes.normalize_code(detail.get("code")) or default_code
        resolved = ResponseCodes.resolve(code)
        payload["code"] = resolved.code if resolved else code
        payload["content"] = detail.get("content") or detail.get("message") or (resolved.content if resolved else default_content)
        for key, value in detail.items():
            if key not in {"code", "content", "message"}:
                payload[key] = value
    else:
        resolved = ResponseCodes.resolve(default_code)
        payload["code"] = resolved.code if resolved else default_code
        payload["content"] = str(detail) if detail else (resolved.content if resolved else default_content)
    if extra:
        payload.update(extra)
    return payload


def _is_transport_layer_error(request: Request, exc: StarletteHTTPException) -> bool:
    detail = getattr(exc, "detail", None)
    # 라우팅/메서드 오류는 서비스 오류 매핑(200) 대상이 아님.
    if exc.status_code == 405 and detail == "Method Not Allowed":
        return True
    if exc.status_code == 404 and detail == "Not Found":
        return True
    route = request.scope.get("route")
    return route is None and exc.status_code in {404, 405}


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    error_details = _validation_error_details(exc)
    if request.url.path.rstrip("/") in {"/api/users/me", "/api/users/me/profile"}:
        error_details = [{key: value for key, value in item.items() if key not in {"input", "ctx"}} for item in error_details]
    if "/runtime/qr-checkin" in request.url.path or request.url.path.rstrip("/") == "/api/users/token/refresh" or (request.url.path == "/api/files" or request.url.path.startswith("/api/files/")) or _is_operating_request(request):
        error_details = [{key: value for key, value in item.items() if key != "input"} for item in error_details]
    # 이메일 검증 에러일 때 커스텀 메시지 반환 (code + content)
    for error in exc.errors():
        if error.get("loc") == ("body", "email") and "email" in str(error.get("msg", "")):
            rc = ResponseCodes.User.INVALID_EMAIL_FORMAT
            return JSONResponse(
                status_code=200,
                content={"success": False, "code": rc.code, "content": rc.content, "detail": error_details},
            )
    # 기본 검증 에러 메시지 (공통 코드)
    rc = ResponseCodes.Common.INVALID_REQUEST
    return JSONResponse(
        status_code=422 if (request.url.path == "/api/files" or request.url.path.startswith("/api/files/")) or _is_operating_request(request) else 200,
        content={"success": False, "code": rc.code, "content": rc.content, "detail": error_details},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if _is_transport_layer_error(request, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    status_defaults = {
        400: ("INVALID_REQUEST", "요청이 올바르지 않습니다."),
        401: ("AUTH_REQUIRED", "인증이 필요합니다."),
        403: ("FORBIDDEN", "권한이 없습니다."),
        404: ("NOT_FOUND", "요청한 리소스를 찾을 수 없습니다."),
        409: ("CONFLICT", "현재 상태와 충돌하는 요청입니다."),
        422: ("INVALID_REQUEST", "입력 데이터가 올바르지 않습니다."),
        500: ("INTERNAL_SERVER_ERROR", "서버 오류가 발생했습니다."),
        502: ("UPSTREAM_ERROR", "외부 연동 처리 중 오류가 발생했습니다."),
        503: ("UPSTREAM_ERROR", "외부 연동 처리 중 오류가 발생했습니다."),
    }
    default_code, default_content = status_defaults.get(
        exc.status_code,
        ("INTERNAL_SERVER_ERROR", "서버 오류가 발생했습니다."),
    )
    detail_code = None
    if isinstance(exc.detail, dict):
        detail_code = ResponseCodes.normalize_code(exc.detail.get("code"))

    is_auth_error = exc.status_code == 401 or (exc.status_code == 403 and detail_code in AUTH_STATUS_CODES)
    if is_auth_error:
        log_auth_event("authentication_rejected", code=detail_code or default_code)
    file_error = (request.url.path == "/api/files" or request.url.path.startswith("/api/files/")) or detail_code == "VERIFICATION_REQUEST_NOT_FOUND" or _is_operating_request(request) or str(detail_code or "").startswith("OPERATING_")
    response_status = exc.status_code if is_auth_error or file_error else 200
    return JSONResponse(
        status_code=response_status,
        headers={"Cache-Control": "no-store"} if file_error else None,
        content=_normalize_error_payload(
            status_code=exc.status_code,
            detail=exc.detail,
            default_code=default_code,
            default_content=default_content,
        ),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled application exception", exc_info=exc)
    return JSONResponse(
        status_code=500,
        headers={"X-Request-ID": request.state.request_id} if getattr(request.state, "request_id", None) else {},
        content={
            "success": False,
            "code": "INTERNAL_SERVER_ERROR",
            "content": "서버 내부 처리 중 오류가 발생했습니다.",
        },
    )


app.add_middleware(
    CORSMiddleware,
    **_cors_middleware_kwargs(),
)

# Request logging middleware (로그가 먼저 기록되도록 AuthMiddleware 이전에 추가)
app.add_middleware(AuthMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(api_router)
app.include_router(health_router)


OPEN_LINK_ALLOWED_PREFIXES = {
    "space",
    "event",
    "peer-group",
    "talent",
    "space-verification",
    "notifications",
}


def _normalize_open_target_path(target_path: str) -> str:
    normalized = target_path.strip().strip("/")
    if not normalized or ".." in normalized.split("/"):
        raise StarletteHTTPException(status_code=404, detail="Not Found")
    first_segment = normalized.split("/", 1)[0]
    if first_segment not in OPEN_LINK_ALLOWED_PREFIXES:
        raise StarletteHTTPException(status_code=404, detail="Not Found")
    return normalized


@app.get("/open/{target_path:path}", include_in_schema=False)
async def open_app_link(target_path: str):
    normalized_path = _normalize_open_target_path(target_path)
    deep_link = build_app_deep_link(normalized_path)
    universal_link = build_universal_link(normalized_path) or config.APP_LINK_FALLBACK_URL
    fallback_url = config.APP_LINK_FALLBACK_URL or universal_link

    deep_link_json = json.dumps(deep_link)
    universal_link_json = json.dumps(universal_link)
    fallback_url_json = json.dumps(fallback_url)
    safe_deep_link = escape(deep_link)
    safe_universal_link = escape(universal_link)
    safe_brand_name = escape(brand.NAME)

    return HTMLResponse(
        content=f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_brand_name} 앱에서 열기</title>
  <style>
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #172033;
      background: #f6f8ff;
    }}
    main {{
      box-sizing: border-box;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 16px;
      padding: 32px 24px;
      text-align: center;
    }}
    h1 {{
      margin: 0;
      font-size: 24px;
      line-height: 1.35;
    }}
    p {{
      margin: 0;
      color: #667085;
      line-height: 1.6;
    }}
    a.button {{
      display: block;
      border-radius: 8px;
      padding: 15px 18px;
      text-decoration: none;
      font-weight: 700;
      background: {brand.PRIMARY_COLOR};
      color: white;
    }}
    a.secondary {{
      background: white;
      color: {brand.PRIMARY_COLOR};
      border: 1px solid #d8def8;
    }}
  </style>
</head>
<body>
  <main>
    <h1>{safe_brand_name} 앱에서 열고 있습니다</h1>
    <p>앱이 자동으로 열리지 않으면 아래 버튼을 눌러주세요.</p>
    <a class="button" id="open-app" href="{safe_deep_link}">앱에서 열기</a>
    <a class="button secondary" href="{safe_universal_link}">웹에서 계속 보기</a>
  </main>
  <script>
    (function () {{
      var deepLink = {deep_link_json};
      var fallbackUrl = {fallback_url_json};
      var universalLink = {universal_link_json};
      var startedAt = Date.now();

      function openApp() {{
        window.location.href = deepLink;
      }}

      document.getElementById("open-app").addEventListener("click", function (event) {{
        event.preventDefault();
        openApp();
      }});

      setTimeout(openApp, 120);
      setTimeout(function () {{
        if (Date.now() - startedAt < 2200 && fallbackUrl && fallbackUrl !== universalLink) {{
          window.location.href = fallbackUrl;
        }}
      }}, 1600);
    }})();
  </script>
</body>
</html>""",
        media_type="text/html; charset=utf-8",
    )


@app.get("/.well-known/apple-app-site-association", include_in_schema=False)
async def apple_app_site_association():
    return JSONResponse(
        content={
            "applinks": {
                "apps": [],
                "details": [
                    {
                        "appID": app_id,
                        "paths": [
                            "/space/*",
                            "/event/*",
                            "/reservation",
                            "/entry/*",
                            "/user/*",
                            "/peer-group/*",
                            "/notifications",
                            "/talent/*",
                            "/space-verification/*",
                        ],
                    }
                    for app_id in brand.IOS_APP_IDS
                ],
            }
        },
        media_type="application/json",
    )


@app.get("/.well-known/assetlinks.json", include_in_schema=False)
async def android_asset_links():
    if not brand.ANDROID_PACKAGE_NAME or not brand.ANDROID_SHA256_CERT_FINGERPRINTS:
        return JSONResponse(status_code=404, content={"success": False, "code": "NOT_FOUND"})
    return JSONResponse(
        content=[
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": brand.ANDROID_PACKAGE_NAME,
                    "sha256_cert_fingerprints": list(brand.ANDROID_SHA256_CERT_FINGERPRINTS),
                },
            }
        ],
        media_type="application/json",
    )


@app.on_event("startup")
async def startup_event():
    start_loop_monitor()
    initialize_fcm()
    import asyncio
    from app.config.db import AsyncSessionLocal
    from app.services.operating_history_service import maintenance_loop, transition_food_policy
    async with AsyncSessionLocal() as session:
        result = await transition_food_policy(session)
        await session.commit()
        logger.info("operating_policy_transition counts=%s", result)
    app.state.operating_maintenance = asyncio.create_task(maintenance_loop())


@app.on_event("shutdown")
async def stop_operating_maintenance():
    stop_loop_monitor()
    import asyncio
    task = getattr(app.state, "operating_maintenance", None)
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=config.API_HOST, port=config.API_PORT)
