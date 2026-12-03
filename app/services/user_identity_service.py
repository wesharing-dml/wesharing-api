"""Active-account identities; deleted rows and their ownership remain immutable."""

import hashlib
from datetime import datetime
from fastapi import HTTPException
from sqlalchemy import select, text, func
from sqlalchemy.exc import IntegrityError
from app.models.users import User
from app.schemas.users import UserStatus
from app.services.social_oauth import OAuthProviderError

FIELDS = {"kakao": "kakao_account_id", "google": "google_account_id", "naver": "naver_account_id", "apple": "apple_account_id"}


def is_active_identity_conflict(exc):
    names = {"ux_users_active_email"} | {"ix_users_" + provider + "_account_id" for provider in FIELDS}
    cause = exc.orig
    seen = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        state = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
        name = getattr(cause, "constraint_name", None) or getattr(getattr(cause, "diag", None), "constraint_name", None)
        if state == "23505" and name in names:
            return True
        cause = getattr(cause, "__cause__", None)
    return False


async def lock_identity(db, kind, value):
    # Fixed 64-bit key, no credential/email text in database lock diagnostics.
    key = int.from_bytes(hashlib.sha256((kind + ":" + value).encode()).digest()[:8], "big", signed=True)
    await db.execute(text("SELECT pg_advisory_xact_lock(:identity_key)"), {"identity_key": key})


async def assert_active_subject(db, user_id):
    found = (await db.execute(select(User.id).where(User.id == user_id, User.deleted_at.is_(None)))).scalar_one_or_none()
    if found is None:
        raise HTTPException(401, detail={"code": "INVALID_TOKEN", "content": "Invalid token"})


async def find_or_create_oauth_user(db, identity, *, provider, account_id_field):
    if FIELDS.get(provider) != account_id_field:
        raise ValueError("Unsupported provider identity field")
    prefix = provider.upper()
    column = getattr(User, account_id_field)
    account_id = identity.account_id
    if not isinstance(account_id, str) or not account_id:
        raise OAuthProviderError(prefix + "_ACCOUNT_ID_MISSING", "소셜 계정 식별자를 확인할 수 없습니다.")
    await lock_identity(db, provider, account_id)

    async def load():
        return (await db.execute(select(User).where(column == account_id, User.deleted_at.is_(None)).with_for_update())).scalar_one_or_none()

    def validate(user):
        if user.status == UserStatus.BLOCKED:
            raise OAuthProviderError(prefix + "_ACCOUNT_BLOCKED", "차단된 계정은 로그인할 수 없습니다.", status_code=403)
        if provider == "kakao" and (user.email or "").strip().lower() != (identity.email or "").strip().lower():
            raise OAuthProviderError("KAKAO_ACCOUNT_EMAIL_MISMATCH", "카카오 계정의 기존 연결 정보를 확인해주세요.", status_code=409)

    user = await load()
    if user is not None:
        validate(user)
        if user.status == UserStatus.EMAIL_PENDING:
            user.status = UserStatus.USER_INFO_PENDING
            user.verified_at = datetime.utcnow()
            user.verification_code = None
            user.verification_expires_at = None
            await db.flush()
        return user, False
    deleted = (
        await db.execute(
            select(User).where(column == account_id, User.deleted_at.is_not(None)).order_by(User.deleted_at.desc(), User.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    email = (identity.email or "").strip().lower()
    if not email and deleted is not None and provider == "apple":
        email = (deleted.email or "").strip().lower()  # Existing Apple verified-email fallback only.
    if not email:
        raise OAuthProviderError(prefix + "_EMAIL_REQUIRED", "로그인에 필요한 이메일 동의가 필요합니다.")
    await lock_identity(db, "email", email)
    matches = (
        (await db.execute(select(User).where(func.lower(func.btrim(User.email)) == email, User.deleted_at.is_(None)).with_for_update()))
        .scalars()
        .all()
    )
    if len(matches) > 1 or (matches and deleted is not None):
        # A rejoin must not silently become a link into another active account.
        raise OAuthProviderError(
            prefix + "_EMAIL_ACCOUNT_CONFLICT", "이미 사용 중인 이메일 계정이 있습니다. 기존 계정으로 로그인해주세요.", status_code=409
        )
    user = matches[0] if matches else None
    if user is not None:
        validate(user)
        linked = getattr(user, account_id_field)
        if linked and linked != account_id:
            raise OAuthProviderError(prefix + "_ACCOUNT_CONFLICT", "다른 소셜 계정이 이미 연결되어 있습니다.", status_code=409)
    try:
        async with db.begin_nested():
            if user is None:
                user = User(email=email, status=UserStatus.USER_INFO_PENDING, verified_at=datetime.utcnow())
                setattr(user, account_id_field, account_id)
                db.add(user)
            else:
                setattr(user, account_id_field, account_id)
                if user.status == UserStatus.EMAIL_PENDING:
                    user.status = UserStatus.USER_INFO_PENDING
                    user.verified_at = datetime.utcnow()
                    user.verification_code = None
                    user.verification_expires_at = None
            await db.flush()
        return user, not bool(matches)
    except IntegrityError as exc:
        # Unrelated DB failures remain failures. Recover only a unique identity race.
        if not is_active_identity_conflict(exc):
            raise
        winner = await load()
        if winner is not None:
            validate(winner)
            return winner, False
        raise OAuthProviderError(
            prefix + "_EMAIL_ACCOUNT_CONFLICT", "이미 사용 중인 이메일 계정이 있습니다. 다시 확인해주세요.", status_code=409
        ) from None
