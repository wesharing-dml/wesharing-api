"""
연동 서비스 클라이언트.
- 검색 서비스(SEARCH_API_*): 공간 검색(RAG), 공간 등록/수정/삭제 색인. 요청 시 식별자는 space_id 사용.
- SLM 서비스(SLM_API_*): 위험도 평가, 규칙 변경 제안, 리뷰 요약, 공간 이미지 검토, 숙의 요약/심의.
"""
import logging
import os
from typing import Any, Optional

import httpx

from app.config.base_config import config
from app.services.external_api_logging import (
    elapsed_ms_since,
    log_external_exception,
    log_external_request,
    log_external_response,
)

logger = logging.getLogger(__name__)

SEARCH_BASE = config.SEARCH_API_URL
SEARCH_API_KEY = config.SEARCH_API_KEY
SLM_BASE = config.SLM_API_URL
SLM_API_KEY = config.SLM_API_KEY
DELIBERATION_SUMMARIZE_URL = config.DELIBERATION_SUMMARIZE_API_URL
DELIBERATION_ECS_SUMMARIZE_URL = config.DELIBERATION_ECS_SUMMARIZE_API_URL
DELIBERATION_DELIBERATE_URL = config.DELIBERATION_DELIBERATE_API_URL
TIMEOUT = config.INTEGRATION_TIMEOUT_SEC
SEARCH_TIMEOUT = config.SEARCH_API_TIMEOUT_SEC
OPERATING_DECISION_CONTRACT_ENABLED = os.getenv(
    "SLM_OPERATING_DECISION_V2_ENABLED", os.getenv("API_AND_D_OPERATING_DECISION_V2_ENABLED", "false")
).lower() == "true"


def _locale_params(locale: str | None) -> dict[str, str] | None:
    if not locale:
        return None
    normalized = str(locale).strip().lower().replace("_", "-")
    if normalized.startswith("en"):
        return {"locale": "en"}
    if normalized.startswith("ko"):
        return {"locale": "ko"}
    return {"locale": "ko"}


def _locale_params_from_payload(payload: dict[str, Any]) -> dict[str, str] | None:
    raw_locale = payload.get("locale") or payload.get("language")
    return _locale_params(str(raw_locale)) if raw_locale else None


async def _request(
    method: str,
    path: str,
    *,
    json: Optional[dict] = None,
    params: Optional[dict[str, Any]] = None,
    timeout: float = TIMEOUT,
    search: bool = False,
) -> tuple[int, Any]:
    base, api_key = (SEARCH_BASE, SEARCH_API_KEY) if search else (SLM_BASE, SLM_API_KEY)
    url = f"{base}{path}"
    headers = {"X-API-Key": api_key} if api_key else None
    started_at = log_external_request(
        "API_AND_D",
        method,
        url,
        headers=headers,
        payload=json,
        extra={"path": path},
    )
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, url, json=json, params=params, headers=headers)
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            log_external_response(
                "API_AND_D",
                method,
                url,
                status_code=resp.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"path": path},
            )
            return resp.status_code, body
    except httpx.TimeoutException as e:
        log_external_exception(
            "API_AND_D",
            method,
            url,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"path": path},
        )
        logger.warning("integration request timeout: %s %s", method, path)
        return -1, str(e)
    except Exception as e:
        log_external_exception(
            "API_AND_D",
            method,
            url,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"path": path},
        )
        logger.warning("integration request error: %s %s %s", method, path, e)
        return -1, str(e)


async def search(query: str, filters: Optional[dict] = None, top_k: int = 20, use_reranking: bool = False) -> tuple[int, Any]:
    """
    POST /api/spaces/search
    Returns (status_code, response_body).
    """
    # 정책: 공간 검색은 항상 top_k=20으로 최대 결과를 조회한다.
    body: dict[str, Any] = {"query": query or " ", "top_k": 20, "use_reranking": use_reranking}
    if filters:
        body["filters"] = filters
    return await _request("POST", "/api/spaces/search", json=body, timeout=SEARCH_TIMEOUT, search=True)


async def create_space(payload: dict[str, Any]) -> tuple[int, Any]:
    """
    POST /api/spaces
    Returns (status_code, response_body). Success body has space_id (string) — 검색 서비스 식별자.
    """
    return await _request("POST", "/api/spaces", json=payload, search=True)


async def update_space(space_id: str, payload: dict[str, Any]) -> tuple[int, Any]:
    """
    PUT /api/spaces/{space_id}
    space_id: 검색 서비스 식별자(space_id).
    """
    return await _request("PUT", f"/api/spaces/{space_id}", json=payload, search=True)


async def delete_space(space_id: str) -> tuple[int, Any]:
    """
    DELETE /api/spaces/{space_id}
    space_id: 검색 서비스 식별자(space_id).
    """
    return await _request("DELETE", f"/api/spaces/{space_id}", search=True)


async def submit_rule_change_signal(payload: dict[str, Any]) -> tuple[int, Any]:
    """
    POST /api/rule-change-proposals/signals
    이벤트 종료/정산 이후 DML 이벤트·숙의·피드백 데이터를 APIND 룰 변경 분석 신호로 전달한다.
    """
    return await _request("POST", "/api/rule-change-proposals/signals", json=payload)


async def get_current_rule_change_proposals(space_id: str) -> tuple[int, Any]:
    """
    GET /api/rule-change-proposals/current/{space_id}
    APIND가 분석해 둔 최신 룰 변경 제안을 공간 단건 기준으로 조회한다.
    """
    return await _request("GET", f"/api/rule-change-proposals/current/{space_id}")


async def get_current_rule_change_proposals_bulk(space_ids: list[str]) -> tuple[int, Any]:
    """
    POST /api/rule-change-proposals/current/bulk
    APIND가 분석해 둔 최신 룰 변경 제안을 공간 다건 기준으로 조회한다.
    """
    return await _request("POST", "/api/rule-change-proposals/current/bulk", json={"space_ids": space_ids})


async def send_rule_change_decision(proposal_id: str, decision: str, *, selected_items=None, actual_applied_values=None, request_id=None, dml_proposal_id=None, proposal_complete=None, source_items=None) -> tuple[int, Any]:
    """
    POST /api/rule-change-proposals/decision
    DML에서 처리 완료한 관리자 결정 결과를 APIND proposal_id 기준으로 callback한다.
    """
    if not proposal_id or proposal_id.startswith(("operating-", "apind-", "deliberation-")):
        raise ValueError("APIND_ORIGINAL_PROPOSAL_ID_REQUIRED")
    if dml_proposal_id is not None and not OPERATING_DECISION_CONTRACT_ENABLED:
        raise RuntimeError("AI_DECISION_CONTRACT_NOT_CONFIRMED")
    payload = {"proposal_id": proposal_id, "decision": decision}
    if selected_items is not None:
        payload.update(selected_items=selected_items, actual_applied_values=actual_applied_values, request_id=request_id)
    if dml_proposal_id is not None:
        payload.update(dml_proposal_id=dml_proposal_id, proposal_complete=proposal_complete, source_items=source_items)
    return await _request(
        "POST",
        "/api/rule-change-proposals/decision",
        json=payload,
    )


async def submit_review_summary(payload: dict[str, Any], *, locale: str | None = None) -> tuple[int, Any]:
    """
    POST /api/reviews
    DML 리뷰 1건을 APIND에 전달하고 누적 리뷰 기준 AI 요약을 갱신한다.
    """
    params = _locale_params(locale)
    return await _request("POST", "/api/reviews", json=payload, params=params)


async def risk_assess(event: dict[str, Any], space_id: str | int) -> tuple[int, Any]:
    """
    POST /api/risk/assess — 이벤트·공간에 대한 리스크 평가.
    event: activity_date, categories, expected_participants, purpose, time_slots, title
    space_id: 검색 서비스 식별자(우리 DB spaces.space_id). FE는 우리 space.id로 보내고, 호출 시 조회한 space.space_id를 넘긴다.
    Returns (status_code, response_body).
    """
    body = {"event": event, "space": {"space_id": space_id}}
    return await _request("POST", "/api/risk/assess", json=body)


async def calculate_space_similarity(reference_image_url: str, rental_image_urls: list[str]) -> tuple[int, Any]:
    """
    POST /api/image/space-similarity
    기준 이미지 1장과 체크아웃 이미지 목록을 비교해 평균/개별 유사도를 반환한다.
    """
    body = {
        "reference_image_url": reference_image_url,
        "rental_image_urls": rental_image_urls,
    }
    return await _request("POST", "/api/image/space-similarity", json=body)


async def review_space_condition_images(image_urls: list[str]) -> tuple[int, Any]:
    """Analyze post-use space images without comparing them to baseline images.

    The result is advisory evidence for the space provider. It must never be
    used to automatically approve or reject completion of space use.
    """
    return await _request(
        "POST",
        "/api/image/space-condition-review",
        json={"image_urls": image_urls},
    )


async def summarize_deliberation_proposal(payload: dict[str, Any]) -> tuple[int, Any]:
    headers = {"X-API-Key": SLM_API_KEY} if SLM_API_KEY else None
    params = _locale_params_from_payload(payload)
    started_at = log_external_request(
        "API_AND_D",
        "POST",
        DELIBERATION_SUMMARIZE_URL,
        headers=headers,
        payload=payload,
        extra={"operation": "deliberation_proposal_summarize"},
    )
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(DELIBERATION_SUMMARIZE_URL, json=payload, params=params, headers=headers)
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            log_external_response(
                "API_AND_D",
                "POST",
                DELIBERATION_SUMMARIZE_URL,
                status_code=resp.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "deliberation_proposal_summarize"},
            )
            return resp.status_code, body
    except httpx.TimeoutException as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_SUMMARIZE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_proposal_summarize"},
        )
        logger.warning("SLM deliberation summarize timeout: %s", e)
        return -1, str(e)
    except Exception as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_SUMMARIZE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_proposal_summarize"},
        )
        logger.warning("SLM deliberation summarize error: %s", e)
        return -1, str(e)


async def summarize_deliberation_ecs(payload: dict[str, Any]) -> tuple[int, Any]:
    headers = {"X-API-Key": SLM_API_KEY} if SLM_API_KEY else None
    params = _locale_params_from_payload(payload)
    started_at = log_external_request(
        "API_AND_D",
        "POST",
        DELIBERATION_ECS_SUMMARIZE_URL,
        headers=headers,
        payload=payload,
        extra={"operation": "deliberation_ecs_summarize"},
    )
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(DELIBERATION_ECS_SUMMARIZE_URL, json=payload, params=params, headers=headers)
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            log_external_response(
                "API_AND_D",
                "POST",
                DELIBERATION_ECS_SUMMARIZE_URL,
                status_code=resp.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "deliberation_ecs_summarize"},
            )
            return resp.status_code, body
    except httpx.TimeoutException as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_ECS_SUMMARIZE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_ecs_summarize"},
        )
        logger.warning("SLM deliberation ecs summarize timeout: %s", e)
        return -1, str(e)
    except Exception as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_ECS_SUMMARIZE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_ecs_summarize"},
        )
        logger.warning("SLM deliberation ecs summarize error: %s", e)
        return -1, str(e)


async def deliberate(payload: dict[str, Any]) -> tuple[int, Any]:
    headers = {"X-API-Key": SLM_API_KEY} if SLM_API_KEY else None
    params = _locale_params_from_payload(payload)
    started_at = log_external_request(
        "API_AND_D",
        "POST",
        DELIBERATION_DELIBERATE_URL,
        headers=headers,
        payload=payload,
        extra={"operation": "deliberation_deliberate"},
    )
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            resp = await client.post(DELIBERATION_DELIBERATE_URL, json=payload, params=params, headers=headers)
            try:
                body = resp.json()
            except Exception:
                body = resp.text
            log_external_response(
                "API_AND_D",
                "POST",
                DELIBERATION_DELIBERATE_URL,
                status_code=resp.status_code,
                body=body,
                elapsed_ms=elapsed_ms_since(started_at),
                extra={"operation": "deliberation_deliberate"},
            )
            return resp.status_code, body
    except httpx.TimeoutException as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_DELIBERATE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_deliberate"},
        )
        logger.warning("SLM deliberation deliberate timeout: %s", e)
        return -1, str(e)
    except Exception as e:
        log_external_exception(
            "API_AND_D",
            "POST",
            DELIBERATION_DELIBERATE_URL,
            e,
            elapsed_ms=elapsed_ms_since(started_at),
            extra={"operation": "deliberation_deliberate"},
        )
        logger.warning("SLM deliberation deliberate error: %s", e)
        return -1, str(e)
