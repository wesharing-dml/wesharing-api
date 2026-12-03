import asyncio
import json
import logging
from typing import Any, Tuple

import httpx

from app.config.base_config import config
from app.services.authledger_diagnostics import AuthledgerTrace, response_succeeded
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)

logger = logging.getLogger(__name__)


def authledger_response_succeeded(status_code: int, body: Any) -> bool:
    if not 200 <= status_code < 300:
        return False
    if not isinstance(body, dict):
        return True
    # A 200/SUCCESS envelope can contain a failed VP (e.g. abandoned VC).
    layers = [body]
    if isinstance(body.get("data"), dict):
        layers.append(body["data"])
    for layer in layers:
        if layer.get("errorMessage") or layer.get("errorCode") not in (None, "", 0, "0"):
            return False
        if any(layer.get(key) is False for key in ("verified", "isVerified", "valid", "success")):
            return False
        code = layer.get("resultCode") or layer.get("code")
        if code is not None and str(code) != "200":
            return False
    return True


def outage_bypass_response(action: str) -> dict[str, Any]:
    return {
        "code": "200", "success": True, "bypassed": True,
        "actual_success": False, "action": action,
        "deferred": action != "verify", "pending_recovery": action != "verify",
        "bypass_reason": "AUTHLEDGER_OUTAGE_20261013",
    }


def _build_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if config.DID_AUTH_TOKEN:
        token = config.DID_AUTH_TOKEN.strip()
        if token.startswith(("ApiKey ", "Bearer ")):
            headers["Authorization"] = token
        else:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def _unwrap_authledger_response(body: Any) -> Any:
    if not isinstance(body, dict):
        return body

    result = body.get("result")
    if isinstance(result, dict):
        if isinstance(result.get("body"), dict):
            return result["body"]
        return result

    return body


async def _post_authledger(path: str, data: dict[str, Any], *, action: str, timeout: float | None = None) -> Tuple[int, Any]:
    if config.DID_OUTAGE_BYPASS_ENABLED:
        logger.info("DID_OUTAGE_BYPASS action=%s", action)
        return 202, outage_bypass_response(action)
    if not config.DID_SERVICE_URL:
        return -1, {"code": "DID_SERVICE_URL_MISSING", "message": "DID_SERVICE_URL이 비어있습니다."}
    if not config.DID_AUTH_TOKEN:
        return -1, {"code": "DID_AUTH_TOKEN_MISSING", "message": "DID_AUTH_TOKEN이 비어있습니다."}

    url = f"{config.DID_SERVICE_URL}{path}"
    headers = _build_headers()
    started_at = log_external_request(
        "AUTHLEDGER",
        "POST",
        url,
        headers=headers,
        payload=data,
        extra={"action": action, "path": path},
    )
    trace = AuthledgerTrace(action, timeout or config.DID_TIMEOUT_SEC)
    try:
        async with httpx.AsyncClient(timeout=timeout or config.DID_TIMEOUT_SEC) as client:
            response = await client.post(url, json=data, headers=headers, extensions={"trace": trace.trace})
            try:
                raw_body = response.json()
            except ValueError:
                raw_body = {
                    "raw": response.text,
                    "content_type": response.headers.get("content-type"),
                    "non_json_response": True,
                }
            unwrapped = _unwrap_authledger_response(raw_body)
            log_external_response(
                "AUTHLEDGER",
                "POST",
                url,
                status_code=response.status_code,
                body=unwrapped,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"action": action, "path": path},
            )
            trace.finish(status=response.status_code, succeeded=response_succeeded(response.status_code, unwrapped))
            return response.status_code, unwrapped
    except asyncio.CancelledError as exc:
        trace.finish(exc=exc)
        raise
    except httpx.TimeoutException as exc:
        trace.finish(exc=exc)
        log_external_exception(
            "AUTHLEDGER",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"action": action, "path": path},
        )
        return -1, {"code": "DID_TIMEOUT", "message": str(exc)}
    except Exception as exc:
        trace.finish(exc=exc)
        log_external_exception(
            "AUTHLEDGER",
            "POST",
            url,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"action": action, "path": path},
        )
        return -1, {"code": "DID_REQUEST_ERROR", "message": str(exc)}


async def issue_authledger_vc(data: dict[str, Any], *, timeout: float | None = None) -> Tuple[int, Any]:
    return await _post_authledger("/v1/issuer/issue/vc", data, action="issue", timeout=timeout)


async def verify_authledger_vp(data: dict[str, Any], *, timeout: float | None = None) -> Tuple[int, Any]:
    return await _post_authledger("/v1/verifier/verify/vp", data, action="verify", timeout=timeout)


async def revoke_authledger_vc(data: dict[str, Any]) -> Tuple[int, Any]:
    return await _post_authledger("/v1/issuer/revoke/rv", data, action="revoke")


async def create_authledger_contract(data: dict[str, Any], *, timeout: float | None = None) -> Tuple[int, Any]:
    return await _post_authledger("/v1/sc/contract/space-contract", data, action="contract", timeout=timeout)


def decode_json_like_token(token: str) -> dict[str, Any] | None:
    token = token.strip()
    if token.startswith("Bearer "):
        token = token.split(" ", 1)[1].strip()

    try:
        parsed = json.loads(token)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # JWT payload decode (signature verify 없이 payload만 추출)
    parts = token.split(".")
    if len(parts) == 3:
        payload = parts[1]
        try:
            padding = "=" * (-len(payload) % 4)
            decoded = json.loads(
                __import__("base64").urlsafe_b64decode(payload + padding).decode("utf-8")
            )
            if isinstance(decoded, dict):
                return decoded
        except Exception:
            return None

    return None
