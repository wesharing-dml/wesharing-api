from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Text, Boolean, DECIMAL
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
import app.models.peer_group_members  # noqa: F401


class PeerGroup(BaseModel):
    """피어 그룹 테이블 모델"""

    __tablename__ = "peer_groups"

    space_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("spaces.id"),
        nullable=True,
        comment="피어그룹의 기반/대표 공간 ID(옵션). 사용 범위를 이 공간으로 제한하는 의미는 아님",
    )
    created_by_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, comment="피어그룹 생성자 user id")

    # 그룹 정보
    group_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="그룹 이름")
    group_type: Mapped[str] = mapped_column(String(50), nullable=False, default="SPACE_STEWARD", comment="그룹 유형")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="그룹 설명")
    tags: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True, comment="피어그룹 태그 목록")
    address: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="피어그룹 주소")

    # 멤버십
    member_ids: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="멤버 ID 목록")
    max_members: Mapped[int] = mapped_column(Integer, default=10, comment="최대 멤버 수")
    current_member_count: Mapped[int] = mapped_column(Integer, default=0, comment="현재 멤버 수")

    # 권한
    can_approve_bookings: Mapped[bool] = mapped_column(Boolean, default=True, comment="예약 승인 권한")
    can_modify_rules: Mapped[bool] = mapped_column(Boolean, default=False, comment="규칙 수정 권한")
    can_access_analytics: Mapped[bool] = mapped_column(Boolean, default=False, comment="분석 접근 권한")

    # 활동
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="ACTIVE", comment="그룹 상태")

    # 성과
    total_deliberations: Mapped[int] = mapped_column(Integer, default=0, comment="총 숙의 수")
    successful_resolutions: Mapped[int] = mapped_column(Integer, default=0, comment="성공적 해결 수")
    average_response_time_hours: Mapped[Optional[float]] = mapped_column(DECIMAL(5, 2), nullable=True, comment="평균 응답 시간")

    # 설정
    notification_preferences: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="알림 설정")

    # 관계 설정
    # opinions relationship은 relationships.py에서 설정
    members = relationship("PeerGroupMember", back_populates="peer_group")
