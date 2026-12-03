"""
뱃지(Badge) CRUD + 내 뱃지함 API.
"""
from __future__ import annotations

from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.db import get_async_db
from app.models.badges import Badge, UserBadge
from app.routes.users import get_user_from_token
from app.schemas.badges import (
    BadgeAcceptRequest,
    BadgeFieldMappedItem,
    BadgeCreateRequest,
    BadgeListResponse,
    BadgePatchRequest,
    BadgeRecalculateResponse,
    BadgeResponse,
    BadgeVisibilityPatchRequest,
    MyBadgeEvidenceResponse,
    MyBadgeListResponse,
    MyBadgeMaintainConditionResponse,
    UserBadgeCardResponse,
)
from app.services.badge_policy_service import evaluate_award_and_notify_badges, upsert_default_badges

router = APIRouter(prefix="/badges")


BADGE_FIELD_LABELS_KO = {
    "recent_issue_free": "최근 활동 이슈 없음",
    "issue_count": "이슈 건수",
    "issue_event_ids": "이슈 발생 이벤트",
    "same_space_participation_min": "동일 공간 참여 최소 횟수",
    "space_id": "공간 ID",
    "event_ids": "대상 이벤트 ID",
    "spaces_checked": "확인한 공간 수",
    "recent_event_ids": "최근 활동 이벤트",
    "response_samples": "응답 샘플",
    "max_hours": "최대 응답 시간(시간)",
    "is_peer_member": "피어그룹 멤버 여부",
    "deliberation_activity_count": "숙의 활동 누적 수",
    "deliberation_participation_count": "피어 의견 제출 수",
    "deliberation_owner_review_count": "공간등록자 검토 수",
    "count": "해당 활동 횟수",
    "activity_event_count": "전체 활동 이벤트 수",
}


def _display_value_ko(value) -> str:
    if isinstance(value, bool):
        return "예" if value else "아니오"
    if isinstance(value, list):
        return "없음" if not value else f"{len(value)}건"
    if value is None:
        return "없음"
    return str(value)


def _derive_current_value_from_evidence(key: str, evidence: dict) -> object | None:
    if key == "recent_issue_free":
        issue_count = evidence.get("issue_count")
        if isinstance(issue_count, int):
            return issue_count == 0
        issue_event_ids = evidence.get("issue_event_ids")
        if isinstance(issue_event_ids, list):
            return len(issue_event_ids) == 0
        return None
    return evidence.get(key)


def _map_maintain_condition_items(maintain_condition: dict, evidence: dict) -> list[BadgeFieldMappedItem]:
    items: list[BadgeFieldMappedItem] = []
    for key, expected_value in (maintain_condition or {}).items():
        current_value = _derive_current_value_from_evidence(key, evidence or {})
        matched = (current_value == expected_value) if current_value is not None else None
        items.append(
            BadgeFieldMappedItem(
                key=key,
                label_ko=BADGE_FIELD_LABELS_KO.get(key, key),
                value=current_value,
                value_ko=_display_value_ko(current_value),
                expected_value=expected_value,
                expected_value_ko=_display_value_ko(expected_value),
                matched=matched,
                note="유지 조건 판단용 필드",
            )
        )
    return items


def _map_evidence_items(evidence: dict) -> list[BadgeFieldMappedItem]:
    items: list[BadgeFieldMappedItem] = []
    for key, value in (evidence or {}).items():
        items.append(
            BadgeFieldMappedItem(
                key=key,
                label_ko=BADGE_FIELD_LABELS_KO.get(key, key),
                value=value,
                value_ko=_display_value_ko(value),
                note="획득 근거(로그/집계) 필드",
            )
        )
    return items


def _badge_to_response(row: Badge) -> BadgeResponse:
    return BadgeResponse(
        id=row.id,
        code=row.code,
        badge_name=row.badge_name,
        category=row.category,
        description=row.description,
        condition=row.condition if isinstance(row.condition, dict) else None,
        maintain_condition=row.maintain_condition if isinstance(row.maintain_condition, dict) else None,
        system_benefits=row.system_benefits if isinstance(row.system_benefits, dict) else None,
        governance_benefits=row.governance_benefits if isinstance(row.governance_benefits, dict) else None,
        image=row.image,
        is_active=row.is_active,
    )


def _user_badge_to_card(user_badge: UserBadge, badge: Badge) -> UserBadgeCardResponse:
    return UserBadgeCardResponse(
        user_badge_id=user_badge.id,
        badge_id=badge.id,
        badge_code=badge.code,
        badge_name=badge.badge_name,
        category=badge.category,
        image=badge.image,
        earned_at=user_badge.earned_at.isoformat() if user_badge.earned_at else (user_badge.created_at.isoformat() if user_badge.created_at else None),
        is_visible_on_profile=user_badge.is_visible_on_profile,
        status=user_badge.status,
        maintain_condition=badge.maintain_condition if isinstance(badge.maintain_condition, dict) else None,
        evidence=user_badge.evidence if isinstance(user_badge.evidence, dict) else None,
        system_benefits=badge.system_benefits if isinstance(badge.system_benefits, dict) else None,
        governance_benefits=badge.governance_benefits if isinstance(badge.governance_benefits, dict) else None,
    )


@router.post(
    "/seed-defaults",
    response_model=BadgeListResponse,
    description="[Badge Admin][BE_INTERNAL] 정책 기본 10종 배지를 생성/동기화합니다. 운영/마이그레이션용으로 FE 앱에서 직접 호출하지 않습니다.",
    openapi_extra={"summary": "기본 배지 시드", "x-summary-kr": "기본 배지 시드", "x-client-scope": "BE_INTERNAL"},
)
async def seed_default_badges(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        rows = await upsert_default_badges(session)
        await session.commit()
        return BadgeListResponse(items=[_badge_to_response(row) for row in rows], total_count=len(rows))
    raise HTTPException(status_code=500, detail={"code": "BADGE_SEED_FAILED", "content": "기본 배지 시드 중 오류가 발생했습니다."})


@router.get(
    "",
    response_model=BadgeListResponse,
    description="[뱃지함] 배지 카탈로그(획득 가능한 배지 목록) 조회 API.",
    openapi_extra={"summary": "배지 목록 조회", "x-summary-kr": "배지 목록 조회", "x-client-scope": "FE"},
)
async def list_badges(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        stmt = select(Badge).where(Badge.deleted_at.is_(None)).order_by(Badge.id.asc())
        result = await session.execute(stmt)
        rows = list(result.scalars().all())
        return BadgeListResponse(items=[_badge_to_response(row) for row in rows], total_count=len(rows))
    raise HTTPException(status_code=500, detail={"code": "BADGE_FETCH_FAILED", "content": "배지 목록 조회 중 오류가 발생했습니다."})


@router.post(
    "",
    response_model=BadgeResponse,
    status_code=201,
    description="[Badge Admin][BE_INTERNAL] 배지 CRUD - 생성. 운영자/백오피스 전용입니다.",
    openapi_extra={"summary": "배지 생성", "x-summary-kr": "배지 생성", "x-client-scope": "BE_INTERNAL"},
)
async def create_badge(
    request: BadgeCreateRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        exists_stmt = select(Badge).where(Badge.code == request.code, Badge.deleted_at.is_(None))
        exists_result = await session.execute(exists_stmt)
        if exists_result.scalar_one_or_none() is not None:
            raise HTTPException(status_code=409, detail={"code": "BADGE_CODE_EXISTS", "content": "이미 존재하는 배지 코드입니다."})

        row = Badge(
            code=request.code,
            badge_name=request.badge_name,
            category=request.category,
            description=request.description,
            condition=request.condition,
            maintain_condition=request.maintain_condition,
            system_benefits=request.system_benefits,
            governance_benefits=request.governance_benefits,
            image=request.image,
            is_active=request.is_active,
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return _badge_to_response(row)
    raise HTTPException(status_code=500, detail={"code": "BADGE_CREATE_FAILED", "content": "배지 생성 중 오류가 발생했습니다."})


@router.get(
    "/id/{badge_id}",
    response_model=BadgeResponse,
    description="[Badge Admin][BE_INTERNAL] 배지 CRUD - 단건 조회. 운영자/백오피스 전용입니다.",
    openapi_extra={"summary": "배지 단건 조회", "x-summary-kr": "배지 단건 조회", "x-client-scope": "BE_INTERNAL"},
)
async def get_badge(
    badge_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        stmt = select(Badge).where(Badge.id == badge_id, Badge.deleted_at.is_(None))
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "BADGE_NOT_FOUND", "content": "배지를 찾을 수 없습니다."})
        return _badge_to_response(row)
    raise HTTPException(status_code=500, detail={"code": "BADGE_FETCH_FAILED", "content": "배지 조회 중 오류가 발생했습니다."})


@router.patch(
    "/id/{badge_id}",
    response_model=BadgeResponse,
    description="[Badge Admin][BE_INTERNAL] 배지 CRUD - 수정. 운영자/백오피스 전용입니다.",
    openapi_extra={"summary": "배지 수정", "x-summary-kr": "배지 수정", "x-client-scope": "BE_INTERNAL"},
)
async def patch_badge(
    badge_id: int,
    request: BadgePatchRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        stmt = select(Badge).where(Badge.id == badge_id, Badge.deleted_at.is_(None))
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "BADGE_NOT_FOUND", "content": "배지를 찾을 수 없습니다."})
        for field in (
            "badge_name",
            "category",
            "description",
            "condition",
            "maintain_condition",
            "system_benefits",
            "governance_benefits",
            "image",
            "is_active",
        ):
            value = getattr(request, field)
            if value is not None:
                setattr(row, field, value)
        await session.commit()
        await session.refresh(row)
        return _badge_to_response(row)
    raise HTTPException(status_code=500, detail={"code": "BADGE_PATCH_FAILED", "content": "배지 수정 중 오류가 발생했습니다."})


@router.delete(
    "/id/{badge_id}",
    description="[Badge Admin][BE_INTERNAL] 배지 CRUD - 삭제(소프트 삭제). 운영자/백오피스 전용입니다.",
    openapi_extra={"summary": "배지 삭제", "x-summary-kr": "배지 삭제", "x-client-scope": "BE_INTERNAL"},
)
async def delete_badge(
    badge_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    async for session in get_async_db():
        stmt = select(Badge).where(Badge.id == badge_id, Badge.deleted_at.is_(None))
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "BADGE_NOT_FOUND", "content": "배지를 찾을 수 없습니다."})
        row.deleted_at = datetime.utcnow()
        await session.commit()
        return {"success": True}
    raise HTTPException(status_code=500, detail={"code": "BADGE_DELETE_FAILED", "content": "배지 삭제 중 오류가 발생했습니다."})


@router.post(
    "/me/recalculate",
    response_model=BadgeRecalculateResponse,
    description="[Trust Proof/Action] 사용자 행동 로그를 정책 기준으로 집계해 뱃지를 자동 부여합니다.",
    openapi_extra={"summary": "내 배지 재계산", "x-summary-kr": "내 배지 재계산", "x-client-scope": "FE"},
)
async def recalculate_my_badges(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        newly_awarded_codes = await evaluate_award_and_notify_badges(
            session,
            user_id,
            trigger="manual_recalculate",
            strict=True,
        )

        await session.commit()

        total_stmt = select(UserBadge).where(UserBadge.user_id == user_id, UserBadge.deleted_at.is_(None), UserBadge.status == "EARNED")
        total_result = await session.execute(total_stmt)
        total_count = len(list(total_result.scalars().all()))
        return BadgeRecalculateResponse(checked_user_id=user_id, newly_awarded_codes=newly_awarded_codes, awarded_total_count=total_count)
    raise HTTPException(status_code=500, detail={"code": "BADGE_RECALCULATE_FAILED", "content": "배지 재계산 중 오류가 발생했습니다."})


@router.get(
    "/me",
    response_model=MyBadgeListResponse,
    description="[Profile 뱃지함] 내가 획득한 배지 리스트 조회. 카드 표시용 유지조건/획득근거/프로필표시값 포함.",
    openapi_extra={"summary": "내 뱃지함 조회", "x-summary-kr": "내 뱃지함 조회", "x-client-scope": "FE"},
)
async def get_my_badges(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        stmt = (
            select(UserBadge, Badge)
            .join(Badge, UserBadge.badge_id == Badge.id)
            .where(
                UserBadge.user_id == user_id,
                UserBadge.deleted_at.is_(None),
                Badge.deleted_at.is_(None),
                UserBadge.status.in_(["EARNED", "PENDING_ACCEPTANCE"]),
            )
            .order_by(UserBadge.created_at.desc())
        )
        result = await session.execute(stmt)
        rows = result.all()
        items: List[UserBadgeCardResponse] = [_user_badge_to_card(user_badge, badge) for user_badge, badge in rows]
        total_earned_count = sum(1 for user_badge, _badge in rows if user_badge.status == "EARNED")
        total_pending_count = sum(1 for user_badge, _badge in rows if user_badge.status == "PENDING_ACCEPTANCE")
        return MyBadgeListResponse(total_earned_count=total_earned_count, total_pending_count=total_pending_count, items=items)
    raise HTTPException(status_code=500, detail={"code": "MY_BADGE_FETCH_FAILED", "content": "내 뱃지 조회 중 오류가 발생했습니다."})


@router.patch(
    "/me/{user_badge_id}/accept",
    response_model=UserBadgeCardResponse,
    deprecated=True,
    description=(
        "[Deprecated][Profile 뱃지함] 과거 수락 대기 배지를 보유 중 상태로 전환하던 하위호환 API입니다. "
        "현재 화면 기획에서는 배지 수락 플로우를 사용하지 않으며, 배지는 조건 충족 시 자동으로 EARNED 처리되고 프로필에 표시됩니다. "
        "FE는 신규 구현에서 이 API를 호출하지 말고 GET /api/badges/me 결과를 그대로 표시하세요."
    ),
    openapi_extra={
        "summary": "내 배지 수락(deprecated)",
        "x-summary-kr": "내 배지 수락(deprecated)",
        "x-client-scope": "FE",
        "x-screen-id": "Deprecated/Profile/Badge accept",
        "x-deprecated-reason": "260522 기준 현재 화면 기획에서 배지 수락 플로우가 제거되어 배지는 자동 획득 처리됩니다.",
    },
)
async def accept_my_badge(
    user_badge_id: int,
    request: BadgeAcceptRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        stmt = (
            select(UserBadge, Badge)
            .join(Badge, UserBadge.badge_id == Badge.id)
            .where(
                UserBadge.id == user_badge_id,
                UserBadge.user_id == user_id,
                UserBadge.deleted_at.is_(None),
                Badge.deleted_at.is_(None),
            )
        )
        result = await session.execute(stmt)
        row = result.first()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "USER_BADGE_NOT_FOUND", "content": "내 배지를 찾을 수 없습니다."})

        user_badge, badge = row
        if user_badge.status == "REVOKED":
            raise HTTPException(status_code=409, detail={"code": "BADGE_REVOKED", "content": "회수된 배지는 수락할 수 없습니다."})

        if user_badge.status != "EARNED":
            user_badge.status = "EARNED"
            user_badge.earned_at = user_badge.earned_at or datetime.utcnow()
            user_badge.revoked_at = None
        user_badge.is_visible_on_profile = request.is_visible_on_profile

        await session.commit()
        await session.refresh(user_badge)
        return _user_badge_to_card(user_badge, badge)
    raise HTTPException(status_code=500, detail={"code": "MY_BADGE_ACCEPT_FAILED", "content": "배지 수락 중 오류가 발생했습니다."})


@router.patch(
    "/me/{user_badge_id}/visibility",
    response_model=UserBadgeCardResponse,
    description="[Profile 뱃지함] 카드의 '프로필에 표시' 토글 API.",
    openapi_extra={"summary": "내 배지 표시 여부 변경", "x-summary-kr": "내 배지 표시 여부 변경"},
)
async def patch_my_badge_visibility(
    user_badge_id: int,
    request: BadgeVisibilityPatchRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        stmt = (
            select(UserBadge, Badge)
            .join(Badge, UserBadge.badge_id == Badge.id)
            .where(
                UserBadge.id == user_badge_id,
                UserBadge.user_id == user_id,
                UserBadge.deleted_at.is_(None),
                Badge.deleted_at.is_(None),
            )
        )
        result = await session.execute(stmt)
        row = result.first()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "USER_BADGE_NOT_FOUND", "content": "내 배지를 찾을 수 없습니다."})
        user_badge, badge = row
        user_badge.is_visible_on_profile = request.is_visible_on_profile
        await session.commit()
        await session.refresh(user_badge)
        return _user_badge_to_card(user_badge, badge)
    raise HTTPException(status_code=500, detail={"code": "MY_BADGE_VISIBILITY_PATCH_FAILED", "content": "배지 표시 변경 중 오류가 발생했습니다."})


@router.get(
    "/me/{user_badge_id}/maintain-condition",
    response_model=MyBadgeMaintainConditionResponse,
    description="[뱃지함 카드 버튼] 유지 조건 보기",
    openapi_extra={
        "summary": "내 배지 유지 조건 조회",
        "x-summary-kr": "내 배지 유지 조건 조회",
        "responses": {
            "200": {
                "content": {
                    "application/json": {
                        "example": {
                            "badge_id": 1,
                            "badge_code": "LOCAL_REGULAR",
                            "badge_name": "우리동네 단골",
                            "maintain_condition_raw": {"recent_issue_free": True},
                            "maintain_condition_items": [
                                {
                                    "key": "recent_issue_free",
                                    "label_ko": "최근 활동 이슈 없음",
                                    "value": True,
                                    "value_ko": "예",
                                    "expected_value": True,
                                    "expected_value_ko": "예",
                                    "matched": True,
                                    "note": "유지 조건 판단용 필드",
                                }
                            ],
                        }
                    }
                }
            }
        },
    },
)
async def get_my_badge_maintain_condition(
    user_badge_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        stmt = (
            select(UserBadge, Badge)
            .join(Badge, UserBadge.badge_id == Badge.id)
            .where(UserBadge.id == user_badge_id, UserBadge.user_id == user_id, UserBadge.deleted_at.is_(None), Badge.deleted_at.is_(None))
        )
        result = await session.execute(stmt)
        row = result.first()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "USER_BADGE_NOT_FOUND", "content": "내 배지를 찾을 수 없습니다."})
        user_badge, badge = row
        maintain_condition_raw = badge.maintain_condition if isinstance(badge.maintain_condition, dict) else {}
        evidence_raw = user_badge.evidence if isinstance(user_badge.evidence, dict) else {}
        return MyBadgeMaintainConditionResponse(
            badge_id=badge.id,
            badge_code=badge.code,
            badge_name=badge.badge_name,
            maintain_condition_raw=maintain_condition_raw,
            maintain_condition_items=_map_maintain_condition_items(maintain_condition_raw, evidence_raw),
        )
    raise HTTPException(status_code=500, detail={"code": "MY_BADGE_MAINTAIN_FETCH_FAILED", "content": "유지 조건 조회 중 오류가 발생했습니다."})


@router.get(
    "/me/{user_badge_id}/evidence",
    response_model=MyBadgeEvidenceResponse,
    description="[뱃지함 카드 버튼] 획득 근거 보기(Receipts & Logs)",
    openapi_extra={
        "summary": "내 배지 획득 근거 조회",
        "x-summary-kr": "내 배지 획득 근거 조회",
        "responses": {
            "200": {
                "content": {
                    "application/json": {
                        "example": {
                            "badge_id": 1,
                            "badge_code": "LOCAL_REGULAR",
                            "badge_name": "우리동네 단골",
                            "evidence_raw": {"space_id": 12, "event_ids": [101, 87, 77], "issue_count": 0},
                            "evidence_items": [
                                {
                                    "key": "space_id",
                                    "label_ko": "공간 ID",
                                    "value": 12,
                                    "value_ko": "12",
                                    "expected_value": None,
                                    "expected_value_ko": None,
                                    "matched": None,
                                    "note": "획득 근거(로그/집계) 필드",
                                },
                                {
                                    "key": "event_ids",
                                    "label_ko": "대상 이벤트 ID",
                                    "value": [101, 87, 77],
                                    "value_ko": "3건",
                                    "expected_value": None,
                                    "expected_value_ko": None,
                                    "matched": None,
                                    "note": "획득 근거(로그/집계) 필드",
                                },
                            ],
                        }
                    }
                }
            }
        },
    },
)
async def get_my_badge_evidence(
    user_badge_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    async for session in get_async_db():
        stmt = (
            select(UserBadge, Badge)
            .join(Badge, UserBadge.badge_id == Badge.id)
            .where(UserBadge.id == user_badge_id, UserBadge.user_id == user_id, UserBadge.deleted_at.is_(None), Badge.deleted_at.is_(None))
        )
        result = await session.execute(stmt)
        row = result.first()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "USER_BADGE_NOT_FOUND", "content": "내 배지를 찾을 수 없습니다."})
        user_badge, badge = row
        evidence_raw = user_badge.evidence if isinstance(user_badge.evidence, dict) else {}
        return MyBadgeEvidenceResponse(
            badge_id=badge.id,
            badge_code=badge.code,
            badge_name=badge.badge_name,
            evidence_raw=evidence_raw,
            evidence_items=_map_evidence_items(evidence_raw),
        )
    raise HTTPException(status_code=500, detail={"code": "MY_BADGE_EVIDENCE_FETCH_FAILED", "content": "획득 근거 조회 중 오류가 발생했습니다."})
