"""
커뮤니티풀(Community Pool) 모델
공간 공유 플랫폼의 커뮤니티 기반 공간 관리를 위한 데이터 모델
"""

from datetime import datetime
from typing import Optional, List
from sqlalchemy import String, Integer, Float, Boolean, DateTime, Text, ForeignKey, Enum as SQLEnum
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import ARRAY

from app.models import BaseModel
from app.schemas.community_pools import PoolType, MembershipType, PoolStatus, GovernanceModel


class PoolUser(BaseModel):
    """커뮤니티풀과 사용자의 연결 테이블 (멤버십)"""

    __tablename__ = "pool_users"

    pool_id: Mapped[int] = mapped_column(Integer, ForeignKey("community_pools.id"), nullable=False, index=True, comment="커뮤니티풀 ID")
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="사용자 ID")
    membership_type: Mapped[MembershipType] = mapped_column(
        SQLEnum(MembershipType, name="membership_type"), default=MembershipType.CASUAL, comment="멤버십 유형"
    )
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, comment="가입 시각")
    contribution_score: Mapped[float] = mapped_column(Float, default=0.0, comment="기여도 점수")
    roles: Mapped[Optional[List[str]]] = mapped_column(ARRAY(String), nullable=True, comment="역할 (organizer, moderator, treasurer 등)")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, comment="활성 상태")

    # 관계
    pool = relationship("CommunityPool", back_populates="pool_users")
    user = relationship("User", back_populates="pool_users")

    def __repr__(self):
        return f"<PoolUser(pool_id={self.pool_id}, user_id={self.user_id}, type={self.membership_type})>"


class CommunityPool(BaseModel):
    """
    커뮤니티풀 메인 모델
    공간을 공유하고 관리하는 커뮤니티 단위
    """

    __tablename__ = "community_pools"

    # 기본 정보
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True, comment="커뮤니티풀 이름")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="설명")
    pool_type: Mapped[PoolType] = mapped_column(SQLEnum(PoolType, name="pool_type"), nullable=False, index=True, comment="풀 유형")
    status: Mapped[PoolStatus] = mapped_column(SQLEnum(PoolStatus, name="pool_status"), default=PoolStatus.FORMING, index=True, comment="상태")

    # 위치 정보
    primary_location: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="주 활동 지역")
    service_areas: Mapped[Optional[List[str]]] = mapped_column(ARRAY(String), nullable=True, comment="서비스 지역 목록")
    coordinate: Mapped[Optional[List[float]]] = mapped_column(ARRAY(Float), nullable=True, comment="좌표 [위도, 경도]")

    # 규모 정보
    max_members: Mapped[int] = mapped_column(Integer, default=100, comment="최대 멤버 수")
    current_member_count: Mapped[int] = mapped_column(Integer, default=0, comment="현재 멤버 수")
    min_active_members: Mapped[int] = mapped_column(Integer, default=3, comment="최소 활성 멤버 수")

    # 거버넌스
    governance_model: Mapped[GovernanceModel] = mapped_column(
        SQLEnum(GovernanceModel, name="governance_model"), default=GovernanceModel.DEMOCRATIC, comment="거버넌스 모델"
    )

    # 재정 정보
    current_balance: Mapped[float] = mapped_column(Float, default=0.0, comment="재무 잔고")
    monthly_budget: Mapped[Optional[float]] = mapped_column(Float, nullable=True, comment="월 예산")
    fee_collection_method: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="수금 방법")

    # 활동 메트릭
    total_bookings: Mapped[int] = mapped_column(Integer, default=0, comment="총 예약 수")
    total_events: Mapped[int] = mapped_column(Integer, default=0, comment="총 이벤트 수")
    activity_score: Mapped[float] = mapped_column(Float, default=0.0, comment="활동성 점수")

    # 특성 태그
    values: Mapped[Optional[List[str]]] = mapped_column(ARRAY(String), nullable=True, comment="가치관")
    interests: Mapped[Optional[List[str]]] = mapped_column(ARRAY(String), nullable=True, comment="관심사")
    characteristics: Mapped[Optional[List[str]]] = mapped_column(ARRAY(String), nullable=True, comment="특성 태그")

    # 관계
    pool_users = relationship("PoolUser", back_populates="pool")
    events = relationship("PoolEvent", back_populates="pool")
    transactions = relationship("PoolTransaction", back_populates="pool")
    talent_contributions = relationship("PoolTalentContribution", back_populates="pool")

    def __repr__(self):
        return f"<CommunityPool(id={self.id}, name='{self.name}', type={self.pool_type})>"


class PoolEvent(BaseModel):
    """
    커뮤니티풀 이벤트
    커뮤니티가 주최하는 활동, 모임, 행사
    """

    __tablename__ = "pool_events"

    pool_id: Mapped[int] = mapped_column(Integer, ForeignKey("community_pools.id"), nullable=False, index=True, comment="커뮤니티풀 ID")

    # 이벤트 기본 정보
    title: Mapped[str] = mapped_column(String(300), nullable=False, comment="이벤트 제목")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="설명")
    event_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="이벤트 유형")

    # 일정 정보
    start_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True, comment="시작 시간")
    end_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="종료 시간")
    is_recurring: Mapped[bool] = mapped_column(Boolean, default=False, comment="반복 여부")
    recurrence_rule: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, comment="반복 규칙 (RRULE 형식)")

    # 장소 정보
    space_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=True, comment="공간 ID")
    location_details: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="위치 상세")

    # 참여 정보
    max_participants: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="최대 참여자 수")
    registered_count: Mapped[int] = mapped_column(Integer, default=0, comment="등록된 참여자 수")
    attendance_count: Mapped[int] = mapped_column(Integer, default=0, comment="출석 참여자 수")
    is_members_only: Mapped[bool] = mapped_column(Boolean, default=False, comment="멤버 전용 여부")

    # 비용
    is_paid: Mapped[bool] = mapped_column(Boolean, default=False, comment="유료 여부")
    fee_amount: Mapped[float] = mapped_column(Float, default=0.0, comment="참가비")

    # 상태
    status: Mapped[str] = mapped_column(String(50), default="scheduled", comment="상태 (scheduled, ongoing, completed, cancelled)")

    # 생성자
    created_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, comment="생성자 ID")

    # 관계
    pool = relationship("CommunityPool", back_populates="events")

    def __repr__(self):
        return f"<PoolEvent(id={self.id}, title='{self.title}', pool_id={self.pool_id})>"


class PoolTransaction(BaseModel):
    """
    커뮤니티풀 재정 거래
    수입, 지출, 기부 등 재정 활동 기록
    """

    __tablename__ = "pool_transactions"

    pool_id: Mapped[int] = mapped_column(Integer, ForeignKey("community_pools.id"), nullable=False, index=True, comment="커뮤니티풀 ID")

    # 거래 정보
    transaction_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="거래 유형 (income, expense, donation, refund)")
    amount: Mapped[float] = mapped_column(Float, nullable=False, comment="금액")
    currency: Mapped[str] = mapped_column(String(10), default="KRW", comment="통화")

    # 설명
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="설명")
    category: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="카테고리")

    # 관련 정보
    related_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, comment="관련 사용자 ID")
    related_booking_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="관련 예약 ID")
    related_event_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="관련 이벤트 ID")

    # 메타데이터
    payment_method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="결제 방법")
    receipt_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="영수증 URL")

    # 시스템 필드
    transaction_date: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True, comment="거래 일시")
    recorded_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, comment="기록자 ID")

    # 관계
    pool = relationship("CommunityPool", back_populates="transactions")

    def __repr__(self):
        return f"<PoolTransaction(id={self.id}, type={self.transaction_type}, amount={self.amount})>"


class PoolTalentContribution(BaseModel):
    """
    커뮤니티풀 재능 기여
    커뮤니티풀에서 특정 재능을 가진 사용자를 Booking에 재능 기부
    """

    __tablename__ = "pool_talent_contributions"

    booking_id: Mapped[int] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=False, index=True, comment="예약 ID")
    pool_id: Mapped[int] = mapped_column(Integer, ForeignKey("community_pools.id"), nullable=False, index=True, comment="커뮤니티풀 ID")
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="기여하는 사용자 ID")
    talent_id: Mapped[int] = mapped_column(Integer, ForeignKey("talents.id"), nullable=False, index=True, comment="재능 ID")

    # 추가 정보
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="재능 기부 설명")

    # 관계
    pool = relationship("CommunityPool", back_populates="talent_contributions")
    user = relationship("User", back_populates="talent_contributions")
    # booking relationship은 relationships.py에서 설정

    def __repr__(self):
        return f"<PoolTalentContribution(id={self.id}, booking_id={self.booking_id}, user_id={self.user_id}, talent_id={self.talent_id})>"
