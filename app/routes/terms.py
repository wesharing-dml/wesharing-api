from typing import Optional

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.db import get_async_db
from app.i18n.messages import normalize_locale
from app.models.terms import Term
from app.models.term_revisions import TermRevision
from app.models.user_term_consents import UserTermConsent
from app.routes.users import get_user_from_token
from app.schemas.terms import (
    TERM_TYPE_VALUES,
    TermConsentItemResponse,
    TermConsentListResponse,
    TermConsentRequest,
    TermConsentStatusResponse,
    TermResponse,
    TermsListResponse,
)
from app.services.term_service import get_terms
from app.services.consent_policy_service import effective_settings_terms, consent_status

class TermRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def no_cache(request):
            response = await handler(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        return no_cache


router = APIRouter(prefix="/terms", route_class=TermRoute)

SETTINGS_TERM_KEYS = (
    "settings_service_terms_v1",
    "settings_privacy_policy_v1",
    "settings_location_terms_v1",
)

# Display-only policies must not expand the settings consent scope.
SETTINGS_DISPLAY_TERM_KEYS = (*SETTINGS_TERM_KEYS, "pricing_deposit_refund_policy")


def _term_response(term: Term) -> TermResponse:
    return TermResponse(
        id=term.id,
        revision_id=getattr(term, "current_revision_id", None),
        term_key=term.term_key,
        locale=term.locale,
        term_type=term.term_type,
        category=term.category,
        title=term.title,
        content=term.content,
        is_required=term.is_required,
        sort_order=term.sort_order,
        metadata=term.metadata_json,
    )


@router.get(
    "/settings",
    response_model=TermsListResponse,
    openapi_extra={"summary": "설정 화면용 법정 약관 목록 조회", "x-summary-kr": "설정 화면용 법정 약관 목록 조회"},
)
async def list_settings_terms(
    locale: str | None = Query("ko", description="표시 언어 locale"),
    db: AsyncSession = Depends(get_async_db),
):
    """설정에는 서비스·개인정보·위치 약관과 취소 및 환불 정책을 노출한다."""
    requested_locale = normalize_locale(locale)
    # Include the informational refund policy in display selection only.
    rows, upcoming = await effective_settings_terms(db, requested_locale, keys=SETTINGS_DISPLAY_TERM_KEYS)
    return TermsListResponse(locale=requested_locale, items=[_term_response(term) for term in rows], upcoming=upcoming)


@router.get(
    "/me/status",
    summary="로그인·앱 재진입 시 필수 동의/가입 완료 상태 확인",
    responses={200: {"model": TermConsentStatusResponse}},
)
async def get_my_consent_status(user_data: dict = Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    """로그인 직후·앱 재진입 및 약관 동의 제한 오류 수신 시 호출합니다.

    기존 회원도 required_consent_missing=true이면 required_documents의 원문·버전·시행일로
    동의 팝업을 표시합니다. GET /api/terms/me/consents는 동의 이력 조회이며 이 API를 대신하지 않습니다.
    신규 가입은 signup_pending을 함께 확인합니다. upcoming은 미시행 변경 안내입니다.

    POST /api/terms/consents에 표시한 term_key와 revision_id를 전달한 뒤 이 API를 재조회합니다.
    REQUIRED_TERMS_CONSENT_REQUIRED는 일반 활동 요청에서 HTTP 200, success=false,
    code 및 status_endpoint로 반환됩니다. 일반 오류 알럿 대신 동의 팝업으로 연결하며 로그인은 유지합니다.
    """
    return await consent_status(db, int(user_data["user_id"]))


@router.get(
    "",
    response_model=TermsListResponse,
    openapi_extra={"summary": "약관 목록 조회", "x-summary-kr": "약관 목록 조회"},
)
async def list_terms(
    term_type: Optional[str] = Query(
        None,
        description=(
            "약관 묶음 종류(optional). 예: EVENT_PAYMENT, EVENT_PARTICIPATION(이벤트 참여/안전 위험 수칙), "
            "BOOKING_CONDITIONAL, CONTRACT_STANDARD"
        ),
    ),
    term_key: Optional[str] = Query(
        None,
        description="약관 고유 키(optional). term_type와 함께 보내면 OR 조건으로 필터링",
    ),
    is_active: Optional[bool] = Query(
        None,
        description="사용 여부 필터(optional). 미전달 시 기존과 동일하게 활성(true) 항목만 조회",
    ),
    category: Optional[str] = Query(None, description="특정 category만 필터링할 때 사용"),
    locale: Optional[str] = Query("ko", description="표시 언어 locale. en 요청 시 영어 항목을 우선 반환하고 없으면 ko로 fallback"),
    db: AsyncSession = Depends(get_async_db),
):
    """term_type/term_key를 기준으로 약관/안내/체크리스트 목록을 조회합니다."""
    if term_type is not None and term_type not in TERM_TYPE_VALUES:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_TERM_TYPE",
                "content": f"term_type은 {', '.join(TERM_TYPE_VALUES)} 중 하나여야 합니다.",
            },
        )

    rows = await get_terms(
        db,
        term_type=term_type,
        term_key=term_key,
        is_active=is_active,
        category=category,
        locale=locale,
    )
    response_locale = normalize_locale(locale)
    return TermsListResponse(
        term_type=term_type,
        term_key=term_key,
        locale=response_locale,
        items=[_term_response(term) for term in rows],
    )


@router.post(
    "/consents",
    response_model=TermConsentListResponse,
    openapi_extra={"summary": "현재 약관 버전 동의 기록", "x-summary-kr": "현재 약관 버전 동의 기록"},
)
async def record_term_consents(
    request: TermConsentRequest,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    """동일한 활성 동의는 중복 저장하지 않고, 새 버전의 약관은 별도 이력으로 남깁니다.

    GET /api/terms/me/status의 required_documents에서 표시한 문서의 term_key를 term_keys로,
    revision_id를 expected_revision_ids[term_key]로 전달합니다. 기존 회원 재동의에도 사용합니다.
    저장 후 상태 API를 재조회하여 required_consent_missing=false인지 확인합니다.
    문서 버전이 달라지면 TERM_REVISION_CHANGED를 반환하므로 최신 문서를 다시 표시해야 합니다.
    서비스 오류는 HTTP 200에서도 success=false와 code를 확인합니다.
    """
    user_id = int(user_data["user_id"])
    requested_keys = list(dict.fromkeys(key.strip() for key in request.term_keys if key and key.strip()))
    if not requested_keys:
        raise HTTPException(status_code=422, detail={"code": "TERM_KEYS_REQUIRED", "content": "동의할 약관을 하나 이상 선택해야 합니다."})
    unknown_keys = sorted(set(requested_keys) - set(SETTINGS_TERM_KEYS))
    if unknown_keys:
        raise HTTPException(status_code=422, detail={"code": "INVALID_SETTINGS_TERM_KEYS", "content": f"설정 약관이 아닌 키가 포함되어 있습니다: {', '.join(unknown_keys)}"})

    # Serialize consent requests for the same user without reading profile data.
    await db.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"), {"id": user_id})
    locale = normalize_locale(request.locale)
    effective_terms, _ = await effective_settings_terms(db, locale)
    terms = [term for term in effective_terms if term.term_key in requested_keys]
    if len(terms) != len(requested_keys):
        found = {term.term_key for term in terms}
        missing = [key for key in requested_keys if key not in found]
        raise HTTPException(status_code=409, detail={"code": "CURRENT_TERM_NOT_FOUND", "content": f"현재 활성 약관을 찾을 수 없습니다: {', '.join(missing)}"})

    term_by_key = {term.term_key: term for term in terms}
    for term in terms:
        expected = request.expected_revision_ids.get(term.term_key)
        if (term.is_required and expected is None) or (expected is not None and expected != term.current_revision_id):
            raise HTTPException(status_code=409, detail={"code": "TERM_REVISION_CHANGED", "content": "약관이 변경되었습니다. 최신 내용을 확인한 후 다시 동의해주세요."})
    active_consents = list(
        (
            await db.execute(
                select(UserTermConsent).where(
                    UserTermConsent.user_id == user_id,
                    UserTermConsent.term_id.in_([term.id for term in terms]),
                    UserTermConsent.withdrawn_at.is_(None),
                    UserTermConsent.deleted_at.is_(None),
                )
            )
        ).scalars()
    )
    active_revisions = {(consent.term_id, consent.term_revision_id) for consent in active_consents}
    for key in requested_keys:
        term = term_by_key[key]
        if (term.id, term.current_revision_id) in active_revisions:
            continue
        metadata = term.metadata_json if isinstance(term.metadata_json, dict) else {}
        db.add(
            UserTermConsent(
                user_id=user_id,
                term_id=term.id,
                term_revision_id=term.current_revision_id,
                term_key=term.term_key,
                document_type="PRIVACY_POLICY_ACKNOWLEDGEMENT" if key == "settings_privacy_policy_v1" else str(metadata.get("document_type") or term.category),
                document_version=str(metadata.get("version") or "1.0"),
                consent_source=request.consent_source.strip() or "settings",
                consented_at=datetime.utcnow(),
            )
        )
    if request.age_over_14_confirmed is True:
        await db.execute(text("INSERT INTO user_age_confirmations(user_id,confirmed,source) VALUES(:id,true,:source) ON CONFLICT(user_id) DO NOTHING"),
            {"id": user_id, "source": request.consent_source.strip() or "signup"})
    await db.commit()

    rows = list(
        (
            await db.execute(
                select(UserTermConsent)
                .where(UserTermConsent.user_id == user_id, UserTermConsent.term_id.in_([term.id for term in terms]))
                .order_by(UserTermConsent.consented_at.desc(), UserTermConsent.id.desc())
            )
        ).scalars()
    )
    current_ids = {term.id: term.current_revision_id for term in terms}
    return TermConsentListResponse(items=[_consent_response(row, current_ids.get(row.term_id)) for row in rows])


def _consent_response(consent: UserTermConsent, current_revision_id=None) -> TermConsentItemResponse:
    return TermConsentItemResponse(
        is_current_revision=(consent.term_revision_id == current_revision_id) if current_revision_id is not None else None,
        id=getattr(consent, "id", None),
        revision_id=getattr(consent, "term_revision_id", None),
        term_key=consent.term_key,
        document_type=consent.document_type,
        document_version=consent.document_version,
        consent_source=consent.consent_source,
        consented_at=consent.consented_at,
        withdrawn_at=consent.withdrawn_at,
    )


@router.get(
    "/me/consents",
    response_model=TermConsentListResponse,
    openapi_extra={"summary": "내 약관 동의 이력 조회", "x-summary-kr": "내 약관 동의 이력 조회"},
)
async def list_my_term_consents(
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    rows = list(
        (
            await db.execute(
                select(UserTermConsent)
                .where(UserTermConsent.user_id == int(user_data["user_id"]), UserTermConsent.deleted_at.is_(None))
                .order_by(UserTermConsent.consented_at.desc(), UserTermConsent.id.desc())
            )
        ).scalars()
    )
    effective_terms, _ = await effective_settings_terms(db)
    current_ids = {t.id: t.current_revision_id for t in effective_terms}
    return TermConsentListResponse(items=[_consent_response(row, current_ids.get(row.term_id)) for row in rows])


@router.delete(
    "/consents/{term_key}",
    response_model=TermConsentItemResponse,
    openapi_extra={"summary": "선택 약관 동의 철회", "x-summary-kr": "선택 약관 동의 철회"},
)
async def withdraw_optional_term_consent(
    term_key: str,
    user_data: dict = Depends(get_user_from_token),
    db: AsyncSession = Depends(get_async_db),
):
    term = (
        await db.execute(
            select(Term).where(Term.term_key == term_key, Term.locale == "ko", Term.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if term is None:
        raise HTTPException(status_code=404, detail={"code": "TERM_NOT_FOUND", "content": "약관을 찾을 수 없습니다."})
    if term.is_required:
        raise HTTPException(status_code=409, detail={"code": "REQUIRED_TERM_WITHDRAWAL_NOT_ALLOWED", "content": "필수 약관 동의는 철회할 수 없습니다."})
    await db.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"), {"id": int(user_data["user_id"])})
    consents = list((await db.execute(
        select(UserTermConsent).where(
            UserTermConsent.user_id == int(user_data["user_id"]),
            UserTermConsent.term_id == term.id,
            UserTermConsent.withdrawn_at.is_(None),
            UserTermConsent.deleted_at.is_(None),
        ).order_by(UserTermConsent.consented_at.desc(), UserTermConsent.id.desc()).with_for_update()
    )).scalars().all())
    if not consents:
        raise HTTPException(status_code=404, detail={"code": "TERM_CONSENT_NOT_FOUND", "content": "활성 동의 이력을 찾을 수 없습니다."})
    # One withdrawal covers this optional permission across all saved revisions.
    consent = consents[0]
    now = datetime.utcnow()
    for item in consents:
        item.withdrawn_at = now
    await db.commit()
    await db.refresh(consent)
    return _consent_response(consent)


@router.get("/me/consents/{consent_id}/document")
async def get_consented_term_document(consent_id: int, user_data: dict = Depends(get_user_from_token), db: AsyncSession = Depends(get_async_db)):
    result = await db.execute(
        select(TermRevision).join(UserTermConsent, UserTermConsent.term_revision_id == TermRevision.id).where(
            UserTermConsent.id == consent_id,
            UserTermConsent.user_id == int(user_data["user_id"]),
            UserTermConsent.deleted_at.is_(None),
        )
    )
    revision = result.scalar_one_or_none()
    if revision is None:
        raise HTTPException(status_code=404, detail={"code": "CONSENT_DOCUMENT_NOT_FOUND", "content": "동의한 약관 원문을 찾을 수 없습니다."})
    return {"revision_id": revision.id, "revision_number": revision.revision_number, "title": revision.title,
            "content": revision.content, "metadata": revision.metadata_json, "document_hash": revision.document_hash}
