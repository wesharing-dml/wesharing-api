"""
Payment 서비스

MCP가 create_payment tool로 계산 후 DB에 직접 저장합니다.
API는 조회 및 내역 분해 기능만 제공합니다.

아키텍처:
Client → API → LLM → MCP (create_payment tool + DB 직접 저장) → LLM → API → Client
"""

from typing import Optional, List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.payments import Payment
import logging

logger = logging.getLogger(__name__)


async def get_payment_by_id(db: AsyncSession, payment_id: int) -> Optional[Payment]:
    """
    Payment ID로 조회

    Args:
        db: 데이터베이스 세션
        payment_id: Payment ID

    Returns:
        Payment 객체 또는 None
    """
    stmt = select(Payment).where(Payment.id == payment_id, Payment.deleted_at.is_(None))
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_payments_by_booking_id(db: AsyncSession, booking_id: int) -> List[Payment]:
    """
    Booking ID로 Payment 목록 조회 (여러 결제가 있을 수 있음)

    Args:
        db: 데이터베이스 세션
        booking_id: 예약 ID

    Returns:
        Payment 객체 리스트
    """
    stmt = select(Payment).where(Payment.booking_id == booking_id, Payment.deleted_at.is_(None)).order_by(Payment.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


def get_payment_breakdown(payment: Payment) -> dict:
    """
    결제 내역 상세 분해

    Args:
        payment: Payment 객체

    Returns:
        결제 내역 상세 정보
    """
    return {
        "base_amount": float(payment.base_amount),
        "level_discount": {
            "level": payment.user_level,
            "rate": float(payment.level_discount_rate),
            "amount": -float(payment.level_discount_amount),  # 할인은 마이너스로 표시
        },
        "platform_fee": {
            "rate": float(payment.platform_fee_rate),
            "amount": float(payment.platform_fee_amount),
        },
        "community_contribution": {
            "rate": float(payment.community_contribution_rate),
            "amount": float(payment.community_contribution_amount),
        },
        "risk_surcharge": {
            "class": payment.risk_class,
            "rate": float(payment.risk_surcharge_rate),
            "amount": float(payment.risk_surcharge_amount),
        },
        "deposit": float(payment.deposit_amount),
        "final_amount": float(payment.final_amount),
    }
