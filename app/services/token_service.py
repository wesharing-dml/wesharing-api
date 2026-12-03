"""
Token 자동 발급 서비스

사용자의 특정 액션 이후 자동으로 Token을 생성하고, User의 score와 level을 업데이트합니다.
"""

import math
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.models.tokens import Token
from app.models.users import User
from app.schemas.tokens import TokenType, TokenSource
import logging

logger = logging.getLogger(__name__)


# Token 발급 양 매핑
TOKEN_AMOUNT_MAP = {
    # Presence Token
    TokenSource.EVENT_CHECKIN: 1.5,
    TokenSource.EVENT_PARTICIPATION_TIME: 0,  # 플랫폼 3.0 확장 후보
    TokenSource.SPACE_VISIT: 0,  # 플랫폼 3.0 확장 후보
    TokenSource.EVENT_COMPLETION: 2.5,
    TokenSource.ON_TIME_ARRIVAL: 1,
    TokenSource.CONSECUTIVE_PARTICIPATION: 5,
    TokenSource.MONTHLY_ACTIVITY: 10,
    TokenSource.COMMUNITY_EVENT: 2,
    # Care Token
    TokenSource.POST_EVENT_CLEANING: 8,
    TokenSource.SPACE_MAINTENANCE: 10,
    TokenSource.CONFLICT_MEDIATION: 15,
    TokenSource.DETAILED_FEEDBACK: 3,
    TokenSource.POSITIVE_RATING: 5,
    TokenSource.SUCCESSFUL_GUARANTEE: 20,
    TokenSource.PEER_ENDORSEMENT_SUCCESS: 3,
    TokenSource.RULE_IMPROVEMENT: 8,
    TokenSource.NEW_MEMBER_ONBOARDING: 10,
    TokenSource.COST_SAVING_IDEA: 12,
    TokenSource.COMMUNITY_CONTENT: 5,
    TokenSource.EMERGENCY_RESPONSE: 25,
    TokenSource.ENVIRONMENTAL_ACTIVITY: 8,
}

SCORE_ELIGIBLE_TOKEN_SOURCES = {
    TokenSource.EVENT_CHECKIN,
    TokenSource.EVENT_COMPLETION,
    TokenSource.POST_EVENT_CLEANING,
    TokenSource.PEER_ENDORSEMENT_SUCCESS,
}


async def create_token(
    db: AsyncSession,
    user_id: int,
    token_type: TokenType,
    source: TokenSource,
    amount: Optional[float] = None,
    booking_id: Optional[int] = None,
    space_id: Optional[int] = None,
    approver_id: Optional[int] = None,
    approver_role: Optional[str] = None,
    evidence: Optional[dict] = None,
    token_metadata: Optional[dict] = None,
) -> Token:
    """
    Token 생성 (사용자 액션에 따라 자동 호출됨)

    Args:
        db: 데이터베이스 세션
        user_id: 토큰 수령자 ID
        token_type: 토큰 유형 (PRESENCE/CARE)
        source: 토큰 발급 출처
        amount: 토큰 양 (None이면 TOKEN_AMOUNT_MAP에서 가져옴)
        booking_id: 관련 예약 ID
        space_id: 관련 공간 ID
        approver_id: 승인자 ID (Care Token의 경우)
        approver_role: 승인자 역할
        evidence: 증빙 자료
        token_metadata: 기타 메타데이터

    Returns:
        생성된 Token 객체
    """
    # amount가 None이면 TOKEN_AMOUNT_MAP에서 가져옴
    if amount is None:
        amount = TOKEN_AMOUNT_MAP.get(source, 0)

    # Token 생성
    token = Token(
        user_id=user_id,
        token_type=token_type,
        source=source,
        amount=amount,
        booking_id=booking_id,
        space_id=space_id,
        approver_id=approver_id,
        approver_role=approver_role,
        evidence=evidence,
        token_metadata=token_metadata,
    )

    db.add(token)
    await db.commit()
    await db.refresh(token)

    logger.info(f"Token created: user_id={user_id}, type={token_type}, source={source}, amount={amount}")

    # User의 score와 level 업데이트
    await update_user_score_and_level(db, user_id)

    return token


async def calculate_user_score(db: AsyncSession, user_id: int) -> float:
    """
    사용자의 Score 계산
    정책 2.0 기준으로 Token.amount 자체를 Score 기여값으로 저장하며,
    Score = -10 + Presence Token 총합 + Care Token 총합 입니다.

    Args:
        db: 데이터베이스 세션
        user_id: 사용자 ID

    Returns:
        계산된 Score
    """
    # 정책 2.0 Score 반영 대상 Presence Token 총합
    presence_stmt = select(func.sum(Token.amount)).where(
        Token.user_id == user_id,
        Token.token_type == TokenType.PRESENCE,
        Token.source.in_(SCORE_ELIGIBLE_TOKEN_SOURCES),
    )
    presence_result = await db.execute(presence_stmt)
    total_presence = presence_result.scalar() or 0

    # 정책 2.0 Score 반영 대상 Care Token 총합
    care_stmt = select(func.sum(Token.amount)).where(
        Token.user_id == user_id,
        Token.token_type == TokenType.CARE,
        Token.source.in_(SCORE_ELIGIBLE_TOKEN_SOURCES),
    )
    care_result = await db.execute(care_stmt)
    total_care = care_result.scalar() or 0

    return -10.0 + float(total_presence) + float(total_care)


def calculate_level_from_score(score: float) -> int:
    """
    Score에 따른 Level 계산

    Level 1: Newcomer (Score -10 ~ 39)
    Level 2: Active Member (Score 40 ~ 69)
    Level 3: Community Pillar (Score 70+)

    Args:
        score: 사용자 Score

    Returns:
        Level (1, 2, 3)
    """
    if score < 40:
        return 1
    elif score < 70:
        return 2
    else:
        return 3


def get_level_name(level: int) -> str:
    """Level에 따른 이름 반환"""
    level_names = {1: "Newcomer", 2: "Active Member", 3: "Community Pillar"}
    return level_names.get(level, "Newcomer")


def next_level_remaining_points(score: float, level: int | None = None) -> int:
    """정책 2.0 레벨 경계 기준 다음 레벨까지 남은 점수."""
    current_level = level if level is not None else calculate_level_from_score(score)
    if current_level <= 1:
        return max(0, int(math.ceil(40 - score)))
    if current_level == 2:
        return max(0, int(math.ceil(70 - score)))
    return 0


async def update_user_score_and_level(db: AsyncSession, user_id: int) -> None:
    """
    사용자의 Score와 Level을 재계산하여 업데이트

    Args:
        db: 데이터베이스 세션
        user_id: 사용자 ID
    """
    # Score 계산
    score = await calculate_user_score(db, user_id)

    # Level 계산
    level = calculate_level_from_score(score)

    # User 업데이트
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if user:
        user.score = score
        user.level = level
        await db.commit()
        logger.info(f"User score and level updated: user_id={user_id}, score={score}, level={level}")


async def get_user_token_summary(db: AsyncSession, user_id: int) -> dict:
    """
    사용자의 Token 요약 정보 조회

    Args:
        db: 데이터베이스 세션
        user_id: 사용자 ID

    Returns:
        Token 요약 정보
    """
    # Presence Token 총합
    presence_stmt = select(func.sum(Token.amount)).where(Token.user_id == user_id, Token.token_type == TokenType.PRESENCE)
    presence_result = await db.execute(presence_stmt)
    total_presence = float(presence_result.scalar() or 0)

    # Care Token 총합
    care_stmt = select(func.sum(Token.amount)).where(Token.user_id == user_id, Token.token_type == TokenType.CARE)
    care_result = await db.execute(care_stmt)
    total_care = float(care_result.scalar() or 0)

    # Score 계산
    score = await calculate_user_score(db, user_id)

    # Level 계산
    level = calculate_level_from_score(score)

    return {
        "user_id": user_id,
        "total_presence_tokens": total_presence,
        "total_care_tokens": total_care,
        "score": score,
        "level": level,
        "level_name": get_level_name(level),
        "next_level_remaining_points": next_level_remaining_points(score, level),
    }
