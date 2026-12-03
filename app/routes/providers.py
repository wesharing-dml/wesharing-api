"""Provider-owned business, reservation and monthly settlement APIs."""

import uuid
from datetime import date
from fastapi import APIRouter, Depends, File, UploadFile, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
import fitz
from app.config.db import get_async_db
from app.models.users import User
from app.models.spaces import Space
from app.models.events import Event
from app.models.event_payments import EventPayment
from app.models.provider_management import ProviderBusinessSubmission, ProviderAccountSubmission, ProviderPaymentSnapshot
from app.routes.users import get_user_from_token
from app.schemas.providers import BusinessSubmissionRequest, AccountSubmissionRequest
from app.services import provider_management_service as service
from app.utils.file_util import S3FileUtil


def require_provider_feature():
    if not service.config.PROVIDER_MANAGEMENT_ENABLED:
        service.fail("PROVIDER_MANAGEMENT_DISABLED", "제공자 관리 기능이 아직 활성화되지 않았습니다.", 503)


router = APIRouter(prefix="/providers", tags=["provider-management"], dependencies=[Depends(require_provider_feature)])


@router.get("/me/status")
async def get_provider_status(user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    return await service.provider_status(db, int(user_data["user_id"]))


@router.post("/me/registration-reminder/dismiss")
async def dismiss_provider_reminder(user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    result = await service.dismiss_reminder(db, int(user_data["user_id"]))
    await db.commit()
    return result


@router.get("/me/business")
async def get_business(user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    return service.submission_view(await service.latest_submission(db, ProviderBusinessSubmission, int(user_data["user_id"])))


@router.get("/me/account")
async def get_account(user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    return service.submission_view(await service.latest_submission(db, ProviderAccountSubmission, int(user_data["user_id"])))


@router.get("/me/submissions/history")
async def submission_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_data=Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    result = {}
    for key, model in [("business", ProviderBusinessSubmission), ("account", ProviderAccountSubmission)]:
        rows = (
            (
                await db.execute(
                    select(model)
                    .where(model.user_id == int(user_data["user_id"]), model.deleted_at.is_(None))
                    .order_by(model.id.desc())
                    .offset(offset)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        result[key] = [service.submission_view(row) for row in rows]
    return result


def provider_storage():
    if not service.config.PROVIDER_DOCUMENT_BUCKET:
        service.fail("PROVIDER_DOCUMENT_STORAGE_REQUIRED", "비공개 사업자·계좌 서류 저장소 설정이 필요합니다.", 503)
    storage = S3FileUtil()
    storage.bucket_name = service.config.PROVIDER_DOCUMENT_BUCKET
    try:
        block = storage.s3_client.get_public_access_block(Bucket=storage.bucket_name)["PublicAccessBlockConfiguration"]
        if not all(block.get(key) for key in ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")):
            raise ValueError("public access")
    except Exception:
        service.fail("PROVIDER_DOCUMENT_STORAGE_UNSAFE", "서류 저장소의 비공개 접근 설정을 확인해 주세요.", 503)
    return storage


async def require_uploaded_document(user_id, key):
    service.validate_document(user_id, key)
    s3 = provider_storage()
    try:
        item = s3.s3_client.head_object(Bucket=s3.bucket_name, Key=key)
    except Exception:
        service.fail("DOCUMENT_NOT_FOUND", "업로드한 서류를 확인할 수 없습니다.", 422)
    if item.get("ContentType") not in ("application/pdf", "image/png", "image/jpeg") or not 0 < item.get("ContentLength", 0) <= 10 * 1024 * 1024:
        service.fail("INVALID_DOCUMENT", "지원하는 등록증·통장 사본 파일을 제출해 주세요.", 422)


@router.post("/me/business")
async def post_business(payload: BusinessSubmissionRequest, user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    uid = int(user_data["user_id"])
    await require_uploaded_document(uid, payload.document_key)
    result = await service.submit_business(db, uid, payload)
    await db.commit()
    return result


@router.post("/me/account")
async def post_account(payload: AccountSubmissionRequest, user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    uid = int(user_data["user_id"])
    await require_uploaded_document(uid, payload.document_key)
    result = await service.submit_account(db, uid, payload)
    await db.commit()
    return result


@router.post("/me/documents")
async def upload_document(file: UploadFile = File(...), user_data=Depends(get_user_from_token)):
    types = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}
    if file.content_type not in types:
        service.fail("INVALID_DOCUMENT_TYPE", "PDF·PNG·JPEG 서류만 업로드할 수 있습니다.", 422)
    body = await file.read(10 * 1024 * 1024 + 1)
    if not body or len(body) > 10 * 1024 * 1024:
        service.fail("DOCUMENT_TOO_LARGE", "서류는 10MB 이하여야 합니다.", 422)
    try:
        document = fitz.open(stream=body, filetype=types[file.content_type])
        pages = document.page_count
        document.close()
        if not 1 <= pages <= 10:
            raise ValueError("pages")
    except Exception:
        service.fail("INVALID_DOCUMENT", "읽을 수 있는 서류 파일을 업로드해 주세요.", 422)
    key = service.document_prefix(user_data["user_id"]) + str(uuid.uuid4()) + "." + types[file.content_type]
    provider_storage().upload_file_bytes(key, body, file.content_type)
    return {"document_key": key, "file_name": file.filename, "content_type": file.content_type}


@router.get("/me/documents/{document_key:path}/download-url")
async def document_url(document_key: str, user_data=Depends(get_user_from_token)):
    uid = int(user_data["user_id"])
    await require_uploaded_document(uid, document_key)
    return {"download_url": provider_storage().generate_download_presigned_url(document_key, expires_in=300), "expires_in": 300}


async def owned_space(db, user_id, space_id):
    space = (await db.execute(select(Space).where(Space.id == space_id, Space.owner_id == f"u_{user_id}"))).scalar_one_or_none()
    if space is None:
        service.fail("PROVIDER_SPACE_NOT_FOUND", "본인이 등록한 공간을 찾을 수 없습니다.", 404)
    return space


async def reservation_item(db, event, space):
    requester = await db.get(User, event.proposer_id)
    payment = (
        await db.execute(
            select(EventPayment).where(
                EventPayment.event_id == event.id, EventPayment.user_id == event.proposer_id, EventPayment.deleted_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    return {
        "reservation_id": event.id,
        "event_id": event.id,
        "space_id": space.id,
        "space_name": space.name,
        "title": event.title,
        "reservation_type": event.reservation_type,
        "requester_display_name": requester.nickname if requester else None,
        "activity_date": event.activity_date,
        "activity_end_date": event.activity_end_date,
        "start_at": service.utc_iso(event.activity_start_at),
        "end_at": service.utc_iso(event.activity_end_at),
        "time_slots": event.time_slots,
        "expected_participants": event.expected_participants,
        "approval_status": event.status,
        "lifecycle_status": event.lifecycle_status,
        "payment_status": payment.status if payment else "UNPAID",
        "payment_amount": float(payment.final_amount) if payment else None,
        "currency": payment.currency if payment else None,
        "detail_endpoint": f"/api/providers/me/reservations/{event.id}",
    }


@router.get("/me/reservations")
async def reservations(
    space_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    lifecycle_status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_data=Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    uid = int(user_data["user_id"])
    if start_date and end_date and start_date > end_date:
        service.fail("INVALID_DATE_RANGE", "조회 기간을 확인해 주세요.", 422)
    if space_id is not None:
        await owned_space(db, uid, space_id)
    conditions = [Space.owner_id == f"u_{uid}", Event.deleted_at.is_(None)]
    if space_id is not None:
        conditions.append(Event.space_id == space_id)
    if start_date:
        conditions.append(func.coalesce(Event.activity_end_date, Event.activity_date) >= start_date.isoformat())
    if end_date:
        conditions.append(Event.activity_date <= end_date.isoformat())
    if lifecycle_status:
        conditions.append(Event.lifecycle_status == lifecycle_status)
    stmt = select(Event, Space).join(Space, Space.id == Event.space_id).where(*conditions)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(Event.activity_start_at.desc(), Event.id.desc()).offset(offset).limit(limit))).all()
    return {"items": [await reservation_item(db, e, s) for e, s in rows], "total_count": total, "limit": limit, "offset": offset}


@router.get("/me/reservations/{reservation_id}")
async def reservation_detail(reservation_id: int, user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    row = (
        await db.execute(
            select(Event, Space)
            .join(Space, Space.id == Event.space_id)
            .where(Event.id == reservation_id, Event.deleted_at.is_(None), Space.owner_id == f"u_{int(user_data['user_id'])}")
        )
    ).one_or_none()
    if row is None:
        service.fail("PROVIDER_RESERVATION_NOT_FOUND", "본인 공간의 예약을 찾을 수 없습니다.", 404)
    event, space = row
    result = await reservation_item(db, event, space)
    result["application"] = {
        "purpose": event.purpose,
        "equipment_types": event.equipment_types,
        "food_policy": event.food_policy,
        "alcohol_policy": event.alcohol_policy,
        "noise_level": event.noise_level,
        "special_requests": event.special_requests,
    }
    return result


@router.get("/me/meetings")
async def created_meetings(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_data=Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    uid = int(user_data["user_id"])
    conditions = [Event.proposer_id == uid, Event.reservation_type == "MEETING", Event.deleted_at.is_(None)]
    total = (await db.execute(select(func.count()).select_from(Event).join(Space, Space.id == Event.space_id).where(*conditions))).scalar_one()
    rows = (
        await db.execute(
            select(Event, Space)
            .join(Space, Space.id == Event.space_id)
            .where(*conditions)
            .order_by(Event.created_at.desc(), Event.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    from app.models.event_participants import EventParticipant

    items = []
    for event, space in rows:
        item = await reservation_item(db, event, space)
        item["participant_count"] = (
            await db.execute(
                select(func.coalesce(func.sum(EventParticipant.participant_count), 0)).where(
                    EventParticipant.event_id == event.id, EventParticipant.deleted_at.is_(None), EventParticipant.application_status == "APPROVED"
                )
            )
        ).scalar_one()
        item["detail_endpoint"] = f"/api/events/{event.id}"
        items.append(item)
    return {"items": items, "total_count": total, "limit": limit, "offset": offset}


@router.get("/me/settlements/{target_month}")
async def monthly_settlement(
    target_month: str, space_id: int | None = None, user_data=Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)
):
    uid = int(user_data["user_id"])
    if space_id is not None:
        # Historical settlement access belongs to the original provider even
        # if the space subsequently changes owner.
        snapshot = (
            await db.execute(
                select(ProviderPaymentSnapshot.id)
                .where(ProviderPaymentSnapshot.provider_user_id == uid, ProviderPaymentSnapshot.space_id == space_id)
                .limit(1)
            )
        ).first()
        if not snapshot:
            await owned_space(db, uid, space_id)
    row = await service.sync_month(db, uid, target_month)
    result = await service.settlement_view(db, row, space_id)
    await db.commit()
    return result
