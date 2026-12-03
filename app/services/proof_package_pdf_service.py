from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from html import escape
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.brand import brand
from app.i18n.messages import translate
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_deliberations import EventDeliberation
from app.models.event_payments import EventPayment
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.spaces import Space
from app.models.users import User
from app.utils.timezone_utils import KST, UTC


PDF_CONTENT_TYPE = "application/pdf"
PROOF_PACKAGE_FILE_ROOT = "trust-proof-packages"
FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
FONT_REGULAR = "WesharingNanumGothic"
FONT_BOLD = "WesharingNanumGothicBold"


@dataclass(frozen=True)
class ProofPackageDocumentConfig:
    receipt_type: str
    title: str
    description: str
    scope: str

    def localized_title(self, locale: str | None = None) -> str:
        return translate(f"proof.{self.receipt_type}.title", locale)

    def localized_description(self, locale: str | None = None) -> str:
        return translate(f"proof.{self.receipt_type}.description", locale)


PROOF_PACKAGE_DOCUMENT_CONFIGS: tuple[ProofPackageDocumentConfig, ...] = (
    ProofPackageDocumentConfig(
        receipt_type="SPACE_APPROVAL_RECEIPT",
        title="공간 등록 승인 완료 내역",
        description="공간 등록 승인 상태와 운영 가능 상태 기록",
        scope="space",
    ),
    ProofPackageDocumentConfig(
        receipt_type="EVENT_PERMIT_RECEIPT",
        title="이벤트 공간 이용/활동 허가서",
        description="이벤트 허가 방식, 이용 일시, 이용수칙 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="PARTICIPATION_CONFIRMATION_RECEIPT",
        title="참여 신청 확인서",
        description="참여 신청 완료 상태와 수칙 확인 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="PAYMENT_RESERVATION_RECEIPT",
        title="결제/환불/예약 확정 내역",
        description="결제 상태, 최종 금액, 환불 기준, 예약 확정 상태",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="LIGHT_DELIBERATION_RESULT_RECEIPT",
        title="간단조정 결과 기록",
        description="간단조정 전/후 조건, 결정 결과, 결정자 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="GENERAL_DELIBERATION_RESULT_RECEIPT",
        title="함께조정 결과 기록",
        description="피어 검토 참여와 최종 조정 결정 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="ATTENDANCE_COMPLETION_RECEIPT",
        title="체크인·체크아웃 완료 내역",
        description="체크인/체크아웃 시간과 이용 완료 상태 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="SPACE_REVIEW_RECEIPT",
        title="공간 리뷰 내역",
        description="공간 이용 후 공간 대상 리뷰 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="EVENT_REVIEW_RECEIPT",
        title="이벤트 리뷰 내역",
        description="이벤트 참여 후 이벤트 대상 리뷰 기록",
        scope="payment",
    ),
    ProofPackageDocumentConfig(
        receipt_type="EVENT_ISSUE_RECEIPT",
        title="이슈·피드백 요청 및 조치 내역",
        description="모임 진행 중 불편 요청, 조치 내용과 요청자의 평가 기록",
        scope="issue",
    ),
    ProofPackageDocumentConfig(
        receipt_type="CONTRACT_CLOSURE_RECEIPT",
        title="활동/계약 종료 확인서",
        description="증명 패키지와 연결된 계약 종료 및 정산 상태 기록",
        scope="payment",
    ),
)

PROOF_PACKAGE_DOCUMENTS_BY_TYPE = {item.receipt_type: item for item in PROOF_PACKAGE_DOCUMENT_CONFIGS}
PAYMENT_PROOF_PACKAGE_DOCUMENTS = tuple(item for item in PROOF_PACKAGE_DOCUMENT_CONFIGS if item.scope == "payment")
SPACE_PROOF_PACKAGE_DOCUMENTS = tuple(item for item in PROOF_PACKAGE_DOCUMENT_CONFIGS if item.scope == "space")
ATTENDANCE_PROOF_PACKAGE_DOCUMENTS = (
    PROOF_PACKAGE_DOCUMENTS_BY_TYPE["ATTENDANCE_COMPLETION_RECEIPT"],
    PROOF_PACKAGE_DOCUMENTS_BY_TYPE["EVENT_REVIEW_RECEIPT"],
)


def proof_document_title(receipt_type: str, locale: str | None = None) -> str:
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE.get(receipt_type)
    if config is None:
        return receipt_type
    return config.localized_title(locale)


def proof_document_description(receipt_type: str, locale: str | None = None) -> str:
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE.get(receipt_type)
    if config is None:
        return ""
    return config.localized_description(locale)


def build_issue_receipt_preview_rows(issue, event, space, reporter, handler=None) -> list[tuple[str, str]]:
    metadata = issue.metadata_json if isinstance(issue.metadata_json, dict) else {}
    evaluations = metadata.get("evaluations") if isinstance(metadata.get("evaluations"), dict) else {}
    evaluation = evaluations.get(str(issue.reporter_user_id)) or {}
    evaluation = evaluation if isinstance(evaluation, dict) else {}
    status = {"NEW": "요청 접수", "IN_PROGRESS": "조치 중", "RESOLVED": "조치 완료", "UNRESOLVABLE": "조치 불가"}.get(issue.status, issue.status)
    result = {"FULLY_RESOLVED": "전체 해결", "PARTIALLY_RESOLVED": "부분 해결", "UNRESOLVABLE": "조치 불가"}.get(metadata.get("resolution_result"), metadata.get("resolution_result"))
    return [
        ("문서명", "이슈·피드백 요청 및 조치 내역"), ("모임명", _text(event.title)), ("공간명", _text(space.name)),
        ("요청자", _text(getattr(reporter, "nickname", None))), ("요청 일시", _format_datetime(issue.reported_at)),
        ("요청 유형", {"NOISE": "소음", "TEMPERATURE": "온도", "WIFI": "와이파이", "SEAT": "좌석", "FOOD": "음식", "ETC": "기타"}.get(issue.category, _text(issue.category))), ("요청 제목", _text(issue.title)), ("요청 내용", _text(issue.description)),
        ("처리 상태", _text(status)), ("조치 담당자", _text(getattr(handler, "nickname", None))),
        ("조치 내용", _text(metadata.get("action_note"))), ("조치 일시", _format_datetime(metadata.get("handled_at"))),
        ("조치 결과", _text(result)), ("조치 불가 사유", _text(metadata.get("unresolvable_reason"))),
        ("완료 일시", _format_datetime(issue.resolved_at)),
        ("요청자 평가", {"SATISFIED": "만족", "NEEDS_IMPROVEMENT": "개선 필요"}.get(evaluation.get("result"), "미제출")),
        ("평가 의견", _text(evaluation.get("comment"))),
    ]


def generate_issue_receipt_pdf(rows: list[tuple[str, str]], *, title: str, locale: str | None = None) -> bytes:
    return _build_pdf(proof_document_title("EVENT_ISSUE_RECEIPT", locale), rows, subject=title)


def _register_fonts() -> None:
    regular_path = FONT_DIR / "NanumGothic-Regular.ttf"
    bold_path = FONT_DIR / "NanumGothic-Bold.ttf"
    if regular_path.exists() and bold_path.exists():
        try:
            pdfmetrics.getFont(FONT_REGULAR)
        except KeyError:
            pdfmetrics.registerFont(TTFont(FONT_REGULAR, str(regular_path)))
        try:
            pdfmetrics.getFont(FONT_BOLD)
        except KeyError:
            pdfmetrics.registerFont(TTFont(FONT_BOLD, str(bold_path)))
        return

    for font_name in ("HYSMyeongJo-Medium", "HYGothic-Medium"):
        try:
            pdfmetrics.getFont(font_name)
        except KeyError:
            pdfmetrics.registerFont(UnicodeCIDFont(font_name))


def _active_font_names() -> tuple[str, str]:
    if (FONT_DIR / "NanumGothic-Regular.ttf").exists() and (FONT_DIR / "NanumGothic-Bold.ttf").exists():
        return FONT_REGULAR, FONT_BOLD
    return "HYSMyeongJo-Medium", "HYGothic-Medium"


def _now_kst() -> datetime:
    return datetime.now(timezone.utc).astimezone(KST)


def _as_kst(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(KST)


def _format_datetime(value: datetime | str | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return "-"
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return _format_datetime(parsed)
        except ValueError:
            return text
    return (_as_kst(value) or value).strftime("%Y.%m.%d %H:%M")


def format_receipt_datetime_label(value: datetime | str | None) -> str:
    return _format_datetime(value)


def _format_date(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime):
        return _format_datetime(value).split(" ")[0]
    text = str(value).strip()
    if not text:
        return "-"
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").strftime("%Y.%m.%d")
    except ValueError:
        return text


def _format_amount(value: Any, currency: str | None = "KRW") -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0
    suffix = "원" if (currency or "KRW").upper() == "KRW" else f" {currency}"
    if amount == int(amount):
        return f"{int(amount):,}{suffix}"
    return f"{amount:,.2f}{suffix}"


def _text(value: Any, default: str = "-") -> str:
    if value is None:
        return default
    if isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
        return ", ".join(items) if items else default
    if isinstance(value, dict):
        items = [f"{key}: {item}" for key, item in value.items() if item not in (None, "", [])]
        return ", ".join(items) if items else default
    text = str(value).strip()
    return text if text else default


def _user_name(user: User | None) -> str:
    if user is None:
        return "-"
    return _text(user.nickname or user.email or f"user-{user.id}")


def _owner_user_id(space: Space | None) -> int | None:
    if space is None:
        return None
    owner_id = str(space.owner_id or "")
    if owner_id.startswith("u_") and owner_id[2:].isdigit():
        return int(owner_id[2:])
    return None


def _space_owner_label(space: Space | None, owner: User | None = None) -> str:
    if owner is not None:
        return _user_name(owner)
    owner_id = _owner_user_id(space)
    return f"user-{owner_id}" if owner_id else _text(getattr(space, "owner_id", None))


def _event_window_label(event: Event | None) -> str:
    if event is None:
        return "-"
    if event.activity_start_at and event.activity_end_at:
        start = _format_datetime(event.activity_start_at)
        end = _format_datetime(event.activity_end_at)
        return f"{start} - {end.split(' ', 1)[-1] if end != '-' else '-'}"
    date_label = _format_date(event.activity_date)
    end_date_label = _format_date(event.activity_end_date) if event.activity_end_date else date_label
    start_time = event.start_time or ""
    end_time = event.end_time or ""
    if date_label == end_date_label:
        return f"{date_label} {start_time} - {end_time}".strip()
    return f"{date_label} {start_time} - {end_date_label} {end_time}".strip()


def _approval_method_label(event: Event | None) -> str:
    status = str(getattr(event, "proposal_check_status", "") or "")
    mapping = {
        "AUTO_PASS": "자동허가",
        "LIGHT_DELIBERATION": "간단조정",
        "GENERAL_DELIBERATION": "함께조정",
    }
    return mapping.get(status, status or "-")


def _payment_status_label(payment: EventPayment | None) -> str:
    status = str(getattr(payment, "status", "") or "")
    mapping = {
        "DRAFT": "결제 준비",
        "PAYMENT_CREATED": "결제 진행 중",
        "COMPLETED": "결제 완료(무료 포함)",
        "CANCELLED": "환불/예약 취소",
        "FAILED": "결제 실패",
    }
    return mapping.get(status, status or "-")


def _rules_label(space: Space | None) -> str:
    if space is None:
        return "-"
    parts = []
    noise_rule = getattr(space, "noise_rule", None)
    cleanup_rule = getattr(space, "cleanup_rule", None)
    safety_rule = getattr(space, "safety_rule", None)
    if noise_rule:
        parts.append(f"소음 기준: {noise_rule}")
    if cleanup_rule:
        parts.append(f"정리 기준: {cleanup_rule}")
    if safety_rule:
        parts.append(f"안전수칙: {safety_rule}")
    if not parts and space.space_rule_sets:
        active = next((item for item in space.space_rule_sets if item.is_active), space.space_rule_sets[0])
        admin_rules = active.admin_rules if isinstance(active.admin_rules, dict) else {}
        for key in ("noise_rule", "cleanup_rule", "safety_rule", "operation_notes"):
            if admin_rules.get(key):
                parts.append(str(admin_rules[key]))
    return ", ".join(parts) if parts else "공간에서 안내한 이용수칙 준수"


def _receipt_store(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    store = payload.get("trust_receipt_files")
    return store if isinstance(store, dict) else {}


def stored_payment_receipt_file_key(payment: EventPayment, receipt_type: str) -> str | None:
    item = _receipt_store(payment.external_payment_payload).get(receipt_type)
    return item.get("file_key") if isinstance(item, dict) and isinstance(item.get("file_key"), str) else None


def stored_space_receipt_file_key(space: Space, receipt_type: str) -> str | None:
    item = _receipt_store(space.space_infos).get(receipt_type)
    return item.get("file_key") if isinstance(item, dict) and isinstance(item.get("file_key"), str) else None


def stored_attendance_receipt_file_key(attendance: EventAttendanceLog, receipt_type: str) -> str | None:
    item = _receipt_store(attendance.metadata_json).get(receipt_type)
    return item.get("file_key") if isinstance(item, dict) and isinstance(item.get("file_key"), str) else None


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", value.strip())
    return cleaned.strip("._-") or "receipt"


def proof_package_file_key(scope: str, source_id: int, receipt_type: str, title: str) -> str:
    issued = _now_kst().strftime("%Y%m%d%H%M%S")
    filename = f"{_safe_filename_part(title)}_{issued}.pdf"
    return f"files/{PROOF_PACKAGE_FILE_ROOT}/{scope}/{source_id}/{receipt_type}/{filename}"


def store_payment_receipt_file_key(payment: EventPayment, receipt_type: str, file_key: str) -> None:
    payload = dict(payment.external_payment_payload or {})
    store = dict(payload.get("trust_receipt_files") or {})
    store[receipt_type] = {"file_key": file_key, "content_type": PDF_CONTENT_TYPE, "generated_at": _now_kst().isoformat()}
    payload["trust_receipt_files"] = store
    payment.external_payment_payload = payload


def store_space_receipt_file_key(space: Space, receipt_type: str, file_key: str) -> None:
    payload = dict(space.space_infos or {})
    store = dict(payload.get("trust_receipt_files") or {})
    store[receipt_type] = {"file_key": file_key, "content_type": PDF_CONTENT_TYPE, "generated_at": _now_kst().isoformat()}
    payload["trust_receipt_files"] = store
    space.space_infos = payload


def store_attendance_receipt_file_key(attendance: EventAttendanceLog, receipt_type: str, file_key: str) -> None:
    payload = dict(attendance.metadata_json or {})
    store = dict(payload.get("trust_receipt_files") or {})
    store[receipt_type] = {"file_key": file_key, "content_type": PDF_CONTENT_TYPE, "generated_at": _now_kst().isoformat()}
    payload["trust_receipt_files"] = store
    attendance.metadata_json = payload


async def load_payment_receipt_context(db: AsyncSession, payment: EventPayment) -> dict[str, Any]:
    event = payment.event
    if event is None:
        return {"payment": payment}

    owner = None
    owner_id = _owner_user_id(event.space)
    if owner_id:
        owner = await db.get(User, owner_id)

    deliberation = event.deliberation
    if deliberation is None:
        result = await db.execute(select(EventDeliberation).where(EventDeliberation.event_id == event.id))
        deliberation = result.scalar_one_or_none()

    attendance_result = await db.execute(
        select(EventAttendanceLog)
        .where(EventAttendanceLog.event_id == event.id)
        .order_by(EventAttendanceLog.checked_in_at.asc())
    )
    attendance_logs = attendance_result.scalars().all()

    review_result = await db.execute(
        select(EventReview)
        .where(EventReview.event_id == event.id, EventReview.deleted_at.is_(None))
        .order_by(EventReview.created_at.desc(), EventReview.id.desc())
    )
    reviews = review_result.scalars().all()

    return {
        "payment": payment,
        "event": event,
        "space": event.space,
        "proposer": event.proposer,
        "payer": payment.user,
        "owner": owner,
        "deliberation": deliberation,
        "attendance_logs": attendance_logs,
        "reviews": reviews,
    }


async def load_attendance_receipt_context(db: AsyncSession, attendance: EventAttendanceLog) -> dict[str, Any]:
    event = await db.get(Event, attendance.event_id)
    space = await db.get(Space, event.space_id) if event is not None else None
    participant = await db.get(User, attendance.user_id)
    proposer = await db.get(User, event.proposer_id) if event is not None else None
    owner = None
    owner_id = _owner_user_id(space)
    if owner_id:
        owner = await db.get(User, owner_id)

    payment = None
    if event is not None:
        result = await db.execute(
            select(EventPayment)
            .where(
                EventPayment.event_id == event.id,
                EventPayment.user_id == attendance.user_id,
                EventPayment.deleted_at.is_(None),
            )
            .order_by(EventPayment.updated_at.desc(), EventPayment.id.desc())
        )
        payment = result.scalar_one_or_none()

    review = None
    if event is not None:
        review = (
            await db.execute(
                select(EventReview)
                .where(
                    EventReview.event_id == event.id,
                    EventReview.user_id == attendance.user_id,
                    EventReview.deleted_at.is_(None),
                )
                .order_by(EventReview.created_at.desc(), EventReview.id.desc())
            )
        ).scalar_one_or_none()

    return {
        "attendance": attendance,
        "event": event,
        "space": space,
        "participant": participant,
        "proposer": proposer,
        "owner": owner,
        "payment": payment,
        "review": review,
    }


def _find_review(context: dict[str, Any], *, user_id: int | None = None, exclude_user_id: int | None = None) -> EventReview | None:
    reviews = context.get("reviews") or []
    if user_id is not None:
        for review in reviews:
            if int(review.user_id) == int(user_id):
                return review
        return None
    if exclude_user_id is not None:
        for review in reviews:
            if int(review.user_id) != int(exclude_user_id):
                return review
        return None
    return reviews[0] if reviews else None


def _deliberation_adjustment_summary(deliberation: EventDeliberation | None) -> tuple[str, str, str, str]:
    if deliberation is None or not isinstance(deliberation.approval_context, dict):
        return "-", "-", "-", "-"
    context = deliberation.approval_context
    light = context.get("light_adjustment") if isinstance(context.get("light_adjustment"), dict) else {}
    applied = light.get("applied_policy") if isinstance(light.get("applied_policy"), dict) else {}
    approved = applied.get("approved_adjustments")
    if isinstance(approved, dict):
        targets = ", ".join(str(key) for key in approved.keys()) or "-"
        after = _text(approved)
        return targets, "-", after, _text(light.get("owner_review", {}).get("decision") if isinstance(light.get("owner_review"), dict) else "승인")
    if isinstance(approved, list) and approved:
        targets = ", ".join(_text(item.get("field_key") or item.get("label")) for item in approved if isinstance(item, dict))
        before = ", ".join(_text(item.get("current_value")) for item in approved if isinstance(item, dict))
        after = ", ".join(_text(item.get("proposed_value")) for item in approved if isinstance(item, dict))
        return targets or "-", before or "-", after or "-", "승인"
    selected = context.get("selected_option") or context.get("api_and_d_deliberate")
    return _text(context.get("change_targets") or context.get("conflict_points")), "-", _text(selected), _text(context.get("decision") or context.get("result"))


def _payment_rows(receipt_type: str, context: dict[str, Any]) -> list[tuple[str, str]]:
    payment: EventPayment = context["payment"]
    event: Event | None = context.get("event")
    space: Space | None = context.get("space")
    proposer: User | None = context.get("proposer")
    owner: User | None = context.get("owner")
    payer: User | None = context.get("payer")
    deliberation: EventDeliberation | None = context.get("deliberation")
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    issued_at = _format_datetime(_now_kst())

    common = {
        "문서명": config.title,
        "발급일시": issued_at,
        "이벤트명": _text(getattr(event, "title", None)),
        "공간명": _text(getattr(space, "name", None)),
    }

    if receipt_type == "EVENT_PERMIT_RECEIPT":
        return list(common.items()) + [
            ("이벤트 제안자", _user_name(proposer)),
            ("공간 운영자", _space_owner_label(space, owner)),
            ("이용일시", _event_window_label(event)),
            ("허가 방식", _approval_method_label(event)),
            ("허가 상태", "허가 완료" if getattr(event, "lifecycle_status", None) in {"APPROVED", "PAYMENT_PENDING", "PAYMENT_COMPLETED", "EVENT_IN_PROGRESS", "EVENT_COMPLETED"} else _text(getattr(event, "lifecycle_status", None))),
            ("출입방법", _text(getattr(space, "entry_method", None))),
            ("주요 이용수칙", _rules_label(space)),
            ("비고", "상세 출입 안내는 별도 알림 또는 안내 팝업으로 제공됩니다."),
        ]

    if receipt_type == "PARTICIPATION_CONFIRMATION_RECEIPT":
        return list(common.items()) + [
            ("참여자", _user_name(payer)),
            ("활동일시", _event_window_label(event)),
            ("신청일시", _format_datetime(payment.created_at)),
            ("참여 상태", "참여 신청 완료"),
            ("참여 수칙 확인", "완료" if payment.agreed_term_ids else "확인 필요"),
            ("취소 기준", "이용 시작 24시간 전까지 100% 환불 / 24시간 이내 환불 불가"),
            ("출입방법", _text(getattr(space, "entry_method", None))),
        ]

    if receipt_type == "PAYMENT_RESERVATION_RECEIPT":
        return list(common.items()) + [
            ("결제자", _user_name(payer)),
            ("예약 상태", "예약 취소" if payment.status == "CANCELLED" else "예약 확정"),
            ("결제 상태", _payment_status_label(payment)),
            ("기본 이용료", _format_amount(payment.base_amount, payment.currency)),
            ("레벨 할인", f"-{_format_amount(payment.level_discount_amount, payment.currency)}"),
            ("리스크 추가요금", f"+{_format_amount(payment.risk_surcharge_amount, payment.currency)}"),
            ("예방 크레딧", f"-{_format_amount(payment.expected_credit_amount, payment.currency)}"),
            ("플랫폼 운영비", f"+{_format_amount(payment.community_operation_fee_amount, payment.currency)}"),
            ("최종 결제금액", _format_amount(payment.final_amount, payment.currency)),
            ("환불 기준", "이용 시작 24시간 전까지 전액 환불"),
        ]

    if receipt_type in {"LIGHT_DELIBERATION_RESULT_RECEIPT", "GENERAL_DELIBERATION_RESULT_RECEIPT"}:
        targets, before, after, decision = _deliberation_adjustment_summary(deliberation)
        is_general = receipt_type == "GENERAL_DELIBERATION_RESULT_RECEIPT"
        rows = list(common.items()) + [
            ("조정 방식", "함께조정" if is_general else "간단조정"),
        ]
        if is_general:
            target = int(getattr(deliberation, "peer_response_target_count", 0) or 0)
            count = int(getattr(deliberation, "peer_response_count", 0) or 0)
            rows.append(("검토 참여자", f"{target}명 중 {count}명 확인 완료" if target else "검토 참여자 기록 없음"))
        rows.extend(
            [
                ("조정 대상", targets),
                ("조정 전 조건" if not is_general else "현재 조건", before),
                ("조정 후 조건" if not is_general else "제안 조건", after),
                ("결정 결과" if not is_general else "검토 결과", decision),
                ("결정자" if not is_general else "최종 결정자", _space_owner_label(space, owner)),
                ("완료일시", _format_datetime(getattr(deliberation, "completed_at", None) or payment.updated_at)),
            ]
        )
        return rows

    if receipt_type == "ATTENDANCE_COMPLETION_RECEIPT":
        logs = context.get("attendance_logs") or []
        log = next((item for item in logs if item.user_id == payment.user_id), logs[0] if logs else None)
        return list(common.items()) + [
            ("참여자 또는 제안자", _user_name(payer)),
            ("체크인 시간", _format_datetime(getattr(log, "checked_in_at", None))),
            ("체크아웃 시간", _format_datetime(getattr(log, "checked_out_at", None))),
            ("이용 상태", "이용 완료" if getattr(log, "checked_out_at", None) else "체크아웃 미완료"),
            ("확인 방식", _text(getattr(log, "source", None) or "시스템 확인")),
            ("비고", "체크인과 체크아웃이 모두 완료된 이용 기록입니다."),
        ]

    if receipt_type == "SPACE_REVIEW_RECEIPT":
        proposer_user_id = getattr(event, "proposer_id", None)
        review = _find_review(context, user_id=proposer_user_id) if proposer_user_id is not None else None
        rating = getattr(review, "space_rating", None) or getattr(review, "overall_experience_rating", None)
        content = _text(getattr(review, "one_line_comment", None) or getattr(review, "additional_comments", None) or getattr(review, "atmosphere_keywords", None))
        return [
            ("문서명", config.title),
            ("발급일시", issued_at),
            ("공간명", _text(getattr(space, "name", None))),
            ("관련 이벤트", _text(getattr(event, "title", None))),
            ("작성자", _user_name(proposer)),
            ("리뷰 대상", "공간 이용 경험"),
            ("작성일시", _format_datetime(getattr(review, "created_at", None))),
            ("작성 상태", "공간 리뷰 작성 완료" if review else "리뷰 미작성"),
            ("평점", f"{rating} / 5" if rating else "-"),
            ("내용", content),
        ]

    if receipt_type == "EVENT_REVIEW_RECEIPT":
        review = None
        proposer_user_id = getattr(event, "proposer_id", None)
        if proposer_user_id is not None and int(payment.user_id) != int(proposer_user_id):
            review = _find_review(context, user_id=payment.user_id)
        rating = getattr(review, "overall_experience_rating", None)
        content = _text(getattr(review, "final_open_comments", None) or getattr(review, "one_line_comment", None) or getattr(review, "additional_comments", None))
        reviewer = _user_name(payer) if review is not None and int(review.user_id) == int(payment.user_id) else (f"user-{review.user_id}" if review else "-")
        return list(common.items()) + [
            ("작성자", reviewer),
            ("리뷰 대상", "이벤트/활동 경험"),
            ("작성일시", _format_datetime(getattr(review, "created_at", None))),
            ("작성 상태", "이벤트 리뷰 작성 완료" if review else "리뷰 미작성"),
            ("평점", f"{rating} / 5" if rating else "-"),
            ("내용", content),
        ]

    if receipt_type == "CONTRACT_CLOSURE_RECEIPT":
        package_no = f"{brand.DOCUMENT_PREFIX}-{_now_kst().strftime('%Y%m%d')}-{payment.id:04d}"
        return [
            ("문서명", config.title),
            ("발급일시", issued_at),
            ("패키지 번호", package_no),
            ("이벤트명", _text(getattr(event, "title", None))),
            ("공간명", _text(getattr(space, "name", None))),
            ("계약 범위", "공간 이용 계약 / 참여 신청 계약 / 결제·예약 계약 / 조정 합의 계약"),
            ("당사자", f"{_user_name(payer)}, {_user_name(proposer)}, {_space_owner_label(space, owner)}"),
            ("이용일시", _event_window_label(event)),
            ("종료 기준 시점", _format_datetime(payment.updated_at)),
            ("종료 상태", "활동/계약 종료 확인" if getattr(event, "lifecycle_status", None) == "EVENT_COMPLETED" else _text(getattr(event, "lifecycle_status", None))),
            ("미결 항목", "없음"),
            ("정산 상태", "결제 완료 / 환불·반환 대상 없음" if payment.status == "COMPLETED" else _payment_status_label(payment)),
            ("검토 상태", "체크인·체크아웃, 조정 기록, 리뷰 작성 상태 확인 완료"),
            ("확인자", brand.system_actor_ko()),
            ("비고", "본 확인서는 해당 증명 패키지와 연결된 활동 및 계약 기록이 종료되었음을 확인합니다."),
        ]

    return list(common.items())


def _attendance_rows(receipt_type: str, context: dict[str, Any]) -> list[tuple[str, str]]:
    if receipt_type not in {"ATTENDANCE_COMPLETION_RECEIPT", "EVENT_REVIEW_RECEIPT"}:
        raise ValueError(f"Unsupported attendance receipt_type: {receipt_type}")
    attendance: EventAttendanceLog = context["attendance"]
    event: Event | None = context.get("event")
    space: Space | None = context.get("space")
    participant: User | None = context.get("participant")
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    if receipt_type == "EVENT_REVIEW_RECEIPT":
        review: EventReview | None = context.get("review")
        rating = getattr(review, "overall_experience_rating", None)
        content = _text(
            getattr(review, "final_open_comments", None)
            or getattr(review, "one_line_comment", None)
            or getattr(review, "additional_comments", None)
        )
        return [
            ("문서명", config.title),
            ("발급일시", _format_datetime(_now_kst())),
            ("이벤트명", _text(getattr(event, "title", None))),
            ("공간명", _text(getattr(space, "name", None))),
            ("작성자", _user_name(participant)),
            ("리뷰 대상", "이벤트/활동 경험"),
            ("작성일시", _format_datetime(getattr(review, "created_at", None))),
            ("작성 상태", "이벤트 리뷰 작성 완료" if review else "리뷰 미작성"),
            ("평점", f"{rating} / 5" if rating else "-"),
            ("내용", content),
        ]
    return [
        ("문서명", config.title),
        ("발급일시", _format_datetime(_now_kst())),
        ("이벤트명", _text(getattr(event, "title", None))),
        ("공간명", _text(getattr(space, "name", None))),
        ("참여자 또는 제안자", _user_name(participant)),
        ("체크인 시간", _format_datetime(attendance.checked_in_at)),
        ("체크아웃 시간", _format_datetime(attendance.checked_out_at)),
        ("이용 상태", "이용 완료" if attendance.checked_out_at else _text(attendance.status)),
        ("확인 방식", _text(attendance.source or "시스템 확인")),
        ("비고", "체크인과 체크아웃이 모두 완료된 이용 기록입니다."),
    ]


def _space_rows(space: Space, owner: User | None, receipt_type: str) -> list[tuple[str, str]]:
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    return [
        ("문서명", config.title),
        ("발급일시", _format_datetime(_now_kst())),
        ("공간명", _text(space.name)),
        ("공간 등록자", _space_owner_label(space, owner)),
        ("승인 상태", "승인 완료" if space.status == "completed" else _text(space.status)),
        ("승인일시", _format_datetime(space.updated_at)),
        ("승인자", "관리자 또는 시스템"),
        ("공간 유형", _text(space.space_type)),
        ("운영 가능 상태", "공개 가능 / 예약 가능" if space.status == "completed" else "운영 준비 중"),
        ("비고", "공간 등록 승인이 완료되어 플랫폼 내 공간 운영이 가능합니다."),
    ]


def _build_pdf(title: str, rows: list[tuple[str, str]], *, subject: str | None = None) -> bytes:
    _register_fonts()
    regular_font, bold_font = _active_font_names()
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
        author=brand.NAME,
        subject=subject or title,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "WesharingTitle",
        parent=styles["Title"],
        fontName=bold_font,
        fontSize=18,
        leading=24,
        textColor=colors.HexColor("#1F2937"),
        spaceAfter=8,
    )
    subtitle_style = ParagraphStyle(
        "WesharingSubtitle",
        parent=styles["Normal"],
        fontName=regular_font,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#6B7280"),
        spaceAfter=12,
    )
    cell_style = ParagraphStyle(
        "WesharingCell",
        parent=styles["Normal"],
        fontName=regular_font,
        fontSize=10,
        leading=15,
        textColor=colors.HexColor("#111827"),
    )
    label_style = ParagraphStyle(
        "WesharingLabel",
        parent=cell_style,
        fontName=bold_font,
        textColor=colors.HexColor("#374151"),
    )
    footer_style = ParagraphStyle(
        "WesharingFooter",
        parent=styles["Normal"],
        fontName=regular_font,
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#6B7280"),
    )
    table_data = [
        [Paragraph(escape(_text(label)), label_style), Paragraph(escape(_text(value)).replace("\n", "<br/>"), cell_style)]
        for label, value in rows
    ]
    table = Table(table_data, colWidths=[44 * mm, 118 * mm], hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#D1D5DB")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F3F4F6")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story = [
        Paragraph(escape(title), title_style),
        Paragraph(escape(f"{brand.NAME_KO} 증명 패키지 기록 문서"), subtitle_style),
        table,
        Spacer(1, 10 * mm),
        Paragraph(
            escape(f"본 문서는 {brand.NAME_KO} 서비스에 기록된 데이터를 기준으로 생성된 PDF 증명 문서입니다."),
            footer_style,
        ),
    ]
    doc.build(story)
    return buffer.getvalue()


async def generate_payment_receipt_pdf(
    db: AsyncSession,
    payment: EventPayment,
    receipt_type: str,
    *,
    locale: str | None = None,
) -> bytes:
    if receipt_type not in PROOF_PACKAGE_DOCUMENTS_BY_TYPE:
        raise ValueError(f"Unsupported receipt_type: {receipt_type}")
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    context = await load_payment_receipt_context(db, payment)
    rows = _payment_rows(receipt_type, context)
    return _build_pdf(config.localized_title(locale), rows, subject=_text(getattr(payment.event, "title", None)))


async def build_payment_receipt_preview_rows(
    db: AsyncSession,
    payment: EventPayment,
    receipt_type: str,
) -> list[tuple[str, str]]:
    if receipt_type not in PROOF_PACKAGE_DOCUMENTS_BY_TYPE:
        raise ValueError(f"Unsupported receipt_type: {receipt_type}")
    context = await load_payment_receipt_context(db, payment)
    return _payment_rows(receipt_type, context)


def generate_space_receipt_pdf(
    space: Space,
    owner: User | None,
    receipt_type: str,
    *,
    locale: str | None = None,
) -> bytes:
    if receipt_type not in PROOF_PACKAGE_DOCUMENTS_BY_TYPE:
        raise ValueError(f"Unsupported receipt_type: {receipt_type}")
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    rows = _space_rows(space, owner, receipt_type)
    return _build_pdf(config.localized_title(locale), rows, subject=_text(space.name))


def build_space_receipt_preview_rows(space: Space, owner: User | None, receipt_type: str) -> list[tuple[str, str]]:
    if receipt_type not in PROOF_PACKAGE_DOCUMENTS_BY_TYPE:
        raise ValueError(f"Unsupported receipt_type: {receipt_type}")
    return _space_rows(space, owner, receipt_type)


async def generate_attendance_receipt_pdf(
    db: AsyncSession,
    attendance: EventAttendanceLog,
    receipt_type: str,
    *,
    locale: str | None = None,
) -> bytes:
    if receipt_type not in {item.receipt_type for item in ATTENDANCE_PROOF_PACKAGE_DOCUMENTS}:
        raise ValueError(f"Unsupported attendance receipt_type: {receipt_type}")
    config = PROOF_PACKAGE_DOCUMENTS_BY_TYPE[receipt_type]
    context = await load_attendance_receipt_context(db, attendance)
    rows = _attendance_rows(receipt_type, context)
    return _build_pdf(config.localized_title(locale), rows, subject=_text(getattr(context.get("event"), "title", None)))


async def build_attendance_receipt_preview_rows(
    db: AsyncSession,
    attendance: EventAttendanceLog,
    receipt_type: str,
) -> list[tuple[str, str]]:
    if receipt_type not in {item.receipt_type for item in ATTENDANCE_PROOF_PACKAGE_DOCUMENTS}:
        raise ValueError(f"Unsupported attendance receipt_type: {receipt_type}")
    context = await load_attendance_receipt_context(db, attendance)
    return _attendance_rows(receipt_type, context)
