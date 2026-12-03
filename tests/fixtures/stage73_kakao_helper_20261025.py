# Function-only snapshot from STAGE task definition 73.
# Image sha256:b48776c9d117a44bc2e6934eacf018bafcfcc41aff51077500217069fc9e2412
# Regression fixture only; not imported by application code.
async def _find_or_create_kakao_user(session: AsyncSession, identity: KakaoOAuthIdentity) -> tuple[User, bool]:
    """Link Kakao's immutable account ID, or create the normal onboarding user."""
    kakao_user = (await session.execute(select(User).where(User.kakao_account_id == identity.account_id, User.deleted_at.is_(None)))).scalar_one_or_none()
    if kakao_user:
        if kakao_user.status == UserStatus.BLOCKED:
            raise KakaoOAuthError('KAKAO_ACCOUNT_BLOCKED', '차단된 계정은 카카오 로그인을 사용할 수 없습니다.', status_code=403)
        if (kakao_user.email or '').strip().lower() != identity.email:
            logger.warning('카카오 계정 연결 이메일 불일치 user_id=%s stored_email_domain=%s provider_email_domain=%s', kakao_user.id, (kakao_user.email or '').rpartition('@')[2], identity.email.rpartition('@')[2])
            raise KakaoOAuthError('KAKAO_ACCOUNT_EMAIL_MISMATCH', '카카오 계정이 다른 기존 사용자 정보에 연결되어 있습니다. 운영자 확인이 필요합니다.', status_code=409)
        if kakao_user.status == UserStatus.EMAIL_PENDING:
            kakao_user.status = UserStatus.USER_INFO_PENDING
            kakao_user.verified_at = datetime.utcnow()
            kakao_user.verification_code = None
            kakao_user.verification_expires_at = None
            await session.flush()
        return (kakao_user, False)
    email_users = (await session.execute(select(User).where(func.lower(User.email) == identity.email, User.deleted_at.is_(None)))).scalars().all()
    if len(email_users) > 1:
        raise KakaoOAuthError('KAKAO_EMAIL_ACCOUNT_CONFLICT', '동일 이메일의 기존 계정을 확인할 수 없어 카카오 로그인을 연결할 수 없습니다.', status_code=409)
    if email_users:
        user = email_users[0]
        if user.kakao_account_id and user.kakao_account_id != identity.account_id:
            raise KakaoOAuthError('KAKAO_ACCOUNT_CONFLICT', '이 이메일에는 다른 카카오 계정이 연결되어 있습니다.', status_code=409)
        if user.status == UserStatus.BLOCKED:
            raise KakaoOAuthError('KAKAO_ACCOUNT_BLOCKED', '차단된 계정은 카카오 로그인을 사용할 수 없습니다.', status_code=403)
        user.kakao_account_id = identity.account_id
        if user.status == UserStatus.EMAIL_PENDING:
            user.status = UserStatus.USER_INFO_PENDING
            user.verified_at = datetime.utcnow()
            user.verification_code = None
            user.verification_expires_at = None
        await session.flush()
        return (user, False)
    user = User(email=identity.email, kakao_account_id=identity.account_id, status=UserStatus.USER_INFO_PENDING, verified_at=datetime.utcnow())
    session.add(user)
    await session.flush()
    return (user, True)
