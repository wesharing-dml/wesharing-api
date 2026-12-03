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

logger = logging.getLogger(__name__)


def _build_headers() -> dict[str, str] | None:
    if not config.KAKAO_MAP_REST_API_KEY:
        return None
    return {"Authorization": f"KakaoAK {config.KAKAO_MAP_REST_API_KEY}"}


async def address_to_coordinate(address: str) -> tuple[float | None, float | None, Any]:
    """
    카카오 주소검색 REST API로 주소를 좌표(lat, lng)로 변환한다.
    반환: (lat, lng, raw_response_or_error)
    """
    query = (address or "").strip()
    if not query:
        return None, None, {"code": "KAKAO_ADDRESS_EMPTY", "message": "address is empty"}

    headers = _build_headers()
    if not headers:
        return None, None, {"code": "KAKAO_MAP_REST_API_KEY_MISSING", "message": "KAKAO_MAP_REST_API_KEY is empty"}

    params = {"query": query}
    started_at = log_external_request(
        "KAKAO_MAP",
        "GET",
        config.KAKAO_MAP_ADDRESS_SEARCH_URL,
        headers=headers,
        params=params,
        extra={"operation": "address_search"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.KAKAO_MAP_TIMEOUT_SEC) as client:
            response = await client.get(
                config.KAKAO_MAP_ADDRESS_SEARCH_URL,
                params=params,
                headers=headers,
            )
            try:
                body = response.json()
            except Exception:
                body = {"raw": response.text}
            log_external_response(
                "KAKAO_MAP",
                "GET",
                config.KAKAO_MAP_ADDRESS_SEARCH_URL,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "address_search"},
            )

            if response.status_code != 200:
                return None, None, {"status_code": response.status_code, "body": body}

            documents = body.get("documents") if isinstance(body, dict) else None
            if not isinstance(documents, list) or not documents:
                return None, None, {"status_code": response.status_code, "body": body}

            first = documents[0]
            x = first.get("x")  # longitude
            y = first.get("y")  # latitude
            if x is None or y is None:
                return None, None, {"status_code": response.status_code, "body": body}

            try:
                lat = float(y)
                lng = float(x)
                return lat, lng, body
            except (TypeError, ValueError):
                return None, None, {"status_code": response.status_code, "body": body}
    except httpx.TimeoutException as exc:
        log_external_exception(
            "KAKAO_MAP",
            "GET",
            config.KAKAO_MAP_ADDRESS_SEARCH_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "address_search"},
        )
        logger.warning("Kakao geocode timeout: %s", exc)
        return None, None, {"code": "KAKAO_TIMEOUT", "message": str(exc)}
    except Exception as exc:
        log_external_exception(
            "KAKAO_MAP",
            "GET",
            config.KAKAO_MAP_ADDRESS_SEARCH_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "address_search"},
        )
        logger.warning("Kakao geocode request error: %s", exc)
        return None, None, {"code": "KAKAO_REQUEST_ERROR", "message": str(exc)}


async def coordinate_to_district(latitude: float, longitude: float) -> tuple[str | None, Any]:
    """카카오 좌표→행정구역 API로 법정 시·군·구명을 조회한다."""
    headers = _build_headers()
    if not headers:
        return None, {"code": "KAKAO_MAP_REST_API_KEY_MISSING", "message": "KAKAO_MAP_REST_API_KEY is empty"}

    params = {"x": str(longitude), "y": str(latitude)}
    started_at = log_external_request(
        "KAKAO_MAP",
        "GET",
        config.KAKAO_MAP_COORD_TO_REGION_URL,
        headers=headers,
        params=params,
        extra={"operation": "coord_to_district"},
    )
    try:
        async with httpx.AsyncClient(timeout=config.KAKAO_MAP_TIMEOUT_SEC) as client:
            response = await client.get(
                config.KAKAO_MAP_COORD_TO_REGION_URL,
                params=params,
                headers=headers,
            )
            try:
                body = response.json()
            except Exception:
                body = {"raw": response.text}
            log_external_response(
                "KAKAO_MAP",
                "GET",
                config.KAKAO_MAP_COORD_TO_REGION_URL,
                status_code=response.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "coord_to_district"},
            )
            if response.status_code != 200:
                return None, {"status_code": response.status_code, "body": body}

            documents = body.get("documents") if isinstance(body, dict) else None
            if not isinstance(documents, list) or not documents:
                return None, {"status_code": response.status_code, "body": body}

            legal_region = next(
                (item for item in documents if isinstance(item, dict) and item.get("region_type") == "B"),
                documents[0],
            )
            if not isinstance(legal_region, dict):
                return None, {"status_code": response.status_code, "body": body}
            district = str(legal_region.get("region_2depth_name") or "").strip()
            return (district or None), body
    except httpx.TimeoutException as exc:
        log_external_exception(
            "KAKAO_MAP",
            "GET",
            config.KAKAO_MAP_COORD_TO_REGION_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "coord_to_district"},
        )
        logger.warning("Kakao coordinate-to-district timeout: %s", exc)
        return None, {"code": "KAKAO_TIMEOUT", "message": str(exc)}
    except Exception as exc:
        log_external_exception(
            "KAKAO_MAP",
            "GET",
            config.KAKAO_MAP_COORD_TO_REGION_URL,
            exc,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "coord_to_district"},
        )
        logger.warning("Kakao coordinate-to-district request error: %s", exc)
        return None, {"code": "KAKAO_REQUEST_ERROR", "message": str(exc)}
