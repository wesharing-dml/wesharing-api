"""
Endorsement 서비스

MCP가 DB에 직접 Endorsement를 저장하므로,
API는 조회 및 후처리(Token 보상 지급)만 담당합니다.

아키텍처:
- DB: API(마이그레이션 담당) ↔ MCP(직접 읽기/쓰기)
- MCP가 Endorsement 생성/수정을 직접 DB에 수행
- API는 조회 + 이벤트 후처리(Token 보상)만 담당
"""

from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime

from app.models.endorsements import Endorsement
from app.schemas.endorsements import EndorsementStatus
from app.services.token_service import create_token
from app.schemas.tokens import TokenType, TokenSource
import logging

logger = logging.getLogger(__name__)


async def complete_endorsement_and_reward(
    db: AsyncSession,
    endorsement_id: int,
) -> Endorsement:
    """
    Endorsement 완료 처리 및 보상 지급

    이벤트가 종료되고 MCP에서 평가가 완료되면 호출됩니다.
    평가 결과(result_rating)는 이미 MCP가 DB에 저장했으므로,
    API는 성공 여부 판단 후 Care Token 보상만 지급합니다.

    Args:
        db: 데이터베이스 세션
        endorsement_id: Endorsement ID

    Returns:
        Endorsement 객체
    """
    stmt = select(Endorsement).where(Endorsement.id == endorsement_id)
    result = await db.execute(stmt)
    endorsement = result.scalar_one_or_none()

    if not endorsement:
        raise ValueError(f"Endorsement not found: id={endorsement_id}")

    # 이미 완료되었거나 실패한 경우
    if endorsement.status in [EndorsementStatus.COMPLETED, EndorsementStatus.FAILED]:
        logger.info(f"Endorsement already processed: id={endorsement_id}, status={endorsement.status}")
        return endorsement

    # 성공한 경우 Care Token 보상 지급
    if endorsement.status == EndorsementStatus.COMPLETED and not endorsement.reward_issued:
        await _issue_care_token_reward(db, endorsement)

    return endorsement


async def _issue_care_token_reward(db: AsyncSession, endorsement: Endorsement) -> None:
    """
    보증 성공 시 Care Token 보상 지급 (내부 함수)

    Args:
        db: 데이터베이스 세션
        endorsement: Endorsement 객체
    """
    if endorsement.reward_issued:
        logger.warning(f"Reward already issued for endorsement {endorsement.id}")
        return

    # Care Token 생성
    await create_token(
        db=db,
        user_id=endorsement.endorser_id,
        token_type=TokenType.CARE,
        source=TokenSource.SUCCESSFUL_GUARANTEE,
        amount=float(endorsement.care_token_reward),
        booking_id=endorsement.booking_id,
        token_metadata={
            "endorsement_id": endorsement.id,
            "endorsement_type": endorsement.endorsement_type.value,
            "endorsee_id": endorsement.endorsee_id,
            "result_rating": float(endorsement.result_rating) if endorsement.result_rating else None,
        },
    )

    # 보상 지급 기록
    endorsement.reward_issued = True
    endorsement.reward_issued_at = datetime.utcnow()
    await db.commit()

    logger.info(
        f"Care Token reward issued: endorsement_id={endorsement.id}, "
        f"endorser_id={endorsement.endorser_id}, amount={endorsement.care_token_reward}"
    )


async def get_user_endorsement_statistics(db: AsyncSession, user_id: int) -> dict:
    """
    사용자의 Endorsement 통계 조회

    Args:
        db: 데이터베이스 세션
        user_id: 사용자 ID

    Returns:
        통계 정보
    """
    # 제공한 보증 수
    given_stmt = select(func.count(Endorsement.id)).where(Endorsement.endorser_id == user_id)
    given_result = await db.execute(given_stmt)
    total_given = given_result.scalar() or 0

    # 받은 보증 수
    received_stmt = select(func.count(Endorsement.id)).where(Endorsement.endorsee_id == user_id)
    received_result = await db.execute(received_stmt)
    total_received = received_result.scalar() or 0

    # 획득한 총 Care Token (보상 지급된 것만)
    tokens_stmt = select(func.sum(Endorsement.care_token_reward)).where(
        Endorsement.endorser_id == user_id, Endorsement.reward_issued == True
    )
    tokens_result = await db.execute(tokens_stmt)
    total_tokens = float(tokens_result.scalar() or 0)

    return {
        "user_id": user_id,
        "total_endorsements_given": total_given,
        "total_endorsements_received": total_received,
        "total_tokens_earned": total_tokens,
    }
