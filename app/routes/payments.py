from app.services import provider_management_service as provider_management
import hashlib
import uuid
from datetime import datetime, time, timedelta

from app.services.moderation_core import policy_lock, assert_transaction_allowed

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, BackgroundTasks
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.db import get_async_db
from app.config.base_config import config
from app.i18n.messages import normalize_locale
from app.models.events import Event
from app.models.event_deliberations import EventDeliberation
from app.models.event_participants import EventParticipant
from app.models.event_payments import EventPayment
from app.routes.users import get_user_from_token
from app.schemas.notifications import PushNotificationType
from app.schemas.event_payments import (
    ExternalPaymentDetailResponse,
    ExternalPaymentEventItemResponse,
    ExternalPaymentLookupResponse,
    EventPaymentCancelPreviewResponse,
    EventPaymentCancelRequest,
    EventPaymentCancelResponse,
    EventPaymentAccessStatusResponse,
    EventPaymentBypassCompleteRequest,
    EventPaymentConfirmRequest,
    EventPaymentCreateResponse,
    EventPaymentPatchRequest,
    EventPaymentQuoteResponseBody,
    EventPaymentResponse,
    MyPaymentListItemResponse,
    MyPaymentListResponse,
)
from app.services.event_payment_service import (
    EXTERNAL_PAYMENT_GUIDE,
    apply_quote_to_payment,
    assert_payment_access_allowed,
    build_event_payment_quote,
    create_event_payment,
    get_payment_by_event,
    get_payment_by_participant,
    get_payment_context_by_event_id,
    get_payment_context_by_participant_id,
    get_payment_context_by_payment_id,
    payment_to_response,
    validate_payment_step,
    validate_payment_submission,
)
from app.services.external_payment_client import prepare_external_payment
from app.services.external_payment_client import confirm_external_payment
from app.services.external_payment_client import get_external_payment_by_order_id
from app.services.external_payment_client import cancel_external_payment
from app.services.external_payment_error_mapper import map_external_payment_error
from app.services.event_lifecycle_service import (
    EVENT_LIFECYCLE_CANCELLED,
    EVENT_LIFECYCLE_FAILED,
    EVENT_LIFECYCLE_PAYMENT_COMPLETED,
    EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS,
    EVENT_LIFECYCLE_PAYMENT_PENDING,
)
from app.services.did_business_service import create_contract_and_issue_usage_proof, revoke_usage_proof
from app.services.event_entry_notice_service import (
    cancel_scheduled_event_entry_notices,
    enqueue_event_entry_notices_for_confirmed_users,
)
from app.services.event_operational_notification_service import (
    enqueue_event_auto_approved_notifications,
    enqueue_event_payment_completed_notification,
)
from app.services.push_notification_service import enqueue_push_notification
from app.services.space_calendar_service import CalendarConflictError, create_event_occupancy, release_event_occupancy
from app.utils.timezone_utils import event_window_from_legacy_kst, utc_now_naive

router = APIRouter(prefix="/payments")

PAYMENT_ERROR_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "detail": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "example": "PAYMENT_NOT_AVAILABLE"},
                "content": {"type": "string", "example": "정책상 승인 완료된 이벤트만 결제 페이지에 진입할 수 있습니다."},
            },
        }
    },
}


def _utc_now_iso_z() -> str:
    return f"{utc_now_naive().isoformat()}Z"


def _space_conflict_refund_key(order_id: str) -> str:
    digest = hashlib.sha256(f"space-conflict-refund:{order_id}".encode()).digest()
    return str(uuid.UUID(bytes=digest[:16], version=4))


async def _create_occupancy_or_raise(db: AsyncSession, event: Event, *, user_id: int) -> None:
    await assert_transaction_allowed(db, int(event.id), int(user_id))
    try:
        await create_event_occupancy(db, event=event, user_id=user_id)
    except CalendarConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYMENT_SPACE_TIME_CONFLICT",
                "content": "결제 완료 직전 다른 예약이 확정되어 해당 시간은 더 이상 예약할 수 없습니다.",
                "conflict_entry_id": exc.conflict.entry.id if exc.conflict.entry else None,
                "conflict_event_id": exc.conflict.event.id if exc.conflict.event else None,
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "PAYMENT_SPACE_SCHEDULE_INVALID", "content": "공간 운영 시간 또는 예약 일정이 유효하지 않습니다."},
        ) from exc


async def _refund_after_payment_conflict(
    db: AsyncSession,
    *,
    payment: EventPayment,
    event: Event,
    reason: str,
) -> bool:
    """A PG confirmation can win after another payment has occupied the slot. Refund it immediately."""
    status_code, body, request_meta = await cancel_external_payment(
        order_id=payment.payment_reference,
        cancel_reason=reason,
        cancel_amount=int(round(float(payment.final_amount or 0))),
        idempotency_key=_space_conflict_refund_key(payment.payment_reference),
    )
    payload = dict(payment.external_payment_payload) if isinstance(payment.external_payment_payload, dict) else {}
    payload["automatic_space_conflict_refund"] = {
        "request": request_meta,
        "refund_reference": str(_space_conflict_refund_key(payment.payment_reference)),
        "response_status": status_code,
        "response_body": body if isinstance(body, dict) else {"raw": body},
    }
    payment.external_payment_payload = payload
    if 200 <= status_code < 300:
        await provider_management.record_refund(db, payment, payment.final_amount,
            str(_space_conflict_refund_key(payment.payment_reference)), payload["automatic_space_conflict_refund"])
        payment.status = "CANCELLED"
        payment.current_step = "payment_detail"
        event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED
        event.status = "cancelled"
        await release_event_occupancy(db, int(event.id))
        return True
    payment.status = "FAILED"
    event.lifecycle_status = EVENT_LIFECYCLE_FAILED
    return False


def _assert_payment_bypass_enabled() -> None:
    if config.PAYMENT_BYPASS_COMPLETION_ENABLED:
        return
    raise HTTPException(
        status_code=403,
        detail={
            "code": "PAYMENT_BYPASS_DISABLED",
            "content": "현재 환경에서는 결제 우회 완료 처리가 허용되어 있지 않습니다.",
        },
    )


def _apply_bypass_completion_to_payment(
    *,
    payment: EventPayment,
    event: Event,
    reason: str | None = None,
    signature_file_key: str | None = None,
    external_payment_code: str | None = None,
) -> None:
    now_iso = _utc_now_iso_z()
    previous_status = payment.status
    previous_step = payment.current_step
    previous_payment_code = payment.external_payment_code
    previous_lifecycle_status = event.lifecycle_status
    bypass_code = external_payment_code or f"BYPASS-{payment.id}"
    payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
    payload["provider"] = "web_demo_bypass"
    payload["web_payment_bypass"] = {
        "requested_at": now_iso,
        "reason": reason or "WEB_PAYMENT_NOT_INTEGRATED",
        "previous_status": previous_status,
        "previous_step": previous_step,
        "previous_payment_code": previous_payment_code,
        "previous_event_lifecycle_status": previous_lifecycle_status,
        "response_status": 200,
        "response_body": {
            "status": "BYPASSED",
            "payment_code": bypass_code,
            "message": "웹/해외 시연용으로 외부 PG 결제 단계를 생략하고 완료 처리했습니다.",
        },
    }
    payload["message"] = "웹/해외 시연용 결제 우회 완료 처리"
    payment.external_payment_payload = payload
    payment.external_payment_code = bypass_code
    payment.status = "COMPLETED"
    payment.current_step = "payment_detail"
    if not payment.signature_file_key:
        payment.signature_file_key = signature_file_key or f"demo/payment-bypass/event-{event.id}/signature-placeholder.txt"
    event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_COMPLETED


def _is_web_demo_bypass_payment(payment: EventPayment) -> bool:
    payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
    return payload.get("provider") == "web_demo_bypass" or isinstance(payload.get("web_payment_bypass"), dict)


def _should_refresh_payment_quote(payment: EventPayment) -> bool:
    if payment.status == "DRAFT":
        return True
    return payment.status == "PAYMENT_CREATED" and not payment.external_payment_code


async def _refresh_payment_quote_if_needed(
    db: AsyncSession,
    payment: EventPayment,
    event: Event,
    user,
    space,
) -> None:
    if not _should_refresh_payment_quote(payment):
        return
    apply_quote_to_payment(payment, build_event_payment_quote(event, user, space))
    await db.commit()
    await db.refresh(payment)


def _payment_detail_response(payment: EventPayment, event: Event, user, space, *, locale: str) -> EventPaymentResponse:
    if _should_refresh_payment_quote(payment):
        # Keep the quote preview off the session-managed row. Flushing a GET
        # takes the payment row lock before the policy trigger's advisory lock.
        preview = EventPayment(**payment.to_dict())
        quote = build_event_payment_quote(
            event,
            user,
            space,
            credit_options_override={
                "self_assessment_credit_opt_in": bool(payment.self_assessment_credit_opt_in),
                "peer_verification_credit_opt_in": bool(payment.peer_verification_credit_opt_in),
            },
        )
        apply_quote_to_payment(preview, quote)
        payment = preview
    return payment_to_response(payment, event, space, locale=locale)


EVENT_PAYMENT_RESPONSE_EXAMPLE = {
    "id": 17,
    "event_id": 34,
    "event_participant_id": None,
    "user_id": 5,
    "payment_reference": "EVT-34-5-1719300012",
    "status": "PAYMENT_CREATED",
    "current_step": "external_payment",
    "currency": "KRW",
    "quote": {
        "base_amount": 30000,
        "level_discount_rate": 2,
        "level_discount_rate_ratio": 0.02,
        "level_discount_rate_label": "2%",
        "level_discount_amount": 600,
        "risk_surcharge_rate": 2,
        "risk_surcharge_rate_ratio": 0.02,
        "risk_surcharge_rate_label": "2%",
        "risk_surcharge_amount": 600,
        "community_operation_fee_rate": 14,
        "community_operation_fee_rate_ratio": 0.14,
        "community_operation_fee_rate_label": "14%",
        "community_operation_fee_amount": 4200,
        "risk_reduction_discount_amount": 600,
        "expected_credit_amount": 600,
        "deposit_amount": 0,
        "final_amount": 33600,
        "currency": "KRW",
        "risk_label": "Medium",
        "note": "정책 v0.2 공식(기본요금, 레벨 할인, 14% 운영비, 초기 리스크 추가요금, 위험 점수에 따른 할인) 기준 견적입니다.",
        "refund_policy_summary": "시작 24시간 전까지 전액 환불, 시작 24시간 이내 또는 시작 후 환불 불가 정책 기준으로 계산됩니다.",
        "breakdown": {
            "duration_hours": 2,
            "duration_days": 1,
            "expected_participants": 20,
            "level_discount": {"rate": 2, "rate_ratio": 0.02, "rate_label": "2%", "amount": -600},
            "risk_surcharge": {"rate": 2, "rate_ratio": 0.02, "rate_label": "2%", "amount": 600, "label": "Medium"},
            "community_operation_fee": {"rate": 14, "rate_ratio": 0.14, "rate_label": "14%", "amount": 4200},
            "expected_credit": {"amount": -600, "label": "위험 점수에 따른 할인", "status": "APPLIED"},
            "risk_reduction_discount": {"amount": -600, "label": "위험 점수에 따른 할인", "status": "APPLIED"},
            "risk_reduction": {
                "initial_risk_score": 60,
                "initial_risk_level": "Medium",
                "initial_risk_surcharge_amount": 600,
                "risk_reduction_score": -20,
                "residual_risk_score": 40,
                "residual_risk_level": "Low",
                "residual_risk_surcharge_amount": 0,
            },
            "deposit": {"amount": 0, "status": "NOT_APPLIED"},
            "final_amount": 33600,
        },
    },
    "self_assessment_credit_opt_in": True,
    "peer_verification_credit_opt_in": False,
    "operation_checks": [{"term_id": 8, "checked": True}],
    "agreed_term_ids": [8, 9],
    "signature_file_key": "files/images/20260423/signature.png",
    "external_payment_code": "20260423120000abc123",
    "external_payment_guide": "외부 결제 단계에서 PG 승인 완료 시 결제 상태가 COMPLETED로 갱신됩니다.",
    "external_payment_todo": "외부 결제 단계에서 PG 승인 완료 시 결제 상태가 COMPLETED로 갱신됩니다.",
    "completed_at": None,
    "event_summary": {
        "event_id": 34,
        "title": "컨퍼런스 테스트",
        "activity_date": "2026-04-24",
        "time_slots": ["10:00-12:00"],
        "expected_participants": 20,
        "space_id": 21,
        "space_name": "프린트아웃 3층",
        "space_address": "서울 성동구 성수동 1가",
        "space_images": [
            {
                "type": "image",
                "key": "files/space_image/21/main.jpg",
                "url": "https://example-bucket.s3.ap-northeast-2.amazonaws.com/files/space_image/21/main.jpg",
            }
        ],
        "space_image": "files/space_image/21/main.jpg",
    },
    "created_at": "2026-04-23T10:00:00",
    "updated_at": "2026-04-23T10:01:00",
}


def _parse_event_start_at(event: Event) -> datetime | None:
    if event.activity_start_at:
        return event.activity_start_at
    window = event_window_from_legacy_kst(event.activity_date, event.start_time, event.activity_end_date, event.end_time)
    if window:
        return window[0]
    try:
        event_date = datetime.strptime(str(event.activity_date), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    try:
        event_time = datetime.strptime(str(event.start_time), "%H:%M").time() if event.start_time else time(0, 0)
    except (TypeError, ValueError):
        event_time = time(0, 0)
    return datetime.combine(event_date, event_time)


def _calculate_cancel_policy(event: Event, payment_amount: float, *, now: datetime | None = None) -> dict[str, object]:
    """
    기획 확정 정책: 시작 24시간 전까지 전액 환불, 시작 임박(24시간 이내) 또는 시작 이후 환불 불가.
    """
    now = now or utc_now_naive()
    event_start_at = _parse_event_start_at(event)
    if event_start_at is not None and now <= event_start_at - timedelta(hours=24):
        return {
            "cancel_fee_amount": 0.0,
            "refund_amount": round(payment_amount, 2),
            "refund_policy_code": "BEFORE_DEADLINE_FULL_REFUND",
            "refund_policy_label": "시작 24시간 전 전액 환불",
            "refund_policy_summary": "이벤트 시작 24시간 전까지 취소하면 전액 환불됩니다.",
            "event_start_at": event_start_at,
        }
    return {
        "cancel_fee_amount": round(payment_amount, 2),
        "refund_amount": 0.0,
        "refund_policy_code": "LATE_OR_STARTED_NO_REFUND",
        "refund_policy_label": "임박/시작 후 환불 불가",
        "refund_policy_summary": "이벤트 시작 24시간 이내 또는 시작 이후 취소는 환불되지 않습니다.",
        "event_start_at": event_start_at,
    }


@router.get(
    "/me",
    response_model=MyPaymentListResponse,
    openapi_extra={"summary": "내 결제 내역 목록 조회", "x-summary-kr": "내 결제 내역 목록 조회"},
)
async def list_my_payments(
    limit: int = Query(20, ge=1, le=100, description="페이지 크기"),
    offset: int = Query(0, ge=0, description="페이지 오프셋"),
    status: str | None = Query(
        None,
        description="결제 상태 필터(optional). DRAFT | PAYMENT_CREATED | COMPLETED | FAILED | CANCELLED",
    ),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    로그인한 사용자의 결제 내역 목록을 조회합니다.
    결제 카드 화면에서 바로 사용할 수 있도록 이벤트/공간/일정/금액/상태를 함께 반환합니다.
    """
    user_id = int(user_data["user_id"])

    total_stmt = select(func.count()).select_from(EventPayment).where(
        EventPayment.user_id == user_id,
        EventPayment.deleted_at.is_(None),
    )
    if status:
        total_stmt = total_stmt.where(EventPayment.status == status)
    total_result = await db.execute(total_stmt)
    total_count = int(total_result.scalar() or 0)

    stmt = (
        select(EventPayment)
        .where(
            EventPayment.user_id == user_id,
            EventPayment.deleted_at.is_(None),
        )
        .options(
            selectinload(EventPayment.event).selectinload(Event.space),
        )
        .order_by(EventPayment.created_at.desc(), EventPayment.id.desc())
        .limit(limit)
        .offset(offset)
    )
    if status:
        stmt = stmt.where(EventPayment.status == status)

    result = await db.execute(stmt)
    rows = result.scalars().all()

    items: list[MyPaymentListItemResponse] = []
    for payment in rows:
        event = payment.event
        if event is None or event.space is None:
            continue
        time_label = ", ".join(event.time_slots or []) if event.time_slots else (
            f"{event.start_time or ''}~{event.end_time or ''}".strip("~") or None
        )
        completed_at = getattr(payment, "completed_at", None)
        payment_date = completed_at or (payment.updated_at if payment.status == "COMPLETED" else None) or payment.updated_at or payment.created_at
        items.append(
            MyPaymentListItemResponse(
                payment_id=payment.id,
                event_id=payment.event_id,
                event_participant_id=payment.event_participant_id,
                event_title=event.title,
                space_name=event.space.name,
                activity_date=event.activity_date,
                time_label=time_label,
                status=payment.status,
                final_amount=float(payment.final_amount or 0),
                currency=payment.currency,
                payment_date=payment_date,
                created_at=payment.created_at,
                updated_at=payment.updated_at,
            )
        )

    return MyPaymentListResponse(items=items, total_count=total_count, limit=limit, offset=offset)


@router.get(
    "/events/{event_id}/quote",
    response_model=EventPaymentQuoteResponseBody,
    description="이벤트 제안자 결제 견적 조회 API. 숙의 완료 또는 숙의 없이 승인 완료된 이벤트에 대해 event_id 기준으로 결제 견적을 조회합니다.",
    responses={
        200: {
            "description": "결제 견적 조회 성공",
            "content": {
                "application/json": {
                    "example": {
                        "event_id": 34,
                        "event_participant_id": None,
                        "quote": EVENT_PAYMENT_RESPONSE_EXAMPLE["quote"],
                    }
                }
            },
        },
        404: {"description": "이벤트를 찾을 수 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "결제 진입 불가 상태", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={
        "summary": "이벤트 개최 결제 견적 조회",
        "x-summary-kr": "이벤트 개최 결제 견적 조회",
        "x-policy-section": "2.6.5",
    },
)
async def get_event_payment_quote(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event, space, user = await get_payment_context_by_event_id(db, event_id, user_id)
    response_locale = normalize_locale(locale or accept_language)
    quote = build_event_payment_quote(event, user, space, locale=response_locale)
    return EventPaymentQuoteResponseBody(
        event_id=event_id,
        event_participant_id=None,
        quote=quote,
    )


@router.post(
    "/events/{event_id}",
    response_model=EventPaymentCreateResponse,
    status_code=201,
    description=(
        "이벤트 제안자 결제 생성 API. 제안 완료 후 event_id 기준으로 결제 리소스를 생성합니다. "
        "이미 생성된 결제가 있으면 409가 아니라 기존 결제 정보를 반환하므로 FE는 같은 버튼을 재시도해도 안전합니다."
    ),
    responses={
        201: {
            "description": "결제 생성 성공",
            "content": {
                "application/json": {
                    "example": {
                        "payment": EVENT_PAYMENT_RESPONSE_EXAMPLE,
                        "next_action": "GET 또는 PATCH로 결제 입력값을 이어서 조회/수정할 수 있습니다.",
                    }
                }
            },
        },
        404: {"description": "이벤트를 찾을 수 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "결제 진입 불가 상태", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={
        "summary": "이벤트 개최 결제 생성/기존 결제 반환",
        "x-summary-kr": "이벤트 개최 결제 생성/기존 결제 반환",
        "x-policy-section": "2.6.5",
    },
)
async def create_payment_for_event(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    await policy_lock(db)
    event, space, user = await get_payment_context_by_event_id(db, event_id, user_id)
    await assert_transaction_allowed(db, int(event.id), int(user_id))
    response_locale = normalize_locale(locale or accept_language)
    existing_payment = await get_payment_by_event(db, event_id, user_id)
    if existing_payment is not None:
        await _refresh_payment_quote_if_needed(db, existing_payment, event, user, space)
        return EventPaymentCreateResponse(
            payment=payment_to_response(existing_payment, event, space, locale=response_locale),
            next_action=(
                "Payment already exists. Continue by using GET or PATCH to view or update payment inputs."
                if response_locale == "en"
                else "이미 생성된 결제입니다. GET 또는 PATCH로 결제 입력값을 이어서 조회/수정할 수 있습니다."
            ),
        )
    payment = await create_event_payment(db, event, user)
    if event.lifecycle_status not in {"EVENT_IN_PROGRESS", "EVENT_COMPLETED", EVENT_LIFECYCLE_CANCELLED}:
        event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_PENDING
    await db.commit()
    await db.refresh(payment)
    return EventPaymentCreateResponse(
        payment=payment_to_response(payment, event, space, locale=response_locale),
        next_action=(
            "Continue by using GET or PATCH to view or update payment inputs."
            if response_locale == "en"
            else "GET 또는 PATCH로 결제 입력값을 이어서 조회/수정할 수 있습니다."
        ),
    )


@router.post(
    "/events/{event_id}/bypass-complete",
    response_model=EventPaymentResponse,
    summary="[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] 이벤트 결제 우회 완료",
    description=(
        "[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] "
        "해외 웹 시연 등 외부 PG 결제 연동을 사용하지 않는 환경에서 이벤트 제안자 결제를 완료 처리합니다. "
        "dev/stage 또는 PAYMENT_BYPASS_COMPLETION_ENABLED=true 환경에서만 동작하며, 이벤트 제안자 본인만 호출할 수 있습니다. "
        "결제 레코드가 없으면 생성하고, 더미 외부 결제 payload를 저장한 뒤 payment.status=COMPLETED, "
        "event.lifecycle_status=PAYMENT_COMPLETED로 전환합니다. 결제완료 알림은 즉시 등록하며, "
        "외부 DID 서비스 계약/사용증명 발급은 응답 이후 비동기로 실행됩니다."
    ),
    responses={
        200: {"description": "웹/시연용 결제 우회 완료 처리 성공", "content": {"application/json": {"example": {**EVENT_PAYMENT_RESPONSE_EXAMPLE, "status": "COMPLETED", "current_step": "payment_detail"}}}},
        403: {"description": "권한 없음 또는 우회 비활성화", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        404: {"description": "이벤트를 찾을 수 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "완료 처리 불가 상태", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={
        "summary": "[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] 이벤트 결제 우회 완료",
        "x-summary-kr": "[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] 이벤트 결제 우회 완료",
        "description": (
            "[임시/웹 해외 시연 전용 - 일반 앱 사용 금지] "
            "해외 웹 시연 등 외부 PG 결제 연동을 사용하지 않는 환경에서 이벤트 제안자 결제를 완료 처리합니다. "
            "dev/stage 또는 PAYMENT_BYPASS_COMPLETION_ENABLED=true 환경에서만 동작하며, 이벤트 제안자 본인만 호출할 수 있습니다. "
            "결제 레코드가 없으면 생성하고, 더미 외부 결제 payload를 저장한 뒤 payment.status=COMPLETED, "
            "event.lifecycle_status=PAYMENT_COMPLETED로 전환합니다. 결제완료 알림은 즉시 등록하며, "
            "외부 DID 서비스 계약/사용증명 발급은 응답 이후 비동기로 실행됩니다."
        ),
        "x-policy-section": "2.6.6-demo-bypass",
    },
)
async def bypass_complete_event_payment(
    event_id: int,
    request: EventPaymentBypassCompleteRequest = Body(default_factory=EventPaymentBypassCompleteRequest),
    background_tasks: BackgroundTasks = None,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    _assert_payment_bypass_enabled()
    user_id = int(user_data["user_id"])
    await policy_lock(db)
    event, space, user = await get_payment_context_by_event_id(db, event_id, user_id)
    await assert_transaction_allowed(db, int(event.id), int(user_id))
    payment = await get_payment_by_event(db, event_id, user_id)
    if event.lifecycle_status in {EVENT_LIFECYCLE_CANCELLED, EVENT_LIFECYCLE_FAILED}:
        raise HTTPException(
            status_code=409,
            detail={"code": "PAYMENT_BYPASS_NOT_ALLOWED", "content": "취소/실패 상태의 이벤트는 결제 우회 완료 처리할 수 없습니다."},
        )
    if event.lifecycle_status == EVENT_LIFECYCLE_PAYMENT_COMPLETED:
        if payment is not None and payment.status == "COMPLETED":
            return payment_to_response(payment, event, space, locale=normalize_locale(locale or accept_language))
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYMENT_BYPASS_STATE_INCONSISTENT",
                "content": "이벤트는 결제 완료 상태이지만 완료된 결제 정보를 찾을 수 없습니다.",
            },
        )
    if event.lifecycle_status not in {EVENT_LIFECYCLE_PAYMENT_PENDING, EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS}:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PAYMENT_BYPASS_NOT_READY",
                "content": "간단 숙의 또는 일반 숙의 승인 후 결제 대기 단계에서만 결제 우회 완료 처리할 수 있습니다.",
            },
        )

    response_locale = normalize_locale(locale or accept_language)
    if payment is None:
        payment = await create_event_payment(db, event, user)
    else:
        quote = build_event_payment_quote(
            event,
            user,
            space,
            credit_options_override={
                "self_assessment_credit_opt_in": bool(payment.self_assessment_credit_opt_in),
                "peer_verification_credit_opt_in": bool(payment.peer_verification_credit_opt_in),
            },
        )
        apply_quote_to_payment(payment, quote)

    await _create_occupancy_or_raise(db, event, user_id=user_id)
    _apply_bypass_completion_to_payment(
        payment=payment,
        event=event,
        reason=request.reason,
        signature_file_key=request.signature_file_key,
        external_payment_code=request.external_payment_code,
    )

    await enqueue_event_auto_approved_notifications(db, event=event, space=space)
    await enqueue_event_payment_completed_notification(db, event=event, payment_id=int(payment.id))
    await enqueue_event_entry_notices_for_confirmed_users(db, event=event)
    await db.commit()
    # Re-read the response graph after completion. Payment completion can touch
    # the space while creating occupancy, so relying on a previously loaded
    # relationship risks an implicit async lazy-load during serialization.
    payment, event, space, _participant, _user = await get_payment_context_by_payment_id(db, payment.id, user_id)
    if request.issue_usage_proof:
        # Authledger 계약 생성은 외부 응답 지연이 발생할 수 있으므로 결제 완료 응답을 막지 않는다.
        # 실제 발급 함수는 payment row lock과 기존 발급 결과를 확인해 중복 호출도 안전하게 처리한다.
        if background_tasks is not None:
            background_tasks.add_task(create_contract_and_issue_usage_proof, payment.id)
        else:
            await create_contract_and_issue_usage_proof(payment.id)
    return payment_to_response(payment, event, space, locale=response_locale)


@router.get(
    "/events/{event_id}/access-status",
    response_model=EventPaymentAccessStatusResponse,
    description="이벤트 제안자 결제 페이지 진입 가능 여부 조회 API. 이미 결제가 완료된 경우 can_enter_payment=false, already_paid=true를 반환합니다.",
    responses={
        200: {
            "description": "결제 진입 상태 조회 성공",
            "content": {
                "application/json": {
                    "example": {
                        "event_id": 34,
                        "can_enter_payment": False,
                        "already_paid": True,
                        "reason_code": "PAYMENT_ALREADY_COMPLETED",
                        "message": "이미 결제가 완료된 이벤트입니다.",
                        "payment_id": 17,
                        "payment_status": "COMPLETED",
                        "current_step": "payment_detail",
                        "event_status": "risk_completed",
                        "lifecycle_status": "PAYMENT_COMPLETED",
                    }
                }
            },
        },
        403: {"description": "이벤트 제안자 아님", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        404: {"description": "이벤트를 찾을 수 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={
        "summary": "이벤트 개최 결제 진입 가능 여부 조회",
        "x-summary-kr": "이벤트 개최 결제 진입 가능 여부 조회",
        "x-policy-section": "2.6.5",
    },
)
async def get_event_payment_access_status(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event = (
        await db.execute(
            select(Event).where(
                Event.id == event_id,
                Event.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail={"code": "EVENT_NOT_FOUND", "content": "이벤트를 찾을 수 없습니다."})
    if int(event.proposer_id) != user_id:
        raise HTTPException(status_code=403, detail={"code": "EVENT_HOST_ONLY", "content": "이벤트 제안자만 결제 상태를 조회할 수 있습니다."})

    payment = await get_payment_by_event(db, event_id, user_id)
    payment_status = payment.status if payment is not None else None
    payment_id = int(payment.id) if payment is not None else None
    current_step = payment.current_step if payment is not None else None
    event_status = str(event.status or "")
    lifecycle_status = str(event.lifecycle_status or "")
    response_locale = normalize_locale(locale or accept_language)

    if payment_status == "COMPLETED":
        return EventPaymentAccessStatusResponse(
            event_id=event_id,
            can_enter_payment=False,
            already_paid=True,
            reason_code="PAYMENT_ALREADY_COMPLETED",
            message="Payment has already been completed for this event." if response_locale == "en" else "이미 결제가 완료된 이벤트입니다.",
            payment_id=payment_id,
            payment_status=payment_status,
            current_step=current_step,
            event_status=event_status,
            lifecycle_status=lifecycle_status,
        )
    if payment_status == "CANCELLED":
        return EventPaymentAccessStatusResponse(
            event_id=event_id,
            can_enter_payment=False,
            already_paid=False,
            reason_code="PAYMENT_CANCELLED",
            message=(
                "This payment was cancelled. A new event proposal or operator confirmation is required."
                if response_locale == "en"
                else "취소된 결제입니다. 새 이벤트 제안 또는 운영자 확인이 필요합니다."
            ),
            payment_id=payment_id,
            payment_status=payment_status,
            current_step=current_step,
            event_status=event_status,
            lifecycle_status=lifecycle_status,
        )

    try:
        assert_payment_access_allowed(event)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return EventPaymentAccessStatusResponse(
            event_id=event_id,
            can_enter_payment=False,
            already_paid=False,
            reason_code=str(detail.get("code") or "PAYMENT_NOT_AVAILABLE"),
            message=(
                "The payment page is not available in the current state."
                if response_locale == "en"
                else str(detail.get("content") or "현재 상태에서는 결제 페이지에 진입할 수 없습니다.")
            ),
            payment_id=payment_id,
            payment_status=payment_status,
            current_step=current_step,
            event_status=event_status,
            lifecycle_status=lifecycle_status,
        )

    return EventPaymentAccessStatusResponse(
        event_id=event_id,
        can_enter_payment=True,
        already_paid=False,
        reason_code=None if payment is not None else "PAYMENT_NOT_CREATED",
        message=(
            ("The payment page is available." if payment is not None else "No payment has been created yet. You can create one now.")
            if response_locale == "en"
            else ("결제 페이지에 진입할 수 있습니다." if payment is not None else "아직 생성된 결제가 없으며 결제 생성이 가능합니다.")
        ),
        payment_id=payment_id,
        payment_status=payment_status,
        current_step=current_step,
        event_status=event_status,
        lifecycle_status=lifecycle_status,
    )


@router.get(
    "/events/{event_id}",
    response_model=EventPaymentResponse,
    description="이벤트 제안자 결제 조회 API. event_id 기준으로 생성된 결제 정보를 조회합니다.",
    responses={
        200: {
            "description": "결제 조회 성공",
            "content": {"application/json": {"example": EVENT_PAYMENT_RESPONSE_EXAMPLE}},
        },
        404: {"description": "이벤트/결제 조회 실패", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "결제 진입 불가 상태", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={"summary": "이벤트 개최 결제 조회", "x-summary-kr": "이벤트 개최 결제 조회"},
)
async def get_payment_for_event(
    event_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    event, space, user = await get_payment_context_by_event_id(db, event_id, user_id)
    payment = await get_payment_by_event(db, event_id, user_id)
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "PAYMENT_NOT_FOUND", "content": "아직 생성된 결제가 없습니다."})
    return _payment_detail_response(payment, event, user, space, locale=normalize_locale(locale or accept_language))


@router.get(
    "/event-participations/{event_participant_id}/quote",
    response_model=EventPaymentQuoteResponseBody,
    deprecated=True,
    description=(
        "[레거시] 이벤트 참여자 기준 결제 견적 조회 API. path 값은 event_participant_id가 기본이지만, "
        "기존 FE 호환을 위해 현재 사용자의 참여 신청이 있는 event_id도 허용합니다. "
        "이벤트 제안자 결제는 /api/payments/events/{event_id}/quote 사용을 권장합니다."
    ),
    openapi_extra={
        "summary": "이벤트 참여 결제 견적 조회(레거시)",
        "x-summary-kr": "이벤트 참여 결제 견적 조회",
    },
)
async def get_event_participation_payment_quote(
    event_participant_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """결제 생성 전에 러프 결제 금액을 조회합니다. 약관/체크리스트 문구는 `/api/terms?term_type=EVENT_PAYMENT`에서 조회합니다."""
    user_id = user_data["user_id"]
    event, space, _participant, user = await get_payment_context_by_participant_id(db, event_participant_id, user_id)
    quote = build_event_payment_quote(event, user, space, locale=normalize_locale(locale or accept_language))
    return EventPaymentQuoteResponseBody(
        event_id=event.id,
        event_participant_id=event_participant_id,
        quote=quote,
    )


@router.post(
    "/event-participations/{event_participant_id}",
    response_model=EventPaymentCreateResponse,
    status_code=201,
    deprecated=True,
    description=(
        "[레거시] 이벤트 참여자 기준 결제 생성 API. path 값은 event_participant_id가 기본이지만, "
        "기존 FE 호환을 위해 현재 사용자의 참여 신청이 있는 event_id도 허용합니다. "
        "이벤트 제안자 결제는 /api/payments/events/{event_id} 사용을 권장합니다."
    ),
    openapi_extra={"summary": "이벤트 참여 결제 생성(레거시)", "x-summary-kr": "이벤트 참여 결제 생성"},
)
async def create_payment_for_event_participation(
    event_participant_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """내 이벤트 참여 건에 대한 결제 리소스를 생성합니다."""
    user_id = user_data["user_id"]
    await policy_lock(db)
    event, space, participant, user = await get_payment_context_by_participant_id(db, event_participant_id, user_id)
    await assert_transaction_allowed(db, int(event.id), int(user_id))
    existing_payment = await get_payment_by_participant(db, participant.id)
    response_locale = normalize_locale(locale or accept_language)
    if existing_payment is not None:
        await _refresh_payment_quote_if_needed(db, existing_payment, event, user, space)
        return EventPaymentCreateResponse(
            payment=payment_to_response(existing_payment, event, space, locale=response_locale),
            next_action=(
                "Payment already exists. Continue by using GET or PATCH to view or update payment inputs."
                if response_locale == "en"
                else "이미 생성된 결제입니다. GET 또는 PATCH로 결제 입력값을 이어서 조회/수정할 수 있습니다."
            ),
        )
    payment = await create_event_payment(db, event, user, participant=participant)
    if event.lifecycle_status not in {"EVENT_IN_PROGRESS", "EVENT_COMPLETED", EVENT_LIFECYCLE_CANCELLED}:
        event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_PENDING
    await db.commit()
    await db.refresh(payment)
    return EventPaymentCreateResponse(
        payment=payment_to_response(payment, event, space, locale=response_locale),
        next_action=(
            "Continue by using GET or PATCH to view or update payment inputs."
            if response_locale == "en"
            else "GET 또는 PATCH로 결제 입력값을 이어서 조회/수정할 수 있습니다."
        ),
    )


@router.get(
    "/event-participations/{event_participant_id}",
    response_model=EventPaymentResponse,
    deprecated=True,
    description=(
        "[레거시] 이벤트 참여자 기준 결제 조회 API. path 값은 event_participant_id가 기본이지만, "
        "기존 FE 호환을 위해 현재 사용자의 참여 신청이 있는 event_id도 허용합니다. "
        "이벤트 제안자 결제는 /api/payments/events/{event_id} 사용을 권장합니다."
    ),
    openapi_extra={"summary": "이벤트 참여 결제 조회(레거시)", "x-summary-kr": "이벤트 참여 결제 조회"},
)
async def get_payment_for_event_participation(
    event_participant_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """내 이벤트 참여 건에 연결된 결제를 조회합니다."""
    user_id = user_data["user_id"]
    event, space, participant, user = await get_payment_context_by_participant_id(db, event_participant_id, user_id)
    payment = await get_payment_by_participant(db, participant.id)
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "PAYMENT_NOT_FOUND", "content": "아직 생성된 결제가 없습니다."})
    return _payment_detail_response(payment, event, user, space, locale=normalize_locale(locale or accept_language))


@router.get(
    "/{payment_id}",
    response_model=EventPaymentResponse,
    responses={
        200: {"description": "결제 상세 조회 성공", "content": {"application/json": {"example": EVENT_PAYMENT_RESPONSE_EXAMPLE}}},
        404: {"description": "결제/이벤트 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        403: {"description": "접근 권한 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={"summary": "결제 상세 조회", "x-summary-kr": "결제 상세 조회"},
)
async def get_payment(
    payment_id: int,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """결제 ID로 상세 상태를 조회합니다."""
    user_id = user_data["user_id"]
    payment, event, space, _participant, user = await get_payment_context_by_payment_id(db, payment_id, user_id)
    return _payment_detail_response(payment, event, user, space, locale=normalize_locale(locale or accept_language))


@router.patch(
    "/{payment_id}",
    response_model=EventPaymentResponse,
    responses={
        200: {"description": "결제 입력값 저장 성공", "content": {"application/json": {"example": EVENT_PAYMENT_RESPONSE_EXAMPLE}}},
        404: {"description": "결제/이벤트 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        403: {"description": "접근 권한 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "진행 불가 상태", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={"summary": "결제 부분 업데이트", "x-summary-kr": "결제 부분 업데이트", "x-policy-section": "2.6.6"},
)
async def patch_payment(
    payment_id: int,
    request: EventPaymentPatchRequest,
    background_tasks: BackgroundTasks,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    결제 입력값을 부분 업데이트합니다.
    서명 저장과 함께 `submit_for_payment=true`로 상태 전환도 처리합니다.
    """
    user_id = user_data["user_id"]
    await policy_lock(db)
    payment, event, space, _participant, user = await get_payment_context_by_payment_id(db, payment_id, user_id)
    await assert_transaction_allowed(db, int(event.id), int(user_id))
    if payment.status not in {"DRAFT", "PAYMENT_CREATED"}:
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_ALREADY_FINAL", "content": "확정된 결제 금액과 서명은 변경할 수 없습니다."})
    validate_payment_step(request.current_step)
    if request.current_step:
        payment.current_step = request.current_step
    if request.self_assessment_credit_opt_in is not None:
        payment.self_assessment_credit_opt_in = request.self_assessment_credit_opt_in
    if request.peer_verification_credit_opt_in is not None:
        payment.peer_verification_credit_opt_in = request.peer_verification_credit_opt_in
    if request.signature_file_key is not None:
        payment.signature_file_key = request.signature_file_key

    quote = build_event_payment_quote(
        event,
        user,
        space,
        credit_options_override={
            "self_assessment_credit_opt_in": bool(payment.self_assessment_credit_opt_in),
            "peer_verification_credit_opt_in": bool(payment.peer_verification_credit_opt_in),
        },
    )
    apply_quote_to_payment(payment, quote)

    if request.submit_for_payment:
        await provider_management.assert_paid_reservation_allowed(db, event, space)
        validate_payment_submission(payment)
        await enqueue_event_auto_approved_notifications(db, event=event, space=space)
        should_autocomplete_free_payment = float(payment.final_amount or 0) <= 0
        if config.PAYMENT_SKIP_EXTERNAL_ON_PATCH or should_autocomplete_free_payment:
            # 임시 QA 모드: 외부 결제 스텝을 생략하고 결제 완료 상태로 진행
            await _create_occupancy_or_raise(db, event, user_id=user_id)
            _apply_bypass_completion_to_payment(
                payment=payment,
                event=event,
                reason="FREE_PAYMENT_AUTOCOMPLETE" if should_autocomplete_free_payment else "PAYMENT_SKIP_EXTERNAL_ON_PATCH",
                external_payment_code=f"FREE-{payment.id}" if should_autocomplete_free_payment else None,
            )
            await enqueue_event_payment_completed_notification(db, event=event, payment_id=int(payment.id))
            await enqueue_event_entry_notices_for_confirmed_users(db, event=event)
            background_tasks.add_task(create_contract_and_issue_usage_proof, payment.id)
        else:
            external_method = request.external_payment_method or "CARD"
            external_user_id = f"USER-{user.id}"
            external_order_id = payment.payment_reference
            external_amount = int(round(float(payment.final_amount or 0)))

            external_status_code, external_body, request_meta = await prepare_external_payment(
                user_id=external_user_id,
                order_id=external_order_id,
                amount=external_amount,
                method=external_method,
            )
            now_iso = _utc_now_iso_z()
            payment.current_step = "external_payment"
            payment.external_payment_payload = {
                "provider": "o2plus",
                "external_payment_prepare": {
                    "requested_at": now_iso,
                    "request": request_meta,
                    "response_status": external_status_code,
                    "response_body": external_body if isinstance(external_body, dict) else {"raw": external_body},
                },
                "message": EXTERNAL_PAYMENT_GUIDE,
            }

            if 200 <= external_status_code < 300:
                payment.status = "PAYMENT_CREATED"
                event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS
                if isinstance(external_body, dict):
                    payment.external_payment_code = external_body.get("paymentNo") or external_body.get("paymentKey")
            else:
                payment.status = "FAILED"
                event.lifecycle_status = EVENT_LIFECYCLE_FAILED
                await db.commit()
                await db.refresh(payment)
                mapped = map_external_payment_error(external_status_code, external_body)
                raise HTTPException(status_code=mapped["http_status"], detail=mapped["detail"])

    await db.commit()
    # Return an explicitly eager-loaded space graph. See the equivalent reload
    # in the demo bypass and external confirm completion paths.
    payment, event, space, _participant, _user = await get_payment_context_by_payment_id(db, payment.id, user_id)
    return payment_to_response(payment, event, space, locale=normalize_locale(locale or accept_language))


@router.post(
    "/{payment_id}/confirm",
    response_model=EventPaymentResponse,
    responses={
        200: {"description": "외부 결제 승인 성공", "content": {"application/json": {"example": {**EVENT_PAYMENT_RESPONSE_EXAMPLE, "status": "COMPLETED", "current_step": "payment_detail", "completed_at": "2026-04-23T10:05:00"}}}},
        404: {"description": "결제/이벤트 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        403: {"description": "접근 권한 없음", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
        409: {"description": "승인 불가 상태/동시성 충돌", "content": {"application/json": {"schema": PAYMENT_ERROR_RESPONSE_SCHEMA}}},
    },
    openapi_extra={
        "summary": "외부 결제 승인(오투 연동)",
        "x-summary-kr": "외부 결제 승인(오투 연동)",
        "description": "결제 완료 시 최종 서명값이 저장된 결제 정보를 기준으로 계약 생성을 먼저 요청하고, 계약 생성 성공 후 scType=5로 사용증명을 비동기로 발급합니다. VP 검증에는 발급 응답의 vcType을 사용합니다.",
        "x-policy-section": "2.6.6",
    },
)
async def confirm_payment(
    payment_id: int,
    request: EventPaymentConfirmRequest,
    background_tasks: BackgroundTasks,
    locale: str | None = Query(None, description="응답 자연어 locale. ko|en"),
    accept_language: str | None = Header(None, alias="Accept-Language"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    외부 결제(paymentKey) 승인 API를 호출하고 우리 결제 상태를 최종 반영합니다.
    """
    user_id = user_data["user_id"]
    await policy_lock(db)
    payment, event, space, _participant, _user = await get_payment_context_by_payment_id(db, payment_id, user_id)
    await assert_transaction_allowed(db, int(event.id), int(user_id))

    if payment.status not in {"PAYMENT_CREATED", "DRAFT"}:
        raise HTTPException(
            status_code=409,
            detail={"code": "PAYMENT_CONFIRM_NOT_ALLOWED", "content": "현재 상태에서는 결제 승인을 진행할 수 없습니다."},
        )

    await provider_management.assert_paid_reservation_allowed(db, event, space)
    external_status_code, external_body, request_meta = await confirm_external_payment(
        payment_key=request.payment_key,
        order_id=payment.payment_reference,
        amount=int(round(float(payment.final_amount or 0))),
    )
    now_iso = _utc_now_iso_z()

    payload = dict(payment.external_payment_payload) if isinstance(payment.external_payment_payload, dict) else {}
    payload["provider"] = "o2plus"
    payload["external_payment_confirm"] = {
        "requested_at": now_iso,
        "request": request_meta,
        "response_status": external_status_code,
        "response_body": external_body if isinstance(external_body, dict) else {"raw": external_body},
    }
    payment.external_payment_payload = payload

    if 200 <= external_status_code < 300:
        body = external_body if isinstance(external_body, dict) else {}
        external_status = str(body.get("status") or "").upper()
        payment.external_payment_code = body.get("paymentNo") or body.get("paymentKey") or payment.external_payment_code

        if external_status in {"DONE", "CONFIRMED", "COMPLETED"}:
            await provider_management.record_capture(db, payment, event, space, historical=not bool(event.reservation_pricing_snapshot))
            try:
                await _create_occupancy_or_raise(db, event, user_id=user_id)
            except HTTPException as exc:
                refunded = await _refund_after_payment_conflict(
                    db,
                    payment=payment,
                    event=event,
                    reason="공간 예약 시간이 다른 예약으로 선점되어 자동 취소/환불합니다.",
                )
                await db.commit()
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "PAYMENT_SPACE_TIME_CONFLICT_REFUNDED" if refunded else "PAYMENT_SPACE_TIME_CONFLICT_REFUND_FAILED",
                        "content": "다른 예약이 먼저 확정되어 결제를 자동 취소/환불했습니다." if refunded else "다른 예약이 먼저 확정되었습니다. 자동 환불에 실패해 운영자 확인이 필요합니다.",
                        "conflict": exc.detail,
                    },
                ) from exc
            payment.status = "COMPLETED"
            payment.current_step = "payment_detail"
            event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_COMPLETED
            await enqueue_event_auto_approved_notifications(db, event=event, space=space)
            await enqueue_event_payment_completed_notification(db, event=event, payment_id=int(payment.id))
            await enqueue_event_entry_notices_for_confirmed_users(db, event=event)
            background_tasks.add_task(create_contract_and_issue_usage_proof, payment.id)
        else:
            payment.status = "PAYMENT_CREATED"
            payment.current_step = "external_payment"
            event.lifecycle_status = EVENT_LIFECYCLE_PAYMENT_IN_PROGRESS
    else:
        payment.status = "FAILED"
        event.lifecycle_status = EVENT_LIFECYCLE_FAILED
        await db.commit()
        await db.refresh(payment)
        mapped = map_external_payment_error(external_status_code, external_body)
        raise HTTPException(status_code=mapped["http_status"], detail=mapped["detail"])

    await db.commit()
    payment, event, space, _participant, _user = await get_payment_context_by_payment_id(db, payment.id, user_id)
    return payment_to_response(payment, event, space, locale=normalize_locale(locale or accept_language))


@router.get(
    "/{payment_id}/cancel-preview",
    response_model=EventPaymentCancelPreviewResponse,
    openapi_extra={"summary": "결제 취소/환불 예상 조회", "x-summary-kr": "결제 취소/환불 예상 조회"},
)
async def get_payment_cancel_preview(
    payment_id: int,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    예약 취소 및 환불 화면에서 사용하는 예상 환불 정보 조회 API.
    """
    user_id = user_data["user_id"]
    payment, event, space, _participant, _user = await get_payment_context_by_payment_id(db, payment_id, user_id)
    if payment.status in {"CANCELLED", "FAILED"}:
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_CANCEL_NOT_ALLOWED", "content": "해당 결제 상태에서는 취소 미리보기를 제공할 수 없습니다."})

    payment_amount = float(payment.final_amount or 0)
    cancel_policy = _calculate_cancel_policy(event, payment_amount)
    time_label = ", ".join(event.time_slots or []) if event.time_slots else (
        f"{event.start_time or ''}~{event.end_time or ''}".strip("~") or None
    )
    return EventPaymentCancelPreviewResponse(
        payment_id=payment.id,
        event_id=event.id,
        event_title=event.title,
        space_name=space.name,
        activity_date=event.activity_date,
        time_label=time_label,
        payment_amount=payment_amount,
        cancel_fee_amount=float(cancel_policy["cancel_fee_amount"]),
        refund_amount=float(cancel_policy["refund_amount"]),
        currency=payment.currency,
        refund_policy_code=str(cancel_policy["refund_policy_code"]),
        refund_policy_label=str(cancel_policy["refund_policy_label"]),
        refund_policy_summary=str(cancel_policy["refund_policy_summary"]),
        event_start_at=cancel_policy["event_start_at"],
    )


@router.post(
    "/{payment_id}/cancel",
    response_model=EventPaymentCancelResponse,
    openapi_extra={
        "summary": "결제 취소 및 환불 요청",
        "x-summary-kr": "결제 취소 및 환불 요청",
        "description": "결제 취소/환불 성공 시 발급 응답에 저장된 사용증명 vcType을 기준으로 폐기를 비동기로 요청합니다.",
        "x-policy-section": "2.6.6",
    },
)
async def cancel_payment(
    payment_id: int,
    request: EventPaymentCancelRequest,
    background_tasks: BackgroundTasks,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """
    우리 결제 취소 요청을 접수하고, 오투 외부 결제 취소 API를 호출합니다.
    """
    user_id = user_data["user_id"]
    await policy_lock(db)
    payment, event, _space, _participant, _user = await get_payment_context_by_payment_id(db, payment_id, user_id)
    event_already_cancelled = event.lifecycle_status == EVENT_LIFECYCLE_CANCELLED or event.status == "cancelled"

    if payment.status in {"CANCELLED"}:
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_ALREADY_CANCELLED", "content": "이미 취소된 결제입니다."})
    if payment.status not in {"PAYMENT_CREATED", "COMPLETED"}:
        raise HTTPException(status_code=409, detail={"code": "PAYMENT_CANCEL_NOT_ALLOWED", "content": "현재 상태에서는 취소할 수 없습니다."})

    payment_amount = float(payment.final_amount or 0)
    cancel_policy = _calculate_cancel_policy(event, payment_amount)
    refund_amount = float(cancel_policy["refund_amount"])
    server_cancel_amount = int(round(refund_amount))
    refund_reference = (
        provider_management.request_uuid(request.idempotency_key) if request.idempotency_key
        else _space_conflict_refund_key(f"manual-cancel:{payment.payment_reference}:{server_cancel_amount}")
    )
    is_web_demo_bypass_payment = _is_web_demo_bypass_payment(payment)
    should_call_external_cancel = (payment.status == "PAYMENT_CREATED" or server_cancel_amount > 0) and not is_web_demo_bypass_payment

    if should_call_external_cancel:
        external_status_code, external_body, request_meta = await cancel_external_payment(
            order_id=payment.payment_reference,
            cancel_reason=request.cancel_reason,
            cancel_amount=server_cancel_amount if server_cancel_amount > 0 else None,
            idempotency_key=refund_reference,
        )
    elif is_web_demo_bypass_payment:
        external_status_code = 200
        external_body = {
            "status": "BYPASS_CANCEL_RECORDED",
            "message": "웹/해외 시연용 결제 우회 건은 외부 PG 취소 없이 내부 취소 처리했습니다.",
            "cancelAmount": server_cancel_amount,
            "balanceAmount": max(payment_amount - server_cancel_amount, 0),
        }
        request_meta = {
            "skipped": True,
            "reason": "WEB_DEMO_BYPASS_PAYMENT",
            "order_id": payment.payment_reference,
            "payment_code": payment.external_payment_code,
            "policy": cancel_policy,
            "legacy_client_cancel_amount": request.cancel_amount,
        }
    else:
        external_status_code = 200
        external_body = {
            "status": "NO_REFUND_CANCEL_RECORDED",
            "message": "이벤트 시작 24시간 이내 또는 시작 이후 취소로 환불 없이 내부 취소 처리했습니다.",
            "cancelAmount": 0,
            "balanceAmount": payment_amount,
        }
        request_meta = {
            "skipped": True,
            "reason": "NO_REFUND_POLICY",
            "order_id": payment.payment_reference,
            "policy": cancel_policy,
            "legacy_client_cancel_amount": request.cancel_amount,
        }
    now_iso = _utc_now_iso_z()

    payload = dict(payment.external_payment_payload) if isinstance(payment.external_payment_payload, dict) else {}
    payload["provider"] = "web_demo_bypass" if is_web_demo_bypass_payment else "o2plus"
    payload["external_payment_cancel"] = {
        "requested_at": now_iso,
        "refund_reference": refund_reference,
        "request": request_meta,
        "response_status": external_status_code,
        "response_body": external_body if isinstance(external_body, dict) else {"raw": external_body},
        "policy": {
            "payment_amount": payment_amount,
            "refund_amount": refund_amount,
            "cancel_fee_amount": float(cancel_policy["cancel_fee_amount"]),
            "refund_policy_code": cancel_policy["refund_policy_code"],
            "refund_policy_label": cancel_policy["refund_policy_label"],
            "event_start_at": cancel_policy["event_start_at"].isoformat() if cancel_policy["event_start_at"] else None,
            "legacy_client_cancel_amount": request.cancel_amount,
        },
    }
    payment.external_payment_payload = payload

    if 200 <= external_status_code < 300:
        body = external_body if isinstance(external_body, dict) else {}
        if not is_web_demo_bypass_payment:
            snapshot = await provider_management.record_capture(db, payment, event, _space, historical=not bool(event.reservation_pricing_snapshot))
            if snapshot is not None:
                await provider_management.record_refund(db, payment, refund_amount, refund_reference, payload["external_payment_cancel"])
        payment.status = "CANCELLED"
        payment.current_step = "payment_detail"
        payment.external_payment_code = body.get("paymentNo") or payment.external_payment_code
        event.lifecycle_status = EVENT_LIFECYCLE_CANCELLED
        event.status = "cancelled"
        await release_event_occupancy(db, int(event.id))
        await db.execute(
            update(EventDeliberation)
            .where(
                EventDeliberation.event_id == event.id,
                EventDeliberation.deleted_at.is_(None),
                EventDeliberation.status != "CANCELLED",
            )
            .values(status="CANCELLED", updated_at=datetime.utcnow())
        )
        await cancel_scheduled_event_entry_notices(
            db,
            event_id=event.id,
            cancelled_at=datetime.utcnow(),
            reason="CANCELLED_PAYMENT",
        )
        background_tasks.add_task(revoke_usage_proof, payment.id, request.cancel_reason)

        from app.services.event_cancellation_notice_service import notify_cancellation
        if not event_already_cancelled:
            await notify_cancellation(db,event,actor_user_id=user_id,reason=request.cancel_reason)
        await db.execute(update(EventParticipant).where(EventParticipant.event_id==event.id,EventParticipant.deleted_at.is_(None))
            .values(application_status="CANCELLED"))

        await db.commit()
        await db.refresh(payment)
        return EventPaymentCancelResponse(
            payment_id=payment.id,
            order_id=payment.payment_reference,
            status=payment.status,
            cancel_amount=refund_amount,
            balance_amount=float(body.get("balanceAmount")) if body.get("balanceAmount") is not None else None,
            canceled_at=body.get("canceledAt"),
            external_status_code=external_status_code,
            external_response=body,
        )

    event.lifecycle_status = EVENT_LIFECYCLE_FAILED
    await db.commit()
    await db.refresh(payment)
    mapped = map_external_payment_error(external_status_code, external_body)
    raise HTTPException(status_code=mapped["http_status"], detail=mapped["detail"])



@router.get(
    "/admin/external/{order_id}",
    response_model=ExternalPaymentLookupResponse,
    description="[Payment Admin][BE_INTERNAL] 오투 외부 결제 시스템에서 주문 ID(orderId) 기준 결제/이벤트 이력을 조회합니다. 백오피스(어드민) 확인용 엔드포인트입니다.",
    openapi_extra={
        "summary": "외부 결제(orderId) 조회",
        "x-summary-kr": "외부 결제(orderId) 조회",
        "x-client-scope": "BE_INTERNAL",
        "x-admin-only": True,
    },
)
async def get_external_payment_admin(
    order_id: str,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    external_status_code, external_body, _request_meta = await get_external_payment_by_order_id(order_id=order_id)
    if external_status_code < 0:
        mapped = map_external_payment_error(external_status_code, external_body)
        raise HTTPException(status_code=mapped["http_status"], detail=mapped["detail"])
    if external_status_code >= 400:
        mapped = map_external_payment_error(external_status_code, external_body)
        raise HTTPException(status_code=mapped["http_status"], detail=mapped["detail"])

    body_dict = external_body if isinstance(external_body, dict) else {}
    mapped = None
    if body_dict:
        mapped = ExternalPaymentDetailResponse(
            paymentNo=body_dict.get("paymentNo"),
            userId=body_dict.get("userId"),
            orderId=body_dict.get("orderId"),
            paymentKey=body_dict.get("paymentKey"),
            amount=body_dict.get("amount"),
            balanceAmount=body_dict.get("balanceAmount"),
            status=body_dict.get("status"),
            method=body_dict.get("method"),
            approvedAt=body_dict.get("approvedAt"),
            createdAt=body_dict.get("createdAt"),
            events=[
                ExternalPaymentEventItemResponse(
                    eventNo=item.get("eventNo") if isinstance(item, dict) else None,
                    type=item.get("type") if isinstance(item, dict) else None,
                    amount=item.get("amount") if isinstance(item, dict) else None,
                    paymentKey=item.get("paymentKey") if isinstance(item, dict) else None,
                    cancelReason=item.get("cancelReason") if isinstance(item, dict) else None,
                    createdAt=item.get("createdAt") if isinstance(item, dict) else None,
                )
                for item in (body_dict.get("events") or [])
                if isinstance(item, dict)
            ],
        )

    return ExternalPaymentLookupResponse(
        order_id=order_id,
        external_status_code=external_status_code,
        external_payment=mapped,
        raw_response=body_dict if isinstance(external_body, dict) else {"raw": external_body},
    )
