"""Provider-facing state and transaction-safe operations reused by admin.

Admin functions accept server-validated AdminContext, never an app request body.
"""

from __future__ import annotations
import re
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import select, func, text, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.dialects.postgresql import insert
from app.config.base_config import config
from app.models.provider_management import (
    ProviderCompliance,
    ProviderBusinessSubmission,
    ProviderAccountSubmission,
    ProviderPaymentSnapshot,
    ProviderRefundRecord,
    ProviderMonthlySettlement,
    ProviderPayoutRecord,
    ProviderAuditLog,
)
from app.models.users import User
from app.models.spaces import Space
from app.models.events import Event
from app.models.event_payments import EventPayment
from app.services.event_payment_service import _is_space_free_policy, _pricing_fields
from app.services.space_calendar_service import KOREAN_PUBLIC_HOLIDAYS
from app.services.settlement_evidence import reservation_evidence, review_item, month_reviews, displayed_lines, utc_time

KST = ZoneInfo("Asia/Seoul")
STATUS_LABELS = {"UNREGISTERED": "미등록", "PENDING": "확인 중", "VERIFIED": "확인 완료", "NEEDS_CHANGES": "보완 필요", "WITHDRAWN": "신청 종료"}


def fail(code, message, status=409):
    raise HTTPException(status_code=status, detail={"code": code, "content": message})


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def money(value):
    try:
        amount = Decimal(str(value or 0))
        if not amount.is_finite():
            raise ValueError("non-finite")
        return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except (ValueError, TypeError, ArithmeticError):
        fail("INVALID_AMOUNT", "유효한 원화 금액을 입력해 주세요.", 422)


def account_cipher():
    if not config.PROVIDER_ACCOUNT_ENCRYPTION_KEY:
        fail("ACCOUNT_ENCRYPTION_CONFIG_REQUIRED", "정산 계좌 암호화 설정이 필요합니다.", 503)
    try:
        return Fernet(config.PROVIDER_ACCOUNT_ENCRYPTION_KEY.encode())
    except (ValueError, TypeError):
        fail("ACCOUNT_ENCRYPTION_CONFIG_REQUIRED", "유효한 정산 계좌 암호화 설정이 필요합니다.", 503)


def request_uuid(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        fail("INVALID_REQUEST_ID", "요청 식별자는 UUID여야 합니다.", 422)


def split_fee(base):
    base = Decimal(str(base or 0))
    total, operating = money(base * Decimal(".14")), money(base * Decimal(".10"))
    return total, operating, total - operating


async def latest_submission(db, model, user_id):
    return (
        await db.execute(select(model).where(model.user_id == user_id, model.deleted_at.is_(None)).order_by(model.id.desc()).limit(1))
    ).scalar_one_or_none()


async def lock_provider(db, user_id):
    user = (await db.execute(select(User).where(User.id == user_id, User.deleted_at.is_(None)).with_for_update())).scalar_one_or_none()
    if user is None:
        fail("USER_NOT_FOUND", "사용자를 찾을 수 없습니다.", 404)
    return user


def document_prefix(user_id):
    return f"provider_documents/{int(user_id)}/"


def validate_document(user_id, key):
    if not key.startswith(document_prefix(user_id)) or ".." in key or "://" in key:
        fail("DOCUMENT_FORBIDDEN", "본인이 업로드한 사업자·계좌 서류만 사용할 수 있습니다.", 403)


def submission_view(row):
    if row is None:
        return {"submission_id": None, "status": "UNREGISTERED", "status_label": "미등록"}
    result = {
        "submission_id": row.id,
        "status": row.status,
        "status_label": STATUS_LABELS.get(row.status, row.status),
        "version": row.version,
        "public_reason": row.public_reason,
        "submitted_at": utc_iso(row.created_at),
        "reviewed_at": utc_iso(row.reviewed_at),
        "document_key": row.document_key,
    }
    if isinstance(row, ProviderBusinessSubmission):
        result.update(
            registration_number=row.registration_number,
            company_name=row.company_name,
            representative_name=row.representative_name,
            review_method="MANUAL",
        )
    else:
        result.update(bank_name=row.bank_name, account_number="****" + row.account_last4, account_holder=row.account_holder)
    return result


async def provider_status(db, user_id, now=None):
    now = now or now_utc()
    user = await db.get(User, user_id)
    business = await latest_submission(db, ProviderBusinessSubmission, user_id)
    account = await latest_submission(db, ProviderAccountSubmission, user_id)
    compliance = (await db.execute(select(ProviderCompliance).where(ProviderCompliance.user_id == user_id))).scalar_one_or_none()
    grace_end = compliance.grace_started_at + timedelta(days=30) if compliance and compliance.grace_started_at else None
    verified = business is not None and business.status == "VERIFIED"
    extended = bool(grace_end and business and business.status == "PENDING" and business.created_at <= grace_end)
    legacy = bool(compliance and compliance.legacy_paid_provider)
    grace_active = bool(legacy and grace_end and (now < grace_end or extended))
    needs_reminder = bool(legacy and (business is None or business.status == "NEEDS_CHANGES"))
    show_popup = needs_reminder and (not compliance.reminder_dismissed_at or now >= compliance.reminder_dismissed_at + timedelta(days=7))
    return {
        "member_type": getattr(user, "member_type", "GENERAL"),
        "business": submission_view(business),
        "account": submission_view(account),
        "legacy_paid_provider": legacy,
        "grace_started_at": utc_iso(compliance.grace_started_at if compliance else None),
        "grace_until": utc_iso(grace_end),
        "grace_extended_for_review": extended,
        "show_business_registration_popup": bool(show_popup),
        "business_registration_endpoint": "/api/providers/me/business",
        "paid_reservations_allowed": bool(account and account.status in ("PENDING", "VERIFIED")) if verified else grace_active,
        "can_register_new_paid_space": verified and bool(account and account.status in ("PENDING", "VERIFIED")),
        "payout_account_verified": bool(account and account.status == "VERIFIED"),
    }


async def dismiss_reminder(db, user_id):
    await lock_provider(db, user_id)
    row = (await db.execute(select(ProviderCompliance).where(ProviderCompliance.user_id == user_id))).scalar_one_or_none()
    if row is None:
        row = ProviderCompliance(user_id=user_id)
        db.add(row)
    row.reminder_dismissed_at = now_utc()
    await db.flush()
    return {"success": True, "next_reminder_at": utc_iso(row.reminder_dismissed_at + timedelta(days=7))}


async def submit_business(db, user_id, payload):
    user = await lock_provider(db, user_id)
    req = request_uuid(payload.request_id)
    existing = (await db.execute(select(ProviderBusinessSubmission).where(ProviderBusinessSubmission.request_id == req))).scalar_one_or_none()
    if existing:
        if existing.user_id != user_id:
            fail("REQUEST_ID_CONFLICT", "이미 사용된 요청 식별자입니다.")
        if any(getattr(existing, k) != getattr(payload, k) for k in ("registration_number", "company_name", "representative_name", "document_key")):
            fail("REQUEST_ID_CONFLICT", "같은 요청 식별자로 다른 내용을 제출할 수 없습니다.")
        return submission_view(existing)
    current = await latest_submission(db, ProviderBusinessSubmission, user_id)
    if (current.id if current else None) != payload.expected_submission_id:
        fail("SUBMISSION_CHANGED", "최신 제출 정보를 다시 조회해 주세요.")
    if current and current.status == "VERIFIED":
        fail("BUSINESS_CHANGE_INQUIRY_REQUIRED", "확인된 사업자 변경은 문의 후 재확인 절차를 이용해 주세요.")
    validate_document(user_id, payload.document_key)
    row = ProviderBusinessSubmission(
        user_id=user_id,
        request_id=req,
        registration_number=payload.registration_number,
        company_name=payload.company_name,
        representative_name=payload.representative_name,
        document_key=payload.document_key,
    )
    db.add(row)
    user.member_type = "BUSINESS"
    await db.flush()
    return submission_view(row)


async def submit_account(db, user_id, payload):
    await lock_provider(db, user_id)
    business = await latest_submission(db, ProviderBusinessSubmission, user_id)
    if business is None or business.status != "VERIFIED":
        fail("BUSINESS_VERIFICATION_REQUIRED", "사업자 확인 완료 후 계좌를 등록해 주세요.")
    req = request_uuid(payload.request_id)
    existing = (await db.execute(select(ProviderAccountSubmission).where(ProviderAccountSubmission.request_id == req))).scalar_one_or_none()
    if existing:
        same = (
            existing.user_id == user_id
            and existing.bank_name == payload.bank_name
            and existing.account_holder == payload.account_holder
            and existing.document_key == payload.document_key
        )
        if not same or account_cipher().decrypt(existing.account_ciphertext.encode()).decode() != payload.account_number:
            fail("REQUEST_ID_CONFLICT", "같은 요청 식별자로 다른 계좌를 제출할 수 없습니다.")
        return submission_view(existing)
    current = await latest_submission(db, ProviderAccountSubmission, user_id)
    if (current.id if current else None) != payload.expected_submission_id:
        fail("SUBMISSION_CHANGED", "최신 계좌 제출 정보를 다시 조회해 주세요.")
    validate_document(user_id, payload.document_key)
    row = ProviderAccountSubmission(
        user_id=user_id,
        request_id=req,
        bank_name=payload.bank_name,
        account_ciphertext=account_cipher().encrypt(payload.account_number.encode()).decode(),
        account_last4=payload.account_number[-4:],
        account_holder=payload.account_holder,
        document_key=payload.document_key,
    )
    db.add(row)
    await db.flush()
    # Account approval does not release these holds; an administrator must do so.
    settlements = (
        (
            await db.execute(
                select(ProviderMonthlySettlement)
                .where(ProviderMonthlySettlement.provider_user_id == user_id, ProviderMonthlySettlement.status.in_(["SCHEDULED", "HELD"]))
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for settlement in settlements:
        if settlement.calculation:
            remaining = money(settlement.calculation.get("provider_amount")) - await paid_amount(db, settlement.id)
            if remaining > 0:
                settlement.hold_amount = max(settlement.hold_amount, remaining)
                account_reason = "정산 계좌 변경에 따른 재확인이 필요합니다."
                if account_reason not in (settlement.hold_reason or ""):
                    settlement.hold_reason = "; ".join(filter(None, [settlement.hold_reason, account_reason]))
                settlement.status = "HELD"
                settlement.version += 1
    return submission_view(row)


def pricing_snapshot(space):
    raw = str(space.owner_id or "")
    uid = int(raw[2:]) if raw.startswith("u_") and raw[2:].isdigit() else None
    return {
        "provider_user_id": uid,
        "pricing_policy_version": "PROVIDER_V1",
        "space_name": space.name,
        "currency": space.fee_amount_unit or "KRW",
        "is_free": _is_space_free_policy(space),
        "pricing": json.loads(json.dumps(_pricing_fields(space), default=str)),
    }


async def assert_paid_reservation_allowed(db, event, space):
    from app.services.space_provider_availability_service import assert_new_reservation_allowed
    await assert_new_reservation_allowed(db, space.id)
    if not config.PROVIDER_MANAGEMENT_ENABLED:
        return
    snapshot = getattr(event, "reservation_pricing_snapshot", None)
    if (isinstance(snapshot, dict) and snapshot.get("is_free")) or (not snapshot and _is_space_free_policy(space)):
        return
    uid = (snapshot or {}).get("provider_user_id")
    if uid is None:
        raw = str(space.owner_id or "")
        uid = int(raw[2:]) if raw.startswith("u_") and raw[2:].isdigit() else None
    if ((snapshot or {}).get("currency") or space.fee_amount_unit or "KRW") != "KRW":
        fail("PROVIDER_CURRENCY_UNSUPPORTED", "제공자 월정산은 원화 예약만 지원합니다.", 422)
    if uid is None:
        fail("PROVIDER_NOT_FOUND", "공간 제공자 정보를 확인할 수 없습니다.")
    state = await provider_status(db, uid)
    if not state["paid_reservations_allowed"]:
        if state["business"]["status"] == "VERIFIED":
            fail("PROVIDER_ACCOUNT_SUBMISSION_REQUIRED", "정산 계좌와 통장 사본 제출이 필요합니다.")
        fail("PROVIDER_BUSINESS_REQUIRED", "공간 제공자의 사업자 확인이 필요해 신규 유료 예약을 접수할 수 없습니다.")
    # Existing providers retain service during their migration grace period.
    if state["legacy_paid_provider"] and not (state["business"]["status"] == "VERIFIED"):
        return
    if not state["can_register_new_paid_space"]:
        fail("PROVIDER_ACCOUNT_SUBMISSION_REQUIRED", "정산 계좌와 통장 사본 제출이 필요합니다.")
    if getattr(space, "verification_status", None) not in ("VERIFIED", "APPROVED"):
        fail("SPACE_VERIFICATION_REQUIRED", "유료 운영 전 공간 검증을 완료해 주세요.")


async def assert_paid_space_setup(db, user_id, space, *, require_space_verification=False):
    if not config.PROVIDER_MANAGEMENT_ENABLED or _is_space_free_policy(space):
        return
    state = await provider_status(db, user_id)
    if not state["can_register_new_paid_space"]:
        fail("PROVIDER_PAID_SETUP_REQUIRED", "사업자 확인 완료와 정산 계좌·통장 사본 제출이 필요합니다.")
    if require_space_verification and getattr(space, "verification_status", None) not in ("VERIFIED", "APPROVED"):
        fail("SPACE_VERIFICATION_REQUIRED", "무료 공간의 유료 전환 전 공간 검증을 완료해 주세요.")


async def assert_paid_rule_setup(db, user_id, space, rule_set, *, was_free, was_completed):
    if not config.PROVIDER_MANAGEMENT_ENABLED or (was_completed and not was_free):
        return
    from types import SimpleNamespace

    proposed = SimpleNamespace(
        space_rule_sets=[rule_set],
        fee_policy=space.fee_policy,
        fee_amount=space.fee_amount,
        fee_duration=space.fee_duration,
        fee_time_unit=space.fee_time_unit,
        verification_status=space.verification_status,
    )
    await assert_paid_space_setup(db, user_id, proposed, require_space_verification=was_completed and was_free)


async def record_capture(db, payment, event, space, *, historical=False, time_evidence=None):
    if not config.PROVIDER_MANAGEMENT_ENABLED:
        return None
    payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
    # A demo bypass is not a captured payment, regardless of its COMPLETED label.
    if payload.get("web_payment_bypass") or payload.get("provider") == "web_demo_bypass":
        return None
    confirmed = payload.get("external_payment_confirm") or {}
    confirmed_body = confirmed.get("response_body") or {}
    if payment.status != "COMPLETED" and not (
        200 <= (confirmed.get("response_status") or 0) < 300 and confirmed_body.get("status") in ("DONE", "CONFIRMED", "COMPLETED")
    ):
        return None
    if payment.currency != "KRW":
        fail("PROVIDER_CURRENCY_UNSUPPORTED", "원화 외 거래는 별도 정산 검토가 필요합니다.", 422)
    existing = (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == payment.id))).scalar_one_or_none()
    if existing:
        return existing
    basis = getattr(event, "reservation_pricing_snapshot", None) or pricing_snapshot(space)
    if historical:
        basis = {**basis, "is_free": money(payment.base_amount) == 0}
        if basis["is_free"]:
            return None
    uid = basis.get("provider_user_id")
    if uid is None:
        fail("PROVIDER_NOT_FOUND", "제공자 정산 기준을 저장할 수 없습니다.")
    await lock_provider(db, uid)
    evidence = time_evidence or reservation_evidence({key: getattr(event, key, None) for key in (
        "activity_date", "activity_end_date", "start_time", "end_time", "activity_start_at", "activity_end_at", "approved_operation_conditions"
    )})
    if not evidence:
        fail("RESERVATION_TIME_REQUIRED", "확정 이용 종료 시각을 확인할 수 없습니다.")
    basis = {**basis, "reservation_evidence": evidence}
    usage = money(payment.base_amount) - money(payment.level_discount_amount)
    fee = money(payment.community_operation_fee_amount)
    operating = money(Decimal(str(payment.base_amount or 0)) * Decimal(".10"))
    if operating > fee:
        operating = fee
    risk = max(money(payment.risk_surcharge_amount) - money(payment.expected_credit_amount), Decimal(0))
    recipient = config.PROVIDER_RISK_SURCHARGE_RECIPIENT
    if recipient not in ("PLATFORM", "PROVIDER", "UNASSIGNED"):
        fail("RISK_ALLOCATION_CONFIG_REQUIRED", "리스크 추가요금 귀속 설정을 확인해 주세요.", 503)
    values = dict(
        payment_id=payment.id,
        event_id=event.id,
        space_id=space.id,
        provider_user_id=uid,
        space_name=basis.get("space_name") or space.name,
        currency=payment.currency,
        is_free=bool(basis.get("is_free")),
        usage_end_at=utc_time(evidence["end_at"]),
        captured_at=now_utc(),
        captured_amount=money(payment.final_amount),
        usage_amount=usage,
        fee_amount=fee,
        platform_fee_amount=operating,
        community_amount=fee - operating,
        risk_amount=risk,
        risk_recipient=recipient,
        historical_basis_unverified=historical,
        pricing_basis=basis,
    )
    if usage < 0:
        fail("SETTLEMENT_BASIS_INVALID", "확정 이용료를 확인해 주세요.")
    await db.execute(insert(ProviderPaymentSnapshot).values(**values).on_conflict_do_nothing(index_elements=["payment_id"]))
    await db.flush()
    return (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == payment.id))).scalar_one()


async def record_refund(db, payment, amount, reference, evidence):
    if not config.PROVIDER_MANAGEMENT_ENABLED:
        return
    snap = (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == payment.id))).scalar_one_or_none()
    if snap is not None:
        await lock_provider(db, snap.provider_user_id)
        snap = (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.id == snap.id).with_for_update())).scalar_one()
    if snap is None:
        fail("CAPTURE_EVIDENCE_REQUIRED", "환불 정산에 필요한 결제 성공 근거가 없습니다.")
    amount = money(amount)
    existing = (
        await db.execute(
            select(ProviderRefundRecord).where(ProviderRefundRecord.payment_id == payment.id, ProviderRefundRecord.external_reference == reference)
        )
    ).scalar_one_or_none()
    if existing:
        if existing.amount != amount:
            fail("REFUND_REFERENCE_CONFLICT", "같은 환불 식별자의 금액이 다릅니다.")
        return
    refunded = money(
        (
            await db.execute(select(func.coalesce(func.sum(ProviderRefundRecord.amount), 0)).where(ProviderRefundRecord.payment_id == payment.id))
        ).scalar_one()
    )
    if amount < 0 or refunded + amount > snap.captured_amount:
        fail("REFUND_AMOUNT_INVALID", "누적 환불액이 결제 금액을 초과합니다.")
    usage_refund = risk_refund = None
    if amount == 0:
        usage_refund = risk_refund = Decimal(0)
    elif refunded == 0 and amount == snap.captured_amount:
        usage_refund, risk_refund = snap.usage_amount, snap.risk_amount
    db.add(
        ProviderRefundRecord(
            payment_id=payment.id,
            external_reference=reference,
            amount=amount,
            usage_refund_amount=usage_refund,
            risk_refund_amount=risk_refund,
            occurred_at=now_utc(),
            evidence=evidence,
        )
    )
    await db.flush()
    month = snap.usage_end_at.replace(tzinfo=timezone.utc).astimezone(KST).strftime("%Y-%m")
    row = (
        await db.execute(
            select(ProviderMonthlySettlement)
            .where(ProviderMonthlySettlement.provider_user_id == snap.provider_user_id, ProviderMonthlySettlement.target_month == month)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row:
        row.confirmed_fingerprint = None
        row.zero_completed_at = None
        row.zero_reason = None
        row.version += 1
        if row.status in ("PAID", "ZERO_COMPLETED"):
            row.status = "HELD"
            row.hold_reason = "지급 이후 환불 내역을 확인해야 합니다."


async def paid_amount(db, settlement_id):
    return money(
        (
            await db.execute(
                select(func.coalesce(func.sum(ProviderPayoutRecord.amount), 0)).where(ProviderPayoutRecord.settlement_id == settlement_id)
            )
        ).scalar_one()
    )


def month_window(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}", value):
        fail("INVALID_MONTH", "정산 월은 YYYY-MM 형식이어야 합니다.", 422)
    try:
        year, month = map(int, value.split("-"))
        start = datetime(year, month, 1, tzinfo=KST)
        end = datetime(year + 1, 1, 1, tzinfo=KST) if month == 12 else datetime(year, month + 1, 1, tzinfo=KST)
    except (ValueError, TypeError):
        fail("INVALID_MONTH", "정산 월은 YYYY-MM 형식이어야 합니다.", 422)
    if start > datetime.now(KST):
        fail("FUTURE_MONTH_NOT_ALLOWED", "미래 월은 조회할 수 없습니다.", 422)
    return start.astimezone(timezone.utc).replace(tzinfo=None), end.astimezone(timezone.utc).replace(tzinfo=None)


def payout_due(value):
    _, end = month_window(value)
    first = end.replace(tzinfo=timezone.utc).astimezone(KST).date()
    days = [first + timedelta(days=i) for i in range(7)]
    work = [d for d in days if d.weekday() < 5 and d not in KOREAN_PUBLIC_HOLIDAYS]
    if work:
        due = work[-1]
    else:
        due = first + timedelta(days=7)
        while due.weekday() >= 5 or due in KOREAN_PUBLIC_HOLIDAYS:
            due += timedelta(days=1)
    return datetime.combine(due, datetime.max.time(), tzinfo=KST).astimezone(timezone.utc).replace(tzinfo=None)


async def import_legacy_payment_evidence(db, user_id):
    # Legacy records do not prove the original provider. They are displayed for
    # manual review, never silently made payable under the current space owner.
    rows = (
        await db.execute(
            select(EventPayment, Event, Space)
            .join(Event, Event.id == EventPayment.event_id)
            .join(Space, Space.id == Event.space_id)
            .where(or_(Space.owner_id == f"u_{user_id}", Event.reservation_pricing_snapshot["provider_user_id"].astext == str(user_id),
                       EventPayment.id.in_(select(ProviderPaymentSnapshot.payment_id).where(ProviderPaymentSnapshot.provider_user_id == user_id))),
                   EventPayment.deleted_at.is_(None))
            .options(selectinload(Space.space_rule_sets))
        )
    ).all()
    corrections = (await db.execute(select(ProviderAuditLog).where(
        ProviderAuditLog.provider_user_id == user_id,
        ProviderAuditLog.action == "CONFIRM_RESERVATION_TIME",
        ProviderAuditLog.record_type == "event_payments",
    ).order_by(ProviderAuditLog.id))).scalars().all()
    corrections = {entry.record_id: entry.details for entry in corrections}
    reviews = []
    for payment, event, space in rows:
        payload = payment.external_payment_payload if isinstance(payment.external_payment_payload, dict) else {}
        confirmed = payload.get("external_payment_confirm") or {}
        body = confirmed.get("response_body") or {}
        if payload.get("web_payment_bypass") or payload.get("provider") == "web_demo_bypass":
            continue
        captured = payment.status == "COMPLETED" or (
            200 <= (confirmed.get("response_status") or 0) < 300 and body.get("status") in ("DONE", "CONFIRMED", "COMPLETED")
        )
        if not captured:
            continue
        if money(payment.base_amount) == 0:
            continue
        existing = (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == payment.id))).scalar_one_or_none()
        if existing and existing.provider_user_id != user_id:
            continue
        basis = event.reservation_pricing_snapshot or {}
        if not existing and basis.get("provider_user_id") is not None and str(basis["provider_user_id"]) != str(user_id):
            continue
        values = {key: getattr(event, key, None) for key in (
            "title", "activity_date", "activity_end_date", "start_time", "end_time", "activity_start_at", "activity_end_at", "approved_operation_conditions"
        )}
        evidence = reservation_evidence(values, corrections.get(payment.id))
        if not existing and (not evidence or payment.currency != "KRW"):
            reviews.append(review_item({"id": payment.id, "event_id": event.id}, values,
                                       {"id": space.id, "name": space.name},
                                       "RESERVATION_TIME_REQUIRED" if not evidence else "PROVIDER_CURRENCY_UNSUPPORTED"))
            continue
        snap = existing or await record_capture(db, payment, event, space, historical=True, time_evidence=evidence)
        if snap is None:
            continue
        cancelled = payload.get("external_payment_cancel") or payload.get("automatic_space_conflict_refund") or {}
        if snap.historical_basis_unverified and 200 <= (cancelled.get("response_status") or 0) < 300:
            refund_body = cancelled.get("response_body") or {}
            policy = cancelled.get("policy") or {}
            amount = refund_body.get("cancelAmount", policy.get("refund_amount"))
            if amount is None and payload.get("automatic_space_conflict_refund"):
                amount = payment.final_amount
            if amount is not None:
                reference = cancelled.get("refund_reference") or "legacy-cancel:" + str(payment.id)
                await record_refund(db, payment, amount, reference, {"source": "legacy_cancel_response", "policy": policy})
    return reviews


async def sync_month(db, user_id, month):
    if not config.PROVIDER_MANAGEMENT_ENABLED:
        fail("PROVIDER_MANAGEMENT_DISABLED", "제공자 관리 기능이 아직 활성화되지 않았습니다.", 503)
    start, end = month_window(month)
    await lock_provider(db, user_id)
    reviews = month_reviews(await import_legacy_payment_evidence(db, user_id), month)
    row = (
        await db.execute(
            select(ProviderMonthlySettlement)
            .where(ProviderMonthlySettlement.provider_user_id == user_id, ProviderMonthlySettlement.target_month == month)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        row = ProviderMonthlySettlement(provider_user_id=user_id, target_month=month, due_at=payout_due(month), calculation={})
        db.add(row)
        await db.flush()
    snapshots = (
        (
            await db.execute(
                select(ProviderPaymentSnapshot)
                .where(
                    ProviderPaymentSnapshot.provider_user_id == user_id,
                    ProviderPaymentSnapshot.usage_end_at >= start,
                    ProviderPaymentSnapshot.usage_end_at < end,
                    ProviderPaymentSnapshot.is_free.is_(False),
                )
                .order_by(ProviderPaymentSnapshot.usage_end_at, ProviderPaymentSnapshot.id)
            )
        )
        .scalars()
        .all()
    )
    lines = []
    reasons = [{"payment_id": item["payment_id"], "code": item["code"]} for item in reviews]
    for snap in snapshots:
        refunds = (
            (
                await db.execute(
                    select(ProviderRefundRecord).where(ProviderRefundRecord.payment_id == snap.payment_id).order_by(ProviderRefundRecord.id)
                )
            )
            .scalars()
            .all()
        )
        refund_total = sum((r.amount for r in refunds), Decimal(0))
        usage_refund = sum((r.usage_refund_amount or Decimal(0) for r in refunds), Decimal(0))
        risk_refund = sum((r.risk_refund_amount or Decimal(0) for r in refunds), Decimal(0))
        missing = any(r.usage_refund_amount is None or r.risk_refund_amount is None for r in refunds)
        if missing:
            reasons.append({"payment_id": snap.payment_id, "code": "REFUND_ALLOCATION_REQUIRED"})
        if usage_refund > snap.usage_amount or risk_refund > snap.risk_amount:
            reasons.append({"payment_id": snap.payment_id, "code": "REFUND_ALLOCATION_INVALID"})
        retained_risk = max(snap.risk_amount - risk_refund, Decimal(0))
        payment = await db.get(EventPayment, snap.payment_id)
        if payment and payment.status not in ("COMPLETED", "CANCELLED") and refund_total < snap.captured_amount:
            reasons.append({"payment_id": snap.payment_id, "code": "CAPTURED_PAYMENT_FAILURE_REVIEW_REQUIRED"})
        if snap.captured_amount != snap.usage_amount + snap.fee_amount + snap.risk_amount:
            reasons.append({"payment_id": snap.payment_id, "code": "CAPTURE_COMPONENT_RECONCILIATION_REQUIRED"})
        if retained_risk and snap.risk_recipient == "UNASSIGNED":
            reasons.append({"payment_id": snap.payment_id, "code": "RISK_RECIPIENT_UNASSIGNED"})
        provider_amount = snap.usage_amount - usage_refund + (retained_risk if snap.risk_recipient == "PROVIDER" else Decimal(0))
        if snap.historical_basis_unverified and provider_amount > 0:
            reasons.append({"payment_id": snap.payment_id, "code": "LEGACY_PROVIDER_REVIEW_REQUIRED"})
        lines.append(
            {
                "snapshot_id": snap.id,
                "payment_id": snap.payment_id,
                "event_id": snap.event_id,
                "space_id": snap.space_id,
                "space_name": snap.space_name,
                "usage_end_at": utc_iso(snap.usage_end_at),
                "captured_amount": int(snap.captured_amount),
                "usage_amount": int(snap.usage_amount),
                "refund_total": int(refund_total),
                "service_fee_refund_amount": int(refund_total - usage_refund - risk_refund) if not missing else None,
                "usage_refund_amount": int(usage_refund),
                "service_fee_amount": int(snap.fee_amount),
                "platform_fee_amount": int(snap.platform_fee_amount),
                "community_amount": int(snap.community_amount),
                "risk_amount": int(snap.risk_amount),
                "risk_refund_amount": int(risk_refund),
                "risk_recipient": snap.risk_recipient,
                "provider_amount": int(provider_amount),
                "refund_record_ids": [r.id for r in refunds],
            }
        )
    amount = sum(line["provider_amount"] for line in lines) + int(row.adjustment_amount or 0)
    if amount < 0:
        reasons.append({"code": "NEGATIVE_SETTLEMENT_REQUIRES_REVIEW"})
    calculation = {
        "rows": lines,
        "usage_amount": sum(line["usage_amount"] for line in lines),
        "usage_refund_amount": sum(line["usage_refund_amount"] for line in lines),
        "provider_amount": amount,
        "service_fee_amount": sum(line["service_fee_amount"] for line in lines),
        "platform_fee_amount": sum(line["platform_fee_amount"] for line in lines),
        "community_amount": sum(line["community_amount"] for line in lines),
        "service_fee_refund_amount": sum(line["service_fee_refund_amount"] or 0 for line in lines),
        "provider_deduction_amount": 0,
        "adjustment_amount": int(row.adjustment_amount or 0),
        "adjustment_reason": row.adjustment_reason,
        "adjustment_event_id": row.adjustment_event_id,
        "adjustment_inquiry_id": row.adjustment_inquiry_id,
        "calculation_complete": not reasons,
        "block_reasons": sorted(reasons, key=lambda reason: (reason.get("payment_id", 0), reason["code"])),
        "review_required_reservations": reviews,
    }
    fingerprint = hashlib.sha256(json.dumps(calculation, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if row.calculation_fingerprint != fingerprint:
        row.calculation = calculation
        row.calculation_fingerprint = fingerprint
        row.confirmed_fingerprint = None
        row.version += 1
        row.zero_completed_at = None
        row.zero_reason = None
        if row.status in ("PAID", "ZERO_COMPLETED"):
            row.status = "HELD"
            row.hold_reason = "지급 또는 완료 이후 계산 근거가 변경되어 재검토가 필요합니다."
    paid = await paid_amount(db, row.id)
    if calculation["calculation_complete"] and paid > amount:
        row.status = "HELD"
        row.hold_reason = "기지급금이 현재 정산 대상액을 초과하여 문의·조정 확인이 필요합니다."
    await db.flush()
    return row


async def settlement_view(db, row, space_id=None):
    calc = row.calculation or {}
    lines = displayed_lines(calc)
    selected = [line for line in lines if space_id is None or line["space_id"] == space_id]
    calculation_complete = bool(calc.get("calculation_complete"))
    reviews = [item for item in calc.get("review_required_reservations", []) if space_id is None or item["space_id"] == space_id]
    payouts = (
        (await db.execute(select(ProviderPayoutRecord).where(ProviderPayoutRecord.settlement_id == row.id).order_by(ProviderPayoutRecord.paid_at)))
        .scalars()
        .all()
    )
    paid = sum((p.amount for p in payouts), Decimal(0))
    amount = money(calc.get("provider_amount"))
    current = row.target_month == datetime.now(KST).strftime("%Y-%m")
    status = row.status
    if not current and row.confirmed_fingerprint == row.calculation_fingerprint and amount > 0 and paid == amount and not row.hold_amount:
        status = "PAID"
    remaining = max(amount - paid, Decimal(0))
    return {
        "empty_message": "정산 대상 유료 예약이 없습니다." if not selected and not reviews else None,
        "review_required_reservations": reviews,
        "review_required_count": len(reviews),
        "review_message": "정산 근거 확인 필요: 운영자 확인 전까지 월정산 확정·지급이 보류됩니다." if reviews else None,
        "settlement_id": row.id,
        "target_month": row.target_month,
        "version": row.version,
        "aggregation_in_progress": current,
        "amount_confirmed": bool(row.confirmed_fingerprint and row.confirmed_fingerprint == row.calculation_fingerprint),
        "calculation_complete": calc.get("calculation_complete", False),
        "block_reasons": calc.get("block_reasons", []),
        "selected_space": {
            "space_id": space_id,
            "reservation_count": len(selected),
            "usage_amount": sum(line["usage_amount"] for line in selected),
            "usage_refund_amount": sum(line["usage_refund_amount"] for line in selected),
            "provider_deduction_amount": 0,
            "provider_amount": sum(line["provider_amount"] for line in selected) if calculation_complete else None,
            "rows": selected,
        },
        "provider_monthly": {
            "scope": "PROVIDER_ALL_SPACES",
            "provider_amount": int(amount) if calculation_complete else None,
            "adjustment_amount": int(row.adjustment_amount or 0),
            "adjustment_reason": row.adjustment_reason,
            "adjustment_event_id": row.adjustment_event_id,
            "adjustment_inquiry_id": row.adjustment_inquiry_id,
            "status": status,
            "paid_amount": int(paid),
            "remaining_amount": int(remaining) if calculation_complete else None,
            "overpaid_amount": int(max(paid - amount, Decimal(0))) if calculation_complete else None,
            "hold_amount": int(row.hold_amount),
            "hold_reason": row.hold_reason,
            "due_at": utc_iso(row.due_at),
            "scheduled_at": utc_iso(row.scheduled_at),
            "zero_completed_at": utc_iso(row.zero_completed_at),
            "zero_reason": row.zero_reason,
            "payouts": [
                {
                    "id": p.id,
                    "amount": int(p.amount),
                    "paid_at": utc_iso(p.paid_at),
                    "account_number": p.account_snapshot.get("masked_number"),
                    "bank_name": p.account_snapshot.get("bank_name"),
                }
                for p in payouts
            ],
        },
        "account": submission_view(await latest_submission(db, ProviderAccountSubmission, row.provider_user_id)),
    }


@dataclass(frozen=True)
class AdminContext:
    admin_id: int
    is_superadmin: bool = False
    region_ids: frozenset[str] = frozenset()
    # (region_id, organization space_owner_id), copied from validated grants.
    owner_scopes: frozenset[tuple[str, str]] = frozenset()


async def assert_admin_scope(db, actor, user_id):
    if not isinstance(actor, AdminContext) or actor.admin_id <= 0:
        fail("ADMIN_REQUIRED", "관리자 인증이 필요합니다.", 403)
    if actor.is_superadmin:
        return
    scopes = (
        await db.execute(
            text("""SELECT DISTINCT
        coalesce(nullif(to_jsonb(s)->>'region_id',''),'UNASSIGNED') AS region,
        coalesce(nullif(to_jsonb(s)->>'space_owner_id',''),s.owner_id) AS organization_owner
        FROM spaces s WHERE s.owner_id=:owner OR s.id IN
        (SELECT space_id FROM provider_payment_snapshots WHERE provider_user_id=:uid)"""),
            {"owner": f"u_{user_id}", "uid": user_id},
        )
    ).all()
    if not scopes or any(
        region == "UNASSIGNED" or not (region in actor.region_ids or (region, owner) in actor.owner_scopes) for region, owner in scopes
    ):
        fail("ADMIN_SCOPE_FORBIDDEN", "제공자 전체에 대한 관리 권한이 필요합니다.", 403)


async def audit(db, actor, user_id, action, row, details=None):
    db.add(
        ProviderAuditLog(
            provider_user_id=user_id,
            actor_admin_id=actor.admin_id,
            action=action,
            record_type=row.__tablename__,
            record_id=row.id,
            details=details or {},
        )
    )


async def review_submission(db, actor, model, submission_id, version, status, reason=None):
    if model not in (ProviderBusinessSubmission, ProviderAccountSubmission):
        fail("INVALID_SUBMISSION_TYPE", "검토 유형을 확인해 주세요.", 422)
    row = await db.get(model, submission_id)
    if row is None:
        fail("SUBMISSION_NOT_FOUND", "제출본을 찾을 수 없습니다.", 404)
    await assert_admin_scope(db, actor, row.user_id)
    await lock_provider(db, row.user_id)
    latest = await latest_submission(db, model, row.user_id)
    if latest.id != row.id or row.version != version:
        fail("SUBMISSION_CHANGED", "최신 제출본을 다시 검토해 주세요.")
    if row.status != "PENDING":
        fail("SUBMISSION_ALREADY_REVIEWED", "이미 검토한 제출본입니다.")
    if status not in ("VERIFIED", "NEEDS_CHANGES") or (status == "NEEDS_CHANGES" and not (reason or "").strip()):
        fail("REVIEW_REASON_REQUIRED", "검토 결과와 공개 보완 사유를 확인해 주세요.", 422)
    row.status = status
    row.public_reason = reason
    row.reviewed_at = now_utc()
    row.reviewed_by_admin_id = actor.admin_id
    row.version += 1
    await audit(db, actor, row.user_id, "REVIEW_SUBMISSION", row, {"status": status, "public_reason": reason})
    await db.flush()
    return submission_view(row)


async def resolve_payment_basis(db, actor, snapshot_id, expected_provider_user_id):
    row = await db.get(ProviderPaymentSnapshot, snapshot_id)
    if row is None:
        fail("SNAPSHOT_NOT_FOUND", "정산 근거를 찾을 수 없습니다.", 404)
    await assert_admin_scope(db, actor, row.provider_user_id)
    await lock_provider(db, row.provider_user_id)
    if row.provider_user_id != expected_provider_user_id:
        fail("PROVIDER_CHANGED", "지급 주체를 다시 확인해 주세요.")
    row.historical_basis_unverified = False
    await audit(db, actor, row.provider_user_id, "CONFIRM_LEGACY_PROVIDER", row)


async def resolve_risk_recipient(db, actor, snapshot_id, recipient, reason):
    row = await db.get(ProviderPaymentSnapshot, snapshot_id)
    if row is None:
        fail("SNAPSHOT_NOT_FOUND", "정산 근거를 찾을 수 없습니다.", 404)
    await assert_admin_scope(db, actor, row.provider_user_id)
    await lock_provider(db, row.provider_user_id)
    await db.refresh(row)
    if row.risk_recipient != "UNASSIGNED":
        fail("RISK_RECIPIENT_ALREADY_ASSIGNED", "확정된 추가요금 귀속은 변경할 수 없습니다.")
    if recipient not in ("PLATFORM", "PROVIDER") or not (reason or "").strip():
        fail("RISK_RECIPIENT_REQUIRED", "확정 정책에 따른 귀속처와 사유가 필요합니다.", 422)
    row.risk_recipient = recipient
    await audit(db, actor, row.provider_user_id, "ASSIGN_RISK_RECIPIENT", row, {"recipient": recipient, "reason": reason})
    await db.flush()


async def allocate_refund(db, actor, refund_id, usage_amount, risk_amount, *, version):
    row = await db.get(ProviderRefundRecord, refund_id)
    if row is None:
        fail("REFUND_NOT_FOUND", "환불 근거를 찾을 수 없습니다.", 404)
    snap = (await db.execute(select(ProviderPaymentSnapshot).where(ProviderPaymentSnapshot.payment_id == row.payment_id))).scalar_one()
    await assert_admin_scope(db, actor, snap.provider_user_id)
    await lock_provider(db, snap.provider_user_id)
    await db.refresh(row)
    if row.version != version:
        fail("REFUND_CHANGED", "최신 환불 배분 정보를 조회해 주세요.")
    usage, risk = money(usage_amount), money(risk_amount)
    if usage < 0 or risk < 0 or usage + risk > row.amount:
        fail("REFUND_ALLOCATION_INVALID", "환불 배분 금액을 확인해 주세요.", 422)
    others = (
        (await db.execute(select(ProviderRefundRecord).where(ProviderRefundRecord.payment_id == row.payment_id, ProviderRefundRecord.id != row.id)))
        .scalars()
        .all()
    )
    if (
        usage + sum((r.usage_refund_amount or Decimal(0) for r in others), Decimal(0)) > snap.usage_amount
        or risk + sum((r.risk_refund_amount or Decimal(0) for r in others), Decimal(0)) > snap.risk_amount
    ):
        fail("REFUND_ALLOCATION_INVALID", "누적 환불 배분이 확정 이용료·리스크 추가요금을 초과합니다.", 422)
    row.usage_refund_amount = usage
    row.risk_refund_amount = risk
    row.allocated_by_admin_id = actor.admin_id
    row.version += 1
    await audit(db, actor, snap.provider_user_id, "ALLOCATE_REFUND", row, {"usage_amount": int(usage), "risk_amount": int(risk)})


async def change_settlement(
    db, actor, user_id, month, version, action, *, amount=None, reason=None, scheduled_at=None, event_id=None, inquiry_id=None
):
    await assert_admin_scope(db, actor, user_id)
    row = await sync_month(db, user_id, month)
    if row.version != version:
        fail("SETTLEMENT_CHANGED", "최신 정산 근거와 버전을 다시 조회해 주세요.")
    if month == datetime.now(KST).strftime("%Y-%m") and action in ("CONFIRM", "ZERO_COMPLETE"):
        fail("CURRENT_MONTH_NOT_CLOSED", "집계 중인 현재 월은 확정할 수 없습니다.")
    entitlement = money(row.calculation.get("provider_amount"))
    paid = await paid_amount(db, row.id)
    if action == "CONFIRM":
        if not row.calculation.get("calculation_complete") or entitlement < 0:
            fail("CALCULATION_REVIEW_REQUIRED", "계산 근거와 귀속을 먼저 확인해 주세요.")
        row.confirmed_fingerprint = row.calculation_fingerprint
        row.confirmed_at = now_utc()
        row.confirmed_by_admin_id = actor.admin_id
    elif action == "HOLD":
        if not (reason or "").strip() or money(amount) <= 0 or money(amount) > max(entitlement - paid, Decimal(0)):
            fail("HOLD_AMOUNT_INVALID", "보류 금액과 공개 사유를 확인해 주세요.", 422)
        row.hold_amount = money(amount)
        row.hold_reason = reason
        row.status = "HELD"
    elif action == "RELEASE_HOLD":
        if not (reason or "").strip() or scheduled_at is None:
            fail("RELEASE_REASON_REQUIRED", "해제 사유와 지급 예정일을 입력해 주세요.", 422)
        row.hold_amount = 0
        row.hold_reason = None
        row.status = "SCHEDULED"
        row.scheduled_at = scheduled_at.astimezone(timezone.utc).replace(tzinfo=None) if scheduled_at.tzinfo is not None else scheduled_at
    elif action == "ADJUST":
        if not (reason or "").strip() or event_id is None or inquiry_id is None:
            fail("ADJUSTMENT_EVIDENCE_REQUIRED", "예약·문의 연결과 조정 사유가 필요합니다.", 422)
        exists = (
            await db.execute(
                select(ProviderPaymentSnapshot.id).where(
                    ProviderPaymentSnapshot.provider_user_id == user_id, ProviderPaymentSnapshot.event_id == event_id
                )
            )
        ).first()
        if not exists:
            fail("ADJUSTMENT_EVENT_FORBIDDEN", "정산 제공자의 예약을 연결해 주세요.", 403)
        from app.models.cs_inquiries import CSInquiry

        inquiry = await db.get(CSInquiry, inquiry_id)
        if inquiry is None or inquiry.deleted_at is not None or inquiry.writer_user_id != user_id:
            fail("ADJUSTMENT_INQUIRY_FORBIDDEN", "해당 제공자의 정산 문의를 연결해 주세요.", 403)
        row.adjustment_amount = money(amount)
        row.adjustment_reason = reason
        row.adjustment_event_id = event_id
        row.adjustment_inquiry_id = inquiry_id
        row.confirmed_fingerprint = None
    elif action == "ZERO_COMPLETE":
        if (
            entitlement != 0
            or paid != 0
            or row.hold_reason
            or row.hold_amount
            or not (reason or "").strip()
            or not row.calculation.get("rows")
            or not row.calculation.get("calculation_complete")
        ):
            fail("ZERO_COMPLETION_NOT_ALLOWED", "지급 기록·보류 없는 종료 월의 확정된 0원만 완료할 수 있습니다.")
        row.confirmed_fingerprint = row.calculation_fingerprint
        row.confirmed_at = now_utc()
        row.confirmed_by_admin_id = actor.admin_id
        row.zero_completed_at = now_utc()
        row.zero_reason = reason
        row.status = "ZERO_COMPLETED"
    else:
        fail("INVALID_SETTLEMENT_ACTION", "정산 작업을 확인해 주세요.", 422)
    row.version += 1
    await audit(db, actor, user_id, action, row, {"amount": int(money(amount)), "reason": reason})
    await db.flush()
    if action == "ADJUST":
        row = await sync_month(db, user_id, month)
    return await settlement_view(db, row)


async def record_payout(db, actor, user_id, month, version, *, request_id, amount, paid_at, account_submission_id, evidence_key):
    await assert_admin_scope(db, actor, user_id)
    if paid_at.tzinfo is not None:
        paid_at = paid_at.astimezone(timezone.utc).replace(tzinfo=None)
    req = request_uuid(request_id)
    await lock_provider(db, user_id)
    existing = (await db.execute(select(ProviderPayoutRecord).where(ProviderPayoutRecord.request_id == req))).scalar_one_or_none()
    if existing:
        ledger = await db.get(ProviderMonthlySettlement, existing.settlement_id)
        if (
            ledger.provider_user_id != user_id
            or ledger.target_month != month
            or existing.amount != money(amount)
            or existing.account_submission_id != account_submission_id
            or existing.paid_at != paid_at
            or existing.evidence_key != evidence_key
        ):
            fail("REQUEST_ID_CONFLICT", "같은 요청 식별자의 지급 내용이 다릅니다.")
        return await settlement_view(db, ledger)
    row = await sync_month(db, user_id, month)
    if row.version != version or row.confirmed_fingerprint != row.calculation_fingerprint:
        fail("SETTLEMENT_CHANGED", "최신 정산 금액을 확인·확정해 주세요.")
    if month == datetime.now(KST).strftime("%Y-%m") or not row.calculation.get("calculation_complete"):
        fail("SETTLEMENT_NOT_PAYABLE", "미확정 근거 또는 집계 중인 월은 지급할 수 없습니다.")
    account = await db.get(ProviderAccountSubmission, account_submission_id)
    latest = await latest_submission(db, ProviderAccountSubmission, user_id)
    if account is None or account.user_id != user_id or account.status != "VERIFIED" or not account.reviewed_at or account.reviewed_at > paid_at:
        fail("ACCOUNT_VERIFICATION_REQUIRED", "이체 당시 확인 완료된 본인 계좌가 필요합니다.")
    if account.id != latest.id and paid_at >= latest.created_at:
        fail("ACCOUNT_CHANGED", "이체 당시 유효한 계좌 제출본을 확인해 주세요.")
    business = await latest_submission(db, ProviderBusinessSubmission, user_id)
    if business is None or business.status != "VERIFIED":
        fail("BUSINESS_VERIFICATION_REQUIRED", "실제 지급 전 사업자 확인을 완료해 주세요.")
    remaining = money(row.calculation.get("provider_amount")) - await paid_amount(db, row.id) - money(row.hold_amount)
    if amount is None:
        fail("PAYOUT_AMOUNT_INVALID", "실제 지급액을 입력해 주세요.", 422)
    rounded = money(amount)
    if Decimal(str(amount)) != rounded:
        fail("PAYOUT_AMOUNT_INVALID", "지급액은 원 단위 정수로 입력해 주세요.", 422)
    amount = rounded
    if not evidence_key.startswith(f"provider_payout_documents/{user_id}/") or ".." in evidence_key or "://" in evidence_key:
        fail("PAYOUT_EVIDENCE_FORBIDDEN", "해당 제공자의 비공개 이체 증빙을 연결해 주세요.", 403)
    if amount <= 0 or amount > remaining or not evidence_key or paid_at > now_utc():
        fail("PAYOUT_AMOUNT_INVALID", "지급 가능한 금액·일자·이체 증빙을 확인해 주세요.", 422)
    record = ProviderPayoutRecord(
        settlement_id=row.id,
        request_id=req,
        amount=amount,
        paid_at=paid_at,
        account_submission_id=account.id,
        recorded_by_admin_id=actor.admin_id,
        evidence_key=evidence_key,
        account_snapshot={
            "bank_name": account.bank_name,
            "masked_number": "****" + account.account_last4,
            "holder": account.account_holder,
            "account_ciphertext": account.account_ciphertext,
            "verified_at": account.reviewed_at.isoformat(),
            "version": account.version,
        },
    )
    db.add(record)
    await db.flush()
    row.version += 1
    if await paid_amount(db, row.id) == money(row.calculation.get("provider_amount")) and row.hold_amount == 0:
        row.status = "PAID"
    await audit(db, actor, user_id, "RECORD_PAYOUT", record, {"amount": int(amount), "settlement_id": row.id})
    await db.flush()
    return await settlement_view(db, row)
