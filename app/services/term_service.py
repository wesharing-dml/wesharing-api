from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n.messages import DEFAULT_LOCALE, normalize_locale
from app.models.terms import Term


async def get_terms(
    db: AsyncSession,
    *,
    term_type: Optional[str] = None,
    term_key: Optional[str] = None,
    is_active: Optional[bool] = None,
    category: Optional[str] = None,
    locale: Optional[str] = None,
) -> list[Term]:
    requested_locale = normalize_locale(locale)
    stmt = select(Term).where(
        Term.deleted_at.is_(None),
    )

    # 기존 호환: 파라미터 미전달 시 활성 약관만 반환
    if is_active is None:
        stmt = stmt.where(Term.is_active.is_(True))
    else:
        stmt = stmt.where(Term.is_active.is_(is_active))

    if term_type and term_key:
        stmt = stmt.where(or_(Term.term_type == term_type, Term.term_key == term_key))
    elif term_type:
        stmt = stmt.where(Term.term_type == term_type)
    elif term_key:
        stmt = stmt.where(Term.term_key == term_key)

    if category:
        stmt = stmt.where(Term.category == category)

    stmt = stmt.order_by(Term.category.asc(), Term.sort_order.asc(), Term.id.asc())

    locale_stmt = stmt.where(Term.locale == requested_locale)
    result = await db.execute(locale_stmt)
    rows = list(result.scalars().all())
    if requested_locale != DEFAULT_LOCALE:
        seen_keys = {row.term_key for row in rows}
        fallback_result = await db.execute(stmt.where(Term.locale == DEFAULT_LOCALE))
        rows += [row for row in fallback_result.scalars().all() if row.term_key not in seen_keys]

    # Display policies use effective revisions too, without expanding consent scope.
    from app.services.consent_policy_service import SETTINGS_KEYS, effective_settings_terms
    display_keys = (*SETTINGS_KEYS, "pricing_deposit_refund_policy")
    if any(row.term_key in display_keys for row in rows):
        effective, _ = await effective_settings_terms(db, requested_locale, keys=display_keys)
        by_key = {term.term_key: term for term in effective}
        rows = [by_key.get(row.term_key, row) for row in rows]
    return rows
