from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config.db import AsyncSessionLocal
from app.models.characteristics import SpaceCharacteristic
from app.models.governance_modes import SpaceGovernanceMode
from app.models.norms import SpaceNorm
from app.models.outcome_affordances import SpaceOutcomeAffordance
from app.models.space_sync_logs import SpaceSyncLog
from app.models.spaces import Space
from app.models.temporal_patterns import SpaceTemporalPattern
from app.services import api_and_d_client, api_and_d_mapper
from app.services.kakao_map_client import address_to_coordinate

logger = logging.getLogger(__name__)

SYNC_STATUS_SKIPPED = "SKIPPED"
SYNC_STATUS_PENDING = "PENDING"
SYNC_STATUS_RETRYING = "RETRYING"
SYNC_STATUS_SYNCED = "SYNCED"
SYNC_STATUS_FAILED = "FAILED"


def _body_to_text(body: Any, *, max_len: int = 2000) -> str:
    if body is None:
        return ""
    if isinstance(body, str):
        return body[:max_len]
    try:
        return json.dumps(body, ensure_ascii=False)[:max_len]
    except Exception:
        return str(body)[:max_len]


def _extract_error_message(status_code: int, body: Any, *, fallback: str = "APind 동기화에 실패했습니다.") -> str:
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, dict):
            return str(detail.get("content") or detail.get("message") or detail.get("code") or fallback)
        if isinstance(detail, str):
            return detail
        return str(body.get("content") or body.get("message") or body.get("error") or body.get("code") or fallback)
    if isinstance(body, str) and body.strip():
        return body[:300]
    if status_code == -1:
        return "APind 요청 중 네트워크 또는 타임아웃 오류가 발생했습니다."
    return fallback


def _is_varchar_30_error(body: Any) -> bool:
    text = _body_to_text(body, max_len=1000).lower()
    return "value too long for type character varying(30)" in text


def _truncate_deep(value: Any, *, max_len: int) -> Any:
    if isinstance(value, str):
        return value if len(value) <= max_len else value[:max_len]
    if isinstance(value, list):
        return [_truncate_deep(v, max_len=max_len) for v in value]
    if isinstance(value, dict):
        return {k: _truncate_deep(v, max_len=max_len) for k, v in value.items()}
    return value


async def _load_space_for_sync(session, space_pk: int) -> Optional[Space]:
    stmt = (
        select(Space)
        .where(Space.id == space_pk)
        .options(
            selectinload(Space.space_images),
            selectinload(Space.space_rule_sets),
            selectinload(Space.space_characteristics).selectinload(SpaceCharacteristic.characteristic),
            selectinload(Space.space_temporal_patterns).selectinload(SpaceTemporalPattern.temporal_pattern),
            selectinload(Space.space_outcome_affordances).selectinload(SpaceOutcomeAffordance.outcome_affordance),
            selectinload(Space.space_governance_modes).selectinload(SpaceGovernanceMode.governance_mode),
            selectinload(Space.space_norms).selectinload(SpaceNorm.norm),
        )
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _has_valid_coordinate_value(coordinate: Any) -> bool:
    if not isinstance(coordinate, dict):
        return False
    lat = coordinate.get("lat", coordinate.get("latitude"))
    lng = coordinate.get("lng", coordinate.get("longitude"))
    if lat is None or lng is None:
        return False
    try:
        float(lat)
        float(lng)
    except (TypeError, ValueError):
        return False
    return True


def _address_candidates_for_coordinate(address: str | None, address_detail: str | None) -> list[str]:
    candidates: list[str] = []

    def add(value: str | None) -> None:
        text = (value or "").strip()
        if text and text not in candidates:
            candidates.append(text)

    address_text = (address or "").strip()
    detail_text = (address_detail or "").strip()
    add(address_text)
    if address_text and detail_text and address_text.endswith(detail_text):
        add(address_text[: -len(detail_text)].strip())
    if address_text:
        road_match = re.match(r"^(.+?(?:대로|로|길|번길)\s+(?:지하\s+)?\d+(?:-\d+)?)\b", address_text)
        if road_match:
            add(road_match.group(1))
    return candidates


async def _fill_missing_coordinate_before_sync(space: Space) -> bool:
    if _has_valid_coordinate_value(space.coordinate):
        return False

    candidates = _address_candidates_for_coordinate(space.address, space.address_detail)
    if not candidates:
        logger.warning(
            "APind sync coordinate fill skipped: space_pk=%s space_code=%s reason=empty_address",
            space.id,
            space.space_id,
        )
        return False

    last_raw: Any = None
    resolved_address: str | None = None
    lat: float | None = None
    lng: float | None = None
    for address in candidates:
        lat, lng, raw = await address_to_coordinate(address)
        last_raw = raw
        if lat is not None and lng is not None:
            resolved_address = address
            break

    if lat is None or lng is None or resolved_address is None:
        logger.warning(
            "APind sync coordinate fill failed: space_pk=%s space_code=%s addresses=%s response=%s",
            space.id,
            space.space_id,
            candidates,
            _body_to_text(last_raw, max_len=700),
        )
        return False

    existing = space.coordinate if isinstance(space.coordinate, dict) else {}
    space.coordinate = {
        **existing,
        "lat": float(lat),
        "lng": float(lng),
        "source": existing.get("source") or "kakao_address",
        "geocoded_at": datetime.utcnow().isoformat(),
    }
    logger.info(
        "APind sync coordinate filled: space_pk=%s space_code=%s address=%s lat=%s lng=%s",
        space.id,
        space.space_id,
        resolved_address,
        lat,
        lng,
    )
    return True


def _resolve_operation(space: Space, force_operation: str | None) -> str:
    if force_operation in {"create", "update", "delete"}:
        return force_operation
    if space.deleted_at is not None:
        return "delete"
    if not space.apind_last_success_at:
        return "create"
    return "update"


async def _record_failed_log(
    session,
    *,
    space_pk: int,
    operation: str,
    request_payload: dict[str, Any] | None,
    status_code: int,
    body: Any,
    error_message: str,
) -> None:
    session.add(
        SpaceSyncLog(
            space_id=space_pk,
            operation=operation,
            request_payload=request_payload,
            response_status=status_code if isinstance(status_code, int) and status_code > 0 else None,
            response_body=_body_to_text(body),
            error_message=error_message,
        )
    )


async def _call_apind(operation: str, space: Space) -> tuple[int, Any, dict[str, Any] | None]:
    if operation == "create":
        payload = api_and_d_mapper.our_space_to_api_and_d_create_payload(space)
        logger.info(
            "APind create request payload: space_pk=%s space_code=%s payload=%s",
            space.id,
            space.space_id,
            _body_to_text(_truncate_deep(payload, max_len=200)),
        )
        status_code, body = await api_and_d_client.create_space(payload)
        return status_code, body, payload
    if operation == "update":
        payload = api_and_d_mapper.our_space_to_api_and_d_update_payload(space)
        logger.info(
            "APind update request payload: space_pk=%s space_code=%s payload=%s",
            space.id,
            space.space_id,
            _body_to_text(_truncate_deep(payload, max_len=200)),
        )
        status_code, body = await api_and_d_client.update_space(space.space_id, payload)
        return status_code, body, payload
    status_code, body = await api_and_d_client.delete_space(space.space_id)
    return status_code, body, None


async def _call_apind_with_payload_override(
    operation: str,
    *,
    space: Space,
    payload_override: dict[str, Any],
) -> tuple[int, Any]:
    if operation == "create":
        return await api_and_d_client.create_space(payload_override)
    if operation == "update":
        return await api_and_d_client.update_space(space.space_id, payload_override)
    return -1, {"error": "payload_override는 create/update 동기화에서만 지원됩니다."}


def _is_success(operation: str, status_code: int) -> bool:
    if operation in {"create", "update"}:
        return status_code in {200, 201}
    if operation == "delete":
        return status_code in {200, 204, 404}
    return False


async def sync_space_to_apind(space_pk: int, *, force_operation: str | None = None, trigger: str = "manual") -> dict[str, Any]:
    """
    단일 공간을 APind로 동기화한다.
    - completed 공간: create/update
    - deleted 공간: delete
    - update 404 시 create fallback 1회 수행
    """
    async with AsyncSessionLocal() as session:
        space = await _load_space_for_sync(session, space_pk)
        if not space:
            return {"success": False, "space_id": space_pk, "code": "SPACE_NOT_FOUND", "content": "공간을 찾을 수 없습니다."}

        if space.deleted_at is None and space.status != "completed":
            space.apind_sync_status = SYNC_STATUS_SKIPPED
            space.apind_last_operation = "skip"
            space.apind_last_attempt_at = datetime.utcnow()
            space.apind_last_error = "공간 상태가 completed가 아니어서 APind 동기화를 건너뜀"
            await session.commit()
            return {
                "success": False,
                "space_id": space_pk,
                "space_code": space.space_id,
                "operation": "skip",
                "code": "SPACE_SYNC_SKIPPED",
                "content": "공간 상태가 completed가 아니라 동기화를 건너뛰었습니다.",
            }

        operation = _resolve_operation(space, force_operation)
        now = datetime.utcnow()
        space.apind_sync_status = SYNC_STATUS_RETRYING
        space.apind_last_attempt_at = now
        space.apind_last_operation = operation

        if operation in {"create", "update"}:
            try:
                if await _fill_missing_coordinate_before_sync(space):
                    await session.flush()
            except Exception as exc:
                logger.warning(
                    "APind sync coordinate fill exception: space_pk=%s space_code=%s error=%s",
                    space_pk,
                    space.space_id,
                    exc,
                )

        try:
            status_code, body, payload = await _call_apind(operation, space)
        except Exception as exc:
            error_message = f"APind sync exception: {exc}"
            space.apind_sync_status = SYNC_STATUS_FAILED
            space.apind_retry_count = int(space.apind_retry_count or 0) + 1
            space.apind_last_error = error_message
            await _record_failed_log(
                session,
                space_pk=space_pk,
                operation=operation,
                request_payload=None,
                status_code=-1,
                body=None,
                error_message=error_message,
            )
            await session.commit()
            logger.exception(
                "APind sync exception: space_pk=%s space_code=%s operation=%s trigger=%s",
                space_pk,
                space.space_id,
                operation,
                trigger,
            )
            return {
                "success": False,
                "space_id": space_pk,
                "space_code": space.space_id,
                "operation": operation,
                "status_code": -1,
                "code": "SPACE_SYNC_FAILED",
                "content": error_message,
            }

        # 업데이트 대상이 APind에 아직 없으면 생성으로 자동 전환
        if operation == "update" and status_code == 404 and force_operation is None:
            update_error = _extract_error_message(status_code, body, fallback="APind에 공간이 없어 업데이트할 수 없습니다.")
            await _record_failed_log(
                session,
                space_pk=space_pk,
                operation="update",
                request_payload=payload,
                status_code=status_code,
                body=body,
                error_message=update_error,
            )
            logger.warning(
                "APind update 404 -> create fallback: space_pk=%s space_code=%s trigger=%s",
                space_pk,
                space.space_id,
                trigger,
            )
            operation = "create"
            space.apind_last_operation = operation
            status_code, body, payload = await _call_apind(operation, space)

        # APind 임베딩 저장 제약(varchar(30))으로 실패하는 경우 URL 필드를 제거하고 1회 재시도
        if (
            operation in {"create", "update"}
            and not _is_success(operation, status_code)
            and isinstance(payload, dict)
            and _is_varchar_30_error(body)
            and payload.get("photo_url")
        ):
            first_error = _extract_error_message(status_code, body, fallback="APind 임베딩 저장 길이 제약 오류")
            await _record_failed_log(
                session,
                space_pk=space_pk,
                operation=operation,
                request_payload=payload,
                status_code=status_code,
                body=body,
                error_message=first_error,
            )
            sanitized_payload = _truncate_deep(dict(payload), max_len=30)
            sanitized_payload.pop("photo_url", None)
            logger.warning(
                "APind varchar(30) 제약 감지. payload 문자열 길이 축소(30) + photo_url 제거 후 재시도: space_pk=%s operation=%s trigger=%s",
                space_pk,
                operation,
                trigger,
            )
            status_code, body = await _call_apind_with_payload_override(
                operation,
                space=space,
                payload_override=sanitized_payload,
            )
            payload = sanitized_payload

        if _is_success(operation, status_code):
            if operation == "create" and isinstance(body, dict) and body.get("space_id"):
                space.space_id = str(body["space_id"])
            space.apind_sync_status = SYNC_STATUS_SYNCED
            space.apind_last_success_at = datetime.utcnow()
            space.apind_last_error = None
            space.apind_retry_count = 0
            await session.commit()
            logger.info(
                "APind sync success: space_pk=%s space_code=%s operation=%s status=%s trigger=%s",
                space_pk,
                space.space_id,
                operation,
                status_code,
                trigger,
            )
            return {
                "success": True,
                "space_id": space_pk,
                "space_code": space.space_id,
                "operation": operation,
                "status_code": status_code,
            }

        error_message = _extract_error_message(status_code, body)
        space.apind_sync_status = SYNC_STATUS_FAILED
        space.apind_retry_count = int(space.apind_retry_count or 0) + 1
        space.apind_last_error = error_message
        await _record_failed_log(
            session,
            space_pk=space_pk,
            operation=operation,
            request_payload=payload,
            status_code=status_code,
            body=body,
            error_message=error_message,
        )
        await session.commit()
        logger.error(
            "APind sync failed: space_pk=%s space_code=%s operation=%s status=%s trigger=%s error=%s body=%s",
            space_pk,
            space.space_id,
            operation,
            status_code,
            trigger,
            error_message,
            _body_to_text(body),
        )
        return {
            "success": False,
            "space_id": space_pk,
            "space_code": space.space_id,
            "operation": operation,
            "status_code": status_code,
            "code": "SPACE_SYNC_FAILED",
            "content": error_message,
        }


async def retry_abnormal_space_syncs(*, limit: int = 100, trigger: str = "retry_worker") -> dict[str, int]:
    """
    비정상 APind 동기화 상태(PENDING/FAILED/RETRYING) 공간을 재시도한다.
    """
    async with AsyncSessionLocal() as session:
        stmt = (
            select(Space.id)
            .where(
                Space.deleted_at.is_(None),
                Space.status == "completed",
                Space.apind_sync_status.in_([SYNC_STATUS_PENDING, SYNC_STATUS_FAILED, SYNC_STATUS_RETRYING]),
            )
            .order_by(Space.apind_last_attempt_at.asc().nullsfirst(), Space.id.asc())
            .limit(max(1, int(limit)))
        )
        space_ids = [int(v) for v in (await session.execute(stmt)).scalars().all()]

    total = len(space_ids)
    success = 0
    failed = 0
    skipped = 0
    for space_pk in space_ids:
        result = await sync_space_to_apind(space_pk, trigger=trigger)
        if result.get("success"):
            success += 1
        elif result.get("operation") == "skip":
            skipped += 1
        else:
            failed += 1

    return {"total": total, "success": success, "failed": failed, "skipped": skipped}
