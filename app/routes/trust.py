from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config.brand import brand
from app.config.db import get_async_db
from app.i18n.messages import normalize_locale
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberation_peer_opinions import EventDeliberationPeerOpinion
from app.models.event_deliberations import EventDeliberation
from app.models.event_payments import EventPayment
from app.models.event_reviews import EventReview
from app.models.event_live_issues import EventLiveIssue
from app.models.events import Event
from app.models.spaces import Space
from app.models.users import User
from app.routes.users import get_user_from_token
from app.schemas.trust_receipts import (
    TrustReceiptDownloadUrlResponse,
    TrustReceiptItemResponse,
    TrustReceiptListResponse,
    TrustReceiptPreviewResponse,
    TrustReceiptPreviewRow,
)
from app.services.proof_package_pdf_service import (
    ATTENDANCE_PROOF_PACKAGE_DOCUMENTS,
    PAYMENT_PROOF_PACKAGE_DOCUMENTS,
    PDF_CONTENT_TYPE,
    PROOF_PACKAGE_DOCUMENTS_BY_TYPE,
    SPACE_PROOF_PACKAGE_DOCUMENTS,
    build_attendance_receipt_preview_rows,
    build_payment_receipt_preview_rows,
    build_space_receipt_preview_rows,
    generate_attendance_receipt_pdf,
    format_receipt_datetime_label,
    generate_payment_receipt_pdf,
    generate_space_receipt_pdf,
    proof_document_description,
    proof_document_title,
    proof_package_file_key,
    store_attendance_receipt_file_key,
    store_payment_receipt_file_key,
    store_space_receipt_file_key,
    stored_attendance_receipt_file_key,
    stored_payment_receipt_file_key,
    stored_space_receipt_file_key,
    build_issue_receipt_preview_rows,
    generate_issue_receipt_pdf,
)
from app.utils.file_util import S3FileUtil

router = APIRouter(prefix="/trust")


def _issue_receipt_query(user_id: int, issue_id: int | None = None):
    stmt = (select(EventLiveIssue, Event, Space, User).select_from(EventLiveIssue)
        .join(Event, Event.id == EventLiveIssue.event_id)
        .join(Space, Space.id == Event.space_id)
        .outerjoin(User, User.id == EventLiveIssue.reporter_user_id)
        .where(EventLiveIssue.deleted_at.is_(None), Event.deleted_at.is_(None), Space.deleted_at.is_(None),
            or_(EventLiveIssue.reporter_user_id == user_id, Event.proposer_id == user_id,
                Space.owner_id == f"u_{user_id}", EventLiveIssue.metadata_json["handled_by_user_id"].astext == str(user_id))))
    return stmt.where(EventLiveIssue.id == issue_id) if issue_id is not None else stmt


def _build_issue_receipt_item(issue, event, space, reporter, locale=None) -> TrustReceiptItemResponse:
    return TrustReceiptItemResponse(
        receipt_id=f"issue-{issue.id}:EVENT_ISSUE_RECEIPT", event_id=event.id,
        receipt_type="EVENT_ISSUE_RECEIPT",
        title=_format_receipt_title(event.title, proof_document_title("EVENT_ISSUE_RECEIPT", locale)),
        subtitle=event.title, description=proof_document_description("EVENT_ISSUE_RECEIPT", locale),
        issued_at=issue.resolved_at or issue.reported_at, issuer_name=getattr(reporter, "nickname", None),
        status="READY", status_label="PDF 생성 가능", can_download=True,
        source_key="event_live_issue", space_name=space.name, activity_date=event.activity_date,
    )


async def _issue_receipt_data(db, user_id, source_id, receipt_type, locale):
    if receipt_type != "EVENT_ISSUE_RECEIPT":
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "증빙 기록을 찾을 수 없습니다."})
    row = (await db.execute(_issue_receipt_query(user_id, source_id))).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "증빙 기록을 찾을 수 없습니다."})
    issue, event, space, reporter = row
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
    handler_id = metadata.get("handled_by_user_id")
    handler = await db.get(User, int(handler_id)) if str(handler_id).isdigit() else None
    item = _build_issue_receipt_item(issue, event, space, reporter, locale)
    return item, build_issue_receipt_preview_rows(issue, event, space, reporter, handler)

RECEIPT_PREVIEW_ROW_DOC = """
receipt_type별 rows label 순서:
- SPACE_APPROVAL_RECEIPT: 문서명, 발급일시, 공간명, 공간 등록자, 승인 상태, 승인일시, 승인자, 공간 유형, 운영 가능 상태, 비고
- EVENT_PERMIT_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 이벤트 제안자, 공간 운영자, 이용일시, 허가 방식, 허가 상태, 출입방법, 주요 이용수칙, 비고
- PARTICIPATION_CONFIRMATION_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 참여자, 활동일시, 신청일시, 참여 상태, 참여 수칙 확인, 취소 기준, 출입방법
- PAYMENT_RESERVATION_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 결제자, 예약 상태, 결제 상태, 기본 이용료, 레벨 할인, 리스크 추가요금, 예방 크레딧, 플랫폼 운영비, 최종 결제금액, 환불 기준
- LIGHT_DELIBERATION_RESULT_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 조정 방식, 조정 대상, 조정 전 조건, 조정 후 조건, 결정 결과, 결정자, 완료일시
- GENERAL_DELIBERATION_RESULT_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 조정 방식, 검토 참여자, 조정 대상, 현재 조건, 제안 조건, 검토 결과, 최종 결정자, 완료일시
- ATTENDANCE_COMPLETION_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 참여자 또는 제안자, 체크인 시간, 체크아웃 시간, 이용 상태, 확인 방식, 비고
- SPACE_REVIEW_RECEIPT: 문서명, 발급일시, 공간명, 관련 이벤트, 작성자, 리뷰 대상, 작성일시, 작성 상태, 평점, 내용
- EVENT_REVIEW_RECEIPT: 문서명, 발급일시, 이벤트명, 공간명, 작성자, 리뷰 대상, 작성일시, 작성 상태, 평점, 내용
- EVENT_ISSUE_RECEIPT: 문서명, 모임명, 공간명, 요청자, 요청 일시, 요청 유형, 요청 제목, 요청 내용, 처리 상태, 조치 담당자, 조치 내용, 조치 일시, 조치 결과, 조치 불가 사유, 완료 일시, 요청자 평가, 평가 의견
- CONTRACT_CLOSURE_RECEIPT: 문서명, 발급일시, 패키지 번호, 이벤트명, 공간명, 계약 범위, 당사자, 이용일시, 종료 기준 시점, 종료 상태, 미결 항목, 정산 상태, 검토 상태, 확인자, 비고
"""

PAYMENT_RECEIPT_ROLE_POLICY = {
    "EVENT_PERMIT_RECEIPT": {"proposer", "space_provider"},
    "PARTICIPATION_CONFIRMATION_RECEIPT": {"proposer", "participant"},
    "PAYMENT_RESERVATION_RECEIPT": {"proposer", "space_provider", "participant"},
    "LIGHT_DELIBERATION_RESULT_RECEIPT": {"proposer", "space_provider"},
    "GENERAL_DELIBERATION_RESULT_RECEIPT": {"proposer", "space_provider", "peer"},
    "ATTENDANCE_COMPLETION_RECEIPT": {"proposer", "participant"},
    "SPACE_REVIEW_RECEIPT": {"proposer", "space_provider"},
    "EVENT_REVIEW_RECEIPT": {"proposer", "participant"},
    "CONTRACT_CLOSURE_RECEIPT": {"proposer", "space_provider", "participant"},
}


def _space_owner_user_id(space: Space | None) -> int | None:
    raw_owner_id = str(getattr(space, "owner_id", "") or "").strip()
    if raw_owner_id.startswith("u_"):
        raw_owner_id = raw_owner_id[2:]
    if not raw_owner_id.isdigit():
        return None
    return int(raw_owner_id)


def _parse_iso_datetime(value: object, fallback: datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return fallback
    return fallback


def _extract_file_key(section: dict | None) -> str | None:
    if not isinstance(section, dict):
        return None

    def _lookup(raw: dict) -> str | None:
        for key in ("receipt_file_key", "file_key", "key", "s3_key", "download_file_key"):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    direct = _lookup(section)
    if direct:
        return direct

    response_body = section.get("response_body")
    if isinstance(response_body, dict):
        nested = _lookup(response_body)
        if nested:
            return nested
        data = response_body.get("data")
        if isinstance(data, dict):
            return _lookup(data)

    return None


def _format_receipt_title(event_title: str | None, receipt_title: str) -> str:
    cleaned_event_title = (event_title or "").strip()
    if not cleaned_event_title:
        return receipt_title
    return f"[{cleaned_event_title}] {receipt_title}"


def _find_receipt_source(payload: dict, source_keys: tuple[str, ...]) -> tuple[str | None, dict | None]:
    for source_key in source_keys:
        source = payload.get(source_key)
        if isinstance(source, dict):
            return source_key, source
    return None, None


def _payment_viewer_roles(payment: EventPayment, user_id: int, peer_event_ids: set[int] | None = None) -> set[str]:
    event = payment.event
    if event is None:
        return set()
    roles: set[str] = set()
    if int(payment.user_id) == int(user_id):
        roles.add("participant")
    if int(event.proposer_id) == int(user_id):
        roles.add("proposer")
    if _space_owner_user_id(event.space) == int(user_id):
        roles.add("space_provider")
    if peer_event_ids and int(event.id) in peer_event_ids:
        roles.add("peer")
    return roles


def _allowed_payment_receipt_types(payment: EventPayment, user_id: int, peer_event_ids: set[int] | None = None) -> set[str]:
    roles = _payment_viewer_roles(payment, user_id, peer_event_ids)
    return {
        receipt_type
        for receipt_type, allowed_roles in PAYMENT_RECEIPT_ROLE_POLICY.items()
        if roles.intersection(allowed_roles)
    }


async def _peer_event_ids_for_user(db: AsyncSession, user_id: int) -> set[int]:
    peer_event_stmt = (
        select(EventDeliberation.event_id)
        .join(EventDeliberationPeerOpinion, EventDeliberationPeerOpinion.deliberation_id == EventDeliberation.id)
        .where(
            EventDeliberationPeerOpinion.peer_user_id == int(user_id),
            EventDeliberationPeerOpinion.deleted_at.is_(None),
            EventDeliberationPeerOpinion.status == "SUBMITTED",
            EventDeliberation.deleted_at.is_(None),
        )
    )
    return {int(event_id) for event_id in (await db.execute(peer_event_stmt)).scalars().all()}


async def _payment_receipt_item_for_user(
    db: AsyncSession,
    *,
    payment: EventPayment,
    receipt_type: str,
    user_id: int,
    locale: str | None = None,
) -> TrustReceiptItemResponse | None:
    peer_event_ids = await _peer_event_ids_for_user(db, user_id)
    allowed_receipt_types = _allowed_payment_receipt_types(payment, user_id, peer_event_ids)
    if receipt_type not in allowed_receipt_types:
        return None
    if receipt_type in {"SPACE_REVIEW_RECEIPT", "EVENT_REVIEW_RECEIPT"}:
        author_id = payment.event.proposer_id if receipt_type == "SPACE_REVIEW_RECEIPT" else payment.user_id
        has_review = await db.scalar(select(exists().where(
            EventReview.event_id == payment.event_id,
            EventReview.user_id == author_id,
            EventReview.deleted_at.is_(None),
        )))
        if not has_review:
            return None
    return next(
        (
            item
            for item in _build_receipt_items(payment, allowed_receipt_types=allowed_receipt_types, locale=locale)
            if item.receipt_type == receipt_type
        ),
        None,
    )


def _build_receipt_items(
    payment: EventPayment,
    *,
    allowed_receipt_types: set[str] | None = None,
    locale: str | None = None,
) -> list[TrustReceiptItemResponse]:
    event = payment.event
    if event is None or event.space is None:
        return []

    fallback_issued_at = payment.updated_at or payment.created_at
    proposer_name = event.proposer.nickname if event.proposer else None
    items: list[TrustReceiptItemResponse] = []
    for config in PAYMENT_PROOF_PACKAGE_DOCUMENTS:
        if allowed_receipt_types is not None and config.receipt_type not in allowed_receipt_types:
            continue
        if config.receipt_type == "EVENT_REVIEW_RECEIPT" and payment.user_id == event.proposer_id:
            continue
        if config.receipt_type == "SPACE_REVIEW_RECEIPT" and payment.user_id != event.proposer_id:
            continue
        file_key = stored_payment_receipt_file_key(payment, config.receipt_type)
        items.append(
            TrustReceiptItemResponse(
                receipt_id=f"payment-{payment.id}:{config.receipt_type}",
                payment_id=payment.id,
                event_id=event.id,
                receipt_type=config.receipt_type,
                title=_format_receipt_title(event.title, proof_document_title(config.receipt_type, locale)),
                subtitle=event.title,
                description=proof_document_description(config.receipt_type, locale),
                issued_at=fallback_issued_at,
                issuer_name=payment.user.nickname if config.receipt_type == "EVENT_REVIEW_RECEIPT" and payment.user else proposer_name,
                status="READY",
                status_label="PDF 다운로드 가능" if file_key else "PDF 생성 가능",
                can_download=True,
                file_key=file_key,
                source_key="generated_pdf",
                space_name=event.space.name,
                activity_date=event.activity_date,
                amount=float(payment.final_amount or 0),
                currency=payment.currency,
            )
        )

    return items


def _build_space_receipt_items(space: Space, owner: User | None = None, *, locale: str | None = None) -> list[TrustReceiptItemResponse]:
    items: list[TrustReceiptItemResponse] = []
    issued_at = space.updated_at or space.created_at
    owner_name = owner.nickname if owner else None
    for config in SPACE_PROOF_PACKAGE_DOCUMENTS:
        file_key = stored_space_receipt_file_key(space, config.receipt_type)
        items.append(
            TrustReceiptItemResponse(
                receipt_id=f"space-{space.id}:{config.receipt_type}",
                payment_id=None,
                event_id=None,
                receipt_type=config.receipt_type,
                title=f"[{space.name}] {proof_document_title(config.receipt_type, locale)}",
                subtitle=space.name,
                description=proof_document_description(config.receipt_type, locale),
                issued_at=issued_at,
                issuer_name=owner_name,
                status="READY",
                status_label="PDF 다운로드 가능" if file_key else "PDF 생성 가능",
                can_download=True,
                file_key=file_key,
                source_key="generated_pdf",
                space_name=space.name,
                activity_date=None,
                amount=None,
                currency=None,
            )
        )
    return items


def _build_attendance_receipt_items(
    attendance: EventAttendanceLog,
    *,
    event: Event | None = None,
    space: Space | None = None,
    participant: User | None = None,
    has_event_review: bool = False,
    locale: str | None = None,
) -> list[TrustReceiptItemResponse]:
    if attendance.checked_out_at is None:
        return []
    issued_at = attendance.checked_out_at or attendance.updated_at or attendance.created_at
    event_title = getattr(event, "title", None)
    items: list[TrustReceiptItemResponse] = []
    for config in ATTENDANCE_PROOF_PACKAGE_DOCUMENTS:
        if config.receipt_type == "EVENT_REVIEW_RECEIPT" and not has_event_review:
            continue
        file_key = stored_attendance_receipt_file_key(attendance, config.receipt_type)
        items.append(
            TrustReceiptItemResponse(
                receipt_id=f"attendance-{attendance.id}:{config.receipt_type}",
                payment_id=None,
                event_id=getattr(event, "id", attendance.event_id),
                receipt_type=config.receipt_type,
                title=_format_receipt_title(event_title, proof_document_title(config.receipt_type, locale)),
                subtitle=event_title,
                description=proof_document_description(config.receipt_type, locale),
                issued_at=issued_at,
                issuer_name=(participant.nickname or participant.email) if participant else None,
                status="READY",
                status_label="PDF 다운로드 가능" if file_key else "PDF 생성 가능",
                can_download=True,
                file_key=file_key,
                source_key="attendance_log",
                space_name=getattr(space, "name", None),
                activity_date=getattr(event, "activity_date", None),
                amount=None,
                currency=None,
            )
        )
    return items


async def _attendance_receipt_item(
    db: AsyncSession,
    attendance: EventAttendanceLog,
    event: Event,
    space: Space,
    participant: User | None,
    receipt_type: str,
    locale: str | None,
) -> TrustReceiptItemResponse | None:
    has_review = await db.scalar(select(exists().where(
        EventReview.event_id == attendance.event_id,
        EventReview.user_id == attendance.user_id,
        EventReview.deleted_at.is_(None),
        EventReview.user_id != event.proposer_id,
    ))) if receipt_type == "EVENT_REVIEW_RECEIPT" else False
    return next((item for item in _build_attendance_receipt_items(
        attendance, event=event, space=space, participant=participant,
        has_event_review=bool(has_review), locale=locale,
    ) if item.receipt_type == receipt_type), None)


def _parse_receipt_id(receipt_id: str) -> tuple[str, int, str]:
    if ":" not in receipt_id:
        raise HTTPException(status_code=400, detail={"code": "INVALID_RECEIPT_ID", "content": "잘못된 receipt_id 형식입니다."})

    source_text, receipt_type = receipt_id.split(":", 1)
    if source_text.startswith("payment-") and source_text.removeprefix("payment-").isdigit():
        return "payment", int(source_text.removeprefix("payment-")), receipt_type
    if source_text.startswith("space-") and source_text.removeprefix("space-").isdigit():
        return "space", int(source_text.removeprefix("space-")), receipt_type
    if source_text.startswith("attendance-") and source_text.removeprefix("attendance-").isdigit():
        return "attendance", int(source_text.removeprefix("attendance-")), receipt_type
    if source_text.startswith("issue-") and source_text.removeprefix("issue-").isdigit():
        return "issue", int(source_text.removeprefix("issue-")), receipt_type
    if source_text.isdigit():
        return "payment", int(source_text), receipt_type
    raise HTTPException(status_code=400, detail={"code": "INVALID_RECEIPT_ID", "content": "잘못된 receipt_id 형식입니다."})


def _package_no(source_id: int, issued_at: datetime) -> str:
    issued_date_label = format_receipt_datetime_label(issued_at).split(" ", 1)[0]
    issued_date = issued_date_label.replace(".", "")
    if len(issued_date) != 8 or not issued_date.isdigit():
        issued_date = datetime.utcnow().strftime("%Y%m%d")
    return f"{brand.DOCUMENT_PREFIX}-{issued_date}-{source_id:04d}"


def _build_preview_response(
    receipt_item: TrustReceiptItemResponse,
    *,
    source_id: int,
    rows: list[tuple[str, str]],
    locale: str | None = None,
) -> TrustReceiptPreviewResponse:
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE.get(receipt_item.receipt_type)
    document_name = proof_document_title(config.receipt_type, locale) if config else receipt_item.description or receipt_item.title
    return TrustReceiptPreviewResponse(
        receipt_id=receipt_item.receipt_id,
        receipt_type=receipt_item.receipt_type,
        package_no=_package_no(source_id, receipt_item.issued_at),
        title=document_name,
        document_name=document_name,
        issued_at=receipt_item.issued_at,
        issued_at_label=format_receipt_datetime_label(receipt_item.issued_at),
        rows=[TrustReceiptPreviewRow(label=label, value=value) for label, value in rows],
        can_download=receipt_item.can_download,
    )


@router.get(
    "/receipts",
    response_model=TrustReceiptListResponse,
    description=(
        "[Trust 화면 Receipts] 내 평판/신뢰 화면 하단의 Receipts 카드 목록을 조회합니다.\n"
        "title은 동일한 영수증 종류를 이벤트별로 구분할 수 있도록 `[이벤트명] 영수증명` 형식으로 내려갑니다.\n"
        "공간 등록 승인, 이벤트 허가, 참여 신청, 결제/예약, 간단조정, 함께조정, 체크인/체크아웃, "
        "공간 리뷰, 이벤트 리뷰, 활동/계약 종료 확인서 10종을 반환합니다.\n"
        "결제 기록이 없는 무료 참여도 체크아웃 완료 로그가 있으면 attendance-{id}:ATTENDANCE_COMPLETION_RECEIPT를 반환하고, 참여자 리뷰를 작성한 경우 EVENT_REVIEW_RECEIPT도 함께 반환합니다.\n"
        "공간 리뷰는 제안자 리뷰, 이벤트 리뷰는 해당 참여자 리뷰만 반환하며 issuer_name은 리뷰 작성자입니다. 미작성 리뷰와 제안자 결제에 연결된 중복 이벤트 리뷰는 제외합니다.\n"
        "실시간 불편 요청은 issue-{id}:EVENT_ISSUE_RECEIPT로 반환합니다. 요청자·모임 제안자·공간 제공자·조치 담당자만 조회할 수 있고, 결제나 후기 작성 여부와 무관합니다.\n"
        "PDF 파일이 아직 생성되지 않은 항목도 다운로드 요청 시 서버가 PDF를 생성하므로 can_download=true로 내려갑니다."
    ),
    openapi_extra={
        "summary": "Trust Receipts 목록 조회",
        "x-summary-kr": "Trust Receipts 목록 조회",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/나의 평판·신뢰 (Receipts)",
    },
)
async def list_my_trust_receipts(
    limit: int = Query(20, ge=1, le=100, description="페이지 크기"),
    offset: int = Query(0, ge=0, description="페이지 오프셋"),
    locale: str | None = Query("ko", description="표시 언어 locale. en 요청 시 문서명/설명을 영어로 반환"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = normalize_locale(locale)
    peer_event_ids = await _peer_event_ids_for_user(db, user_id)

    stmt = (
        select(EventPayment)
        .join(Event, Event.id == EventPayment.event_id)
        .join(Space, Space.id == Event.space_id)
        .where(
            EventPayment.deleted_at.is_(None),
            EventPayment.status.in_(["COMPLETED", "CANCELLED"]),
            Event.deleted_at.is_(None),
            Space.deleted_at.is_(None),
            or_(
                EventPayment.user_id == user_id,
                Event.proposer_id == user_id,
                Space.owner_id == f"u_{user_id}",
                Event.id.in_(peer_event_ids) if peer_event_ids else False,
            ),
        )
        .options(
            selectinload(EventPayment.event).selectinload(Event.space),
            selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventPayment.event).selectinload(Event.proposer),
            selectinload(EventPayment.user),
        )
        .order_by(EventPayment.updated_at.desc(), EventPayment.id.desc())
    )
    result = await db.execute(stmt)
    payments = result.scalars().all()

    all_items: list[TrustReceiptItemResponse] = []
    review_keys = set((await db.execute(select(EventReview.event_id, EventReview.user_id).where(
        EventReview.event_id.in_({payment.event_id for payment in payments}),
        EventReview.deleted_at.is_(None),
    ))).all()) if payments else set()
    payment_event_user_keys: set[tuple[int, int]] = set()
    for payment in payments:
        payment_event_user_keys.add((payment.event_id, payment.user_id))
        allowed_receipt_types = _allowed_payment_receipt_types(payment, user_id, peer_event_ids)
        if (payment.event_id, payment.user_id) not in review_keys:
            allowed_receipt_types.discard("EVENT_REVIEW_RECEIPT")
        if (payment.event_id, payment.event.proposer_id) not in review_keys:
            allowed_receipt_types.discard("SPACE_REVIEW_RECEIPT")
        all_items.extend(_build_receipt_items(payment, allowed_receipt_types=allowed_receipt_types, locale=response_locale))

    attendance_stmt = (
        select(
            EventAttendanceLog,
            Event,
            Space,
            User,
            exists().where(
                EventReview.event_id == EventAttendanceLog.event_id,
                EventReview.user_id == EventAttendanceLog.user_id,
                EventReview.deleted_at.is_(None),
            ).label("has_event_review"),
        )
        .select_from(EventAttendanceLog)
        .join(Event, Event.id == EventAttendanceLog.event_id)
        .join(Space, Space.id == Event.space_id)
        .outerjoin(User, User.id == EventAttendanceLog.user_id)
        .where(
            or_(EventAttendanceLog.user_id == user_id, Event.proposer_id == user_id),
            EventAttendanceLog.deleted_at.is_(None),
            EventAttendanceLog.status == "CHECKED_OUT",
            EventAttendanceLog.checked_out_at.is_not(None),
            Event.deleted_at.is_(None),
            Space.deleted_at.is_(None),
        )
        .order_by(EventAttendanceLog.checked_out_at.desc(), EventAttendanceLog.id.desc())
    )
    attendance_result = await db.execute(attendance_stmt)
    for attendance, event, space, participant, has_event_review in attendance_result.all():
        if (attendance.event_id, attendance.user_id) in payment_event_user_keys:
            continue
        all_items.extend(
            _build_attendance_receipt_items(
                attendance,
                event=event,
                space=space,
                participant=participant,
                has_event_review=bool(has_event_review) and attendance.user_id != event.proposer_id,
                locale=response_locale,
            )
        )

    owner_spaces_stmt = (
        select(Space, User)
        .select_from(Space)
        .outerjoin(User, User.id == user_id)
        .where(
            Space.owner_id == f"u_{user_id}",
            Space.deleted_at.is_(None),
            Space.status == "completed",
        )
        .options(selectinload(Space.space_rule_sets))
        .order_by(Space.updated_at.desc(), Space.id.desc())
    )
    owner_spaces_result = await db.execute(owner_spaces_stmt)
    for space, owner in owner_spaces_result.all():
        all_items.extend(_build_space_receipt_items(space, owner, locale=response_locale))

    for issue, event, space, reporter in (await db.execute(_issue_receipt_query(user_id))).all():
        all_items.append(_build_issue_receipt_item(issue, event, space, reporter, response_locale))

    all_items.sort(key=lambda item: (item.issued_at, item.receipt_id), reverse=True)
    sliced = all_items[offset : offset + limit]
    return TrustReceiptListResponse(
        items=sliced,
        total_count=len(all_items),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/receipts/{receipt_id}/preview",
    response_model=TrustReceiptPreviewResponse,
    description=(
        "[Trust 화면 Receipts] 미리보기 버튼 클릭 시 증명 패키지 문서 내용을 JSON으로 조회합니다.\n"
        "목록의 receipt_id를 그대로 전달하면 문서명, 패키지 번호, 발급일시, 상세 row, 하단 안내 문구를 반환합니다.\n"
        "다운로드 파일은 생성하지 않으며, 저장/다운로드 버튼은 기존 download-url API를 사용합니다.\n\n"
        f"{RECEIPT_PREVIEW_ROW_DOC}"
    ),
    openapi_extra={
        "summary": "Trust Receipt 미리보기 조회",
        "x-summary-kr": "Trust Receipt 미리보기 조회",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/나의 평판·신뢰 (Receipts 미리보기)",
    },
)
async def get_trust_receipt_preview(
    receipt_id: str,
    locale: str | None = Query("ko", description="표시 언어 locale. en 요청 시 문서명을 영어로 반환"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = normalize_locale(locale)
    source_type, source_id, receipt_type = _parse_receipt_id(receipt_id)

    if source_type == "issue":
        receipt_item, rows = await _issue_receipt_data(db, user_id, source_id, receipt_type, response_locale)
        return _build_preview_response(receipt_item, source_id=source_id, rows=rows, locale=response_locale)

    if source_type == "space":
        stmt = (
            select(Space, User)
            .select_from(Space)
            .outerjoin(User, User.id == user_id)
            .where(
                Space.id == source_id,
                Space.owner_id == f"u_{user_id}",
                Space.deleted_at.is_(None),
            )
            .options(selectinload(Space.space_rule_sets))
        )
        result = await db.execute(stmt)
        row = result.one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        space, owner = row
        receipt_item = next(
            (item for item in _build_space_receipt_items(space, owner, locale=response_locale) if item.receipt_type == receipt_type),
            None,
        )
        if receipt_item is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        rows = build_space_receipt_preview_rows(space, owner, receipt_type)
        return _build_preview_response(receipt_item, source_id=source_id, rows=rows, locale=response_locale)

    if source_type == "attendance":
        stmt = (
            select(EventAttendanceLog, Event, Space, User)
            .select_from(EventAttendanceLog)
            .join(Event, Event.id == EventAttendanceLog.event_id)
            .join(Space, Space.id == Event.space_id)
            .outerjoin(User, User.id == EventAttendanceLog.user_id)
            .where(
                EventAttendanceLog.id == source_id,
                or_(EventAttendanceLog.user_id == user_id, Event.proposer_id == user_id),
                EventAttendanceLog.deleted_at.is_(None),
                Event.deleted_at.is_(None),
                Space.deleted_at.is_(None),
            )
        )
        result = await db.execute(stmt)
        row = result.one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        attendance, event, space, participant = row
        receipt_item = await _attendance_receipt_item(
            db, attendance, event, space, participant, receipt_type, response_locale,
        )
        if receipt_item is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        rows = await build_attendance_receipt_preview_rows(db, attendance, receipt_type)
        return _build_preview_response(receipt_item, source_id=source_id, rows=rows, locale=response_locale)

    stmt = (
        select(EventPayment)
        .where(
            EventPayment.id == source_id,
            EventPayment.deleted_at.is_(None),
        )
        .options(
            selectinload(EventPayment.event).selectinload(Event.space),
            selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventPayment.event).selectinload(Event.proposer),
            selectinload(EventPayment.user),
            selectinload(EventPayment.event).selectinload(Event.deliberation),
        )
    )
    result = await db.execute(stmt)
    payment = result.scalar_one_or_none()
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})

    receipt_item = await _payment_receipt_item_for_user(
        db,
        payment=payment,
        receipt_type=receipt_type,
        user_id=user_id,
        locale=response_locale,
    )
    if receipt_item is None:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})

    rows = await build_payment_receipt_preview_rows(db, payment, receipt_type)
    return _build_preview_response(receipt_item, source_id=source_id, rows=rows, locale=response_locale)


@router.get(
    "/receipts/{receipt_id}/download-url",
    response_model=TrustReceiptDownloadUrlResponse,
    description=(
        "[Trust 화면 Receipts] 다운로드 아이콘 클릭 시 파일 다운로드용 presigned URL을 조회합니다.\n"
        "아직 파일이 생성되지 않은 receipt는 can_download=false로 반환합니다."
    ),
    openapi_extra={
        "summary": "Trust Receipt 다운로드 URL 조회",
        "x-summary-kr": "Trust Receipt 다운로드 URL 조회",
        "x-client-scope": "FE",
        "x-screen-id": "Trust/나의 평판·신뢰 (Receipts 다운로드)",
    },
)
async def get_trust_receipt_download_url(
    receipt_id: str,
    locale: str | None = Query("ko", description="PDF 문서 제목 locale. en 요청 시 영어 제목으로 PDF를 생성"),
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    user_id = int(user_data["user_id"])
    response_locale = normalize_locale(locale)
    source_type, source_id, receipt_type = _parse_receipt_id(receipt_id)

    if source_type == "issue":
        receipt_item, rows = await _issue_receipt_data(db, user_id, source_id, receipt_type, response_locale)
        # Rebuild from current actions/evaluation so pending-request PDFs cannot
        # become stale after the operator completes the request.
        pdf_bytes = generate_issue_receipt_pdf(rows, title=receipt_item.subtitle or "", locale=response_locale)
        file_key = proof_package_file_key("issue", source_id, receipt_type, receipt_item.title)
        s3 = S3FileUtil()
        s3.upload_file_bytes(file_key, pdf_bytes, PDF_CONTENT_TYPE)
        return TrustReceiptDownloadUrlResponse(receipt_id=receipt_id, can_download=True, download_url=s3.generate_download_presigned_url(file_key))

    if source_type == "space":
        stmt = (
            select(Space, User)
            .select_from(Space)
            .outerjoin(User, User.id == user_id)
            .where(
                Space.id == source_id,
                Space.owner_id == f"u_{user_id}",
                Space.deleted_at.is_(None),
            )
            .options(selectinload(Space.space_rule_sets))
        )
        result = await db.execute(stmt)
        row = result.one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        space, owner = row
        receipt_item = next(
            (item for item in _build_space_receipt_items(space, owner, locale=response_locale) if item.receipt_type == receipt_type),
            None,
        )
        if receipt_item is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        file_key = receipt_item.file_key
        if not file_key:
            pdf_bytes = generate_space_receipt_pdf(space, owner, receipt_type, locale=response_locale)
            file_key = proof_package_file_key("space", space.id, receipt_type, receipt_item.title)
            S3FileUtil().upload_file_bytes(file_key, pdf_bytes, PDF_CONTENT_TYPE)
            store_space_receipt_file_key(space, receipt_type, file_key)
            await db.commit()
        download_url = S3FileUtil().generate_download_presigned_url(file_key)
        return TrustReceiptDownloadUrlResponse(
            success=True,
            receipt_id=receipt_id,
            can_download=True,
            download_url=download_url,
            message=None,
        )

    if source_type == "attendance":
        stmt = (
            select(EventAttendanceLog, Event, Space, User)
            .select_from(EventAttendanceLog)
            .join(Event, Event.id == EventAttendanceLog.event_id)
            .join(Space, Space.id == Event.space_id)
            .outerjoin(User, User.id == EventAttendanceLog.user_id)
            .where(
                EventAttendanceLog.id == source_id,
                or_(EventAttendanceLog.user_id == user_id, Event.proposer_id == user_id),
                EventAttendanceLog.deleted_at.is_(None),
                Event.deleted_at.is_(None),
                Space.deleted_at.is_(None),
            )
        )
        result = await db.execute(stmt)
        row = result.one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        attendance, event, space, participant = row
        receipt_item = await _attendance_receipt_item(
            db, attendance, event, space, participant, receipt_type, response_locale,
        )
        if receipt_item is None:
            raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})
        file_key = receipt_item.file_key
        if not file_key:
            pdf_bytes = await generate_attendance_receipt_pdf(db, attendance, receipt_type, locale=response_locale)
            file_key = proof_package_file_key("attendance", attendance.id, receipt_type, receipt_item.title)
            S3FileUtil().upload_file_bytes(file_key, pdf_bytes, PDF_CONTENT_TYPE)
            store_attendance_receipt_file_key(attendance, receipt_type, file_key)
            await db.commit()
        download_url = S3FileUtil().generate_download_presigned_url(file_key)
        return TrustReceiptDownloadUrlResponse(
            success=True,
            receipt_id=receipt_id,
            can_download=True,
            download_url=download_url,
            message=None,
        )

    stmt = (
        select(EventPayment)
        .where(
            EventPayment.id == source_id,
            EventPayment.deleted_at.is_(None),
        )
        .options(
            selectinload(EventPayment.event).selectinload(Event.space),
            selectinload(EventPayment.event).selectinload(Event.space).selectinload(Space.space_rule_sets),
            selectinload(EventPayment.event).selectinload(Event.proposer),
            selectinload(EventPayment.user),
            selectinload(EventPayment.event).selectinload(Event.deliberation),
        )
    )
    result = await db.execute(stmt)
    payment = result.scalar_one_or_none()
    if payment is None:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})

    receipt_item = await _payment_receipt_item_for_user(
        db,
        payment=payment,
        receipt_type=receipt_type,
        user_id=user_id,
        locale=response_locale,
    )
    if receipt_item is None:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "content": "영수증을 찾을 수 없습니다."})

    file_key = receipt_item.file_key
    if not file_key:
        pdf_bytes = await generate_payment_receipt_pdf(db, payment, receipt_type, locale=response_locale)
        file_key = proof_package_file_key("payment", payment.id, receipt_type, receipt_item.title)
        S3FileUtil().upload_file_bytes(file_key, pdf_bytes, PDF_CONTENT_TYPE)
        store_payment_receipt_file_key(payment, receipt_type, file_key)
        await db.commit()

    download_url = S3FileUtil().generate_download_presigned_url(file_key)
    return TrustReceiptDownloadUrlResponse(
        success=True,
        receipt_id=receipt_id,
        can_download=True,
        download_url=download_url,
        message=None,
    )
