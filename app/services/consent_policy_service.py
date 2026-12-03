"""Choose the effective document, not simply the latest published revision."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.users import User
from app.models.terms import Term
from app.models.term_revisions import TermRevision
from app.models.user_term_consents import UserTermConsent

SETTINGS_KEYS = ("settings_service_terms_v1", "settings_privacy_policy_v1", "settings_location_terms_v1")


def effective_revision(revisions, now=None):
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    today = current.astimezone(ZoneInfo("Asia/Seoul")).date().isoformat()
    eligible = [r for r in revisions if str((r.metadata_json or {}).get("effective_at") or "0001-01-01")[:10] <= today]
    return max(eligible, key=lambda r: r.revision_number) if eligible else None


async def effective_settings_terms(db, locale="ko", *, keys=SETTINGS_KEYS, now=None):
    # All locales use the same implemented policy; Korean fallback remains available.
    terms = list((await db.execute(select(Term).where(Term.term_key.in_(keys), Term.locale.in_([locale, "ko"]),
        Term.is_active.is_(True), Term.deleted_at.is_(None)).order_by(Term.sort_order, Term.id))).scalars())
    revisions = list((await db.execute(select(TermRevision).where(TermRevision.term_id.in_([t.id for t in terms])))).scalars())
    canonical = {t.term_key: (t, effective_revision([r for r in revisions if r.term_id == t.id], now)) for t in terms if t.locale == 'ko'}
    result, upcoming, seen = [], [], set()
    for term in sorted(terms, key=lambda t: (t.locale != locale, t.sort_order)):
        if term.term_key in seen:
            continue
        candidates = [r for r in revisions if r.term_id == term.id]
        chosen = effective_revision(candidates, now)
        original = canonical.get(term.term_key)
        if term.locale != 'ko' and original and original[1] is not None:
            ko_term, ko_revision = original
            def semantic_version(r):
                m = r.metadata_json or {}
                return (str(m.get('version') or '1.0'), str(m.get('effective_at') or '0001-01-01')[:10])
            if chosen is None or semantic_version(chosen) != semantic_version(ko_revision):
                term, chosen = ko_term, ko_revision
        if chosen is None:
            raise HTTPException(503, detail={"code": "EFFECTIVE_TERM_UNAVAILABLE", "content": "시행 중인 약관을 확인할 수 없습니다."})
        seen.add(term.term_key)
        values = {c.name: getattr(term, c.name) for c in term.__table__.columns}
        values.update(title=chosen.title, content=chosen.content, metadata_json=chosen.metadata_json, current_revision_id=chosen.id)
        result.append(SimpleNamespace(**values))
        announcement_term, announcement_current = canonical.get(term.term_key, (term, chosen))
        announcement_candidates = [r for r in revisions if r.term_id == announcement_term.id]
        for revision in announcement_candidates:
            if announcement_current and revision.revision_number > announcement_current.revision_number:
                upcoming.append({"term_key": term.term_key, "revision_id": revision.id, "title": revision.title,
                    "content": revision.content, "metadata": revision.metadata_json, "requires_consent": False})
    return result, upcoming


def missing_contact_profile_fields(user: User) -> list[str]:
    values = {
        "real_name": user.real_name,
        "phone_number": user.phone_number,
        "email": user.email or user.contact_email,
        "nickname": user.nickname,
    }
    return [field for field, value in values.items() if not (value or "").strip()]


def require_contact_profile(user: User) -> None:
    missing = missing_contact_profile_fields(user)
    if missing:
        raise HTTPException(403, detail={
            "code": "CONTACT_PROFILE_REQUIRED",
            "content": "누락된 회원정보를 입력한 후 다시 진행해 주세요.",
            "missing_profile_fields": missing,
            "status_endpoint": "/api/terms/me/status",
        })


async def booking_contact_snapshot(db, user_id: int) -> dict[str, str]:
    user = (await db.execute(select(User).where(User.id == user_id, User.deleted_at.is_(None)))).scalar_one_or_none()
    if user is None:
        raise HTTPException(401, detail={"code": "ACCOUNT_UNAVAILABLE", "content": "사용할 수 없는 계정입니다."})
    require_contact_profile(user)
    return {
        "real_name": user.real_name.strip(),
        "phone_number": user.phone_number.strip(),
        "email": (user.email or user.contact_email).strip(),
        "nickname": user.nickname.strip(),
    }


def reservation_contact_for_owner(event, space, viewer_id: int) -> dict | None:
    if space is not None and space.owner_id == f"u_{viewer_id}":
        return event.reservation_contact_snapshot
    return None


async def consent_status(db, user_id):
    user = (await db.execute(select(User).where(User.id == user_id, User.deleted_at.is_(None)))).scalar_one_or_none()
    if user is None:
        raise HTTPException(401, detail={"code": "ACCOUNT_UNAVAILABLE", "content": "사용할 수 없는 계정입니다."})
    terms, upcoming = await effective_settings_terms(db)
    required = [t for t in terms if t.is_required]
    if len(required) < 2:
        raise HTTPException(503, detail={"code": "REQUIRED_TERMS_UNAVAILABLE", "content": "필수 가입 문서를 확인할 수 없습니다."})
    consents = list((await db.execute(select(UserTermConsent).where(UserTermConsent.user_id == user_id,
        UserTermConsent.withdrawn_at.is_(None), UserTermConsent.deleted_at.is_(None)))).scalars())
    accepted = {(c.term_id, c.term_revision_id) for c in consents}
    accepted_keys = {t.term_key for t in required if (t.id, t.current_revision_id) in accepted}
    # Equivalent, current translations grant the same permission; stale
    # translations fall back to the canonical Korean document on display.
    locales = set((await db.execute(select(Term.locale).where(Term.id.in_([c.term_id for c in consents])))).scalars())
    by_key = {t.term_key:t for t in required}
    for locale in locales - {'ko'}:
        localized, _ = await effective_settings_terms(db, locale)
        for term in localized:
            canonical_term = by_key.get(term.term_key)
            if canonical_term and (term.id, term.current_revision_id) in accepted:
                accepted_keys.add(term.term_key)
    missing = [t for t in required if t.term_key not in accepted_keys]
    age = (await db.execute(text("SELECT confirmed_at FROM user_age_confirmations WHERE user_id=:id"), {"id": user_id})).scalar()
    pending = str(user.status) == "USER_INFO_PENDING"
    missing_profile_fields = missing_contact_profile_fields(user)
    return {"signup_pending": pending, "required_consent_missing": bool(missing),
        "missing_profile_fields": missing_profile_fields,
        "onboarding_complete": not pending and not missing and not missing_profile_fields,
        "missing_term_keys": [t.term_key for t in missing], "age_confirmation_required": pending and age is None,
        "age_over_14_confirmed_at": age, "upcoming": upcoming,
        "required_documents": [{"term_key": t.term_key, "revision_id": t.current_revision_id, "title": t.title,
            "content": t.content, "version": (t.metadata_json or {}).get("version"),
            "effective_at": (t.metadata_json or {}).get("effective_at"),
            "confirmation_type": "NOTICE_ACKNOWLEDGEMENT" if t.term_key == "settings_privacy_policy_v1" else "CONSENT"} for t in required]}


async def assert_signup_consents(db, user_id, age_confirmed=None):
    await db.execute(text("SELECT id FROM users WHERE id=:id FOR UPDATE"), {"id": user_id})
    if age_confirmed is True:
        await db.execute(text("""INSERT INTO user_age_confirmations(user_id,confirmed,source) VALUES(:id,true,'signup')
            ON CONFLICT(user_id) DO NOTHING"""), {"id": user_id})
    state = await consent_status(db, user_id)
    if state["required_consent_missing"] or state["age_confirmation_required"] or age_confirmed is False:
        raise HTTPException(403, detail={"code": "SIGNUP_CONSENT_REQUIRED", "content": "필수 약관 동의와 만 14세 이상 확인 후 가입을 완료해주세요.",
            "missing_term_keys": state["missing_term_keys"], "age_confirmation_required": state["age_confirmation_required"] or age_confirmed is False})
