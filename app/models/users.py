from typing import Optional
from sqlalchemy import Enum as SQLEnum, String, DateTime, Integer, Index, Float, text
from sqlalchemy.orm import mapped_column, Mapped, relationship

from app.models import BaseModel

from app.schemas.users import UserStatus
from datetime import datetime

# PoolUser / PoolTalentContribution 관계가 문자열로 선언되어 있어
# 매퍼 구성 전에 모델 모듈이 로드되도록 보장한다.
import app.models.community_pools  # noqa: F401
import app.models.user_profiles  # noqa: F401


class User(BaseModel):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_kakao_account_id", "kakao_account_id", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_users_naver_account_id", "naver_account_id", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_users_google_account_id", "google_account_id", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_users_apple_account_id", "apple_account_id", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ux_users_active_email", text("lower(btrim(email))"), unique=True, postgresql_where=text("deleted_at IS NULL AND email IS NOT NULL")),
        # 복합 인덱스 (로그인/회원가입 인증 쿼리 최적화)
        Index("idx_users_email_status", "email", "status"),
        Index("idx_users_email_status_verification", "email", "status", "verification_expires_at"),
        Index("idx_users_email_status_login_verification", "email", "status", "login_verification_expires_at"),
    )

    did_id: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    did_signup_vc_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="가입증명 발급 응답의 검증용 vcType")
    real_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="회원가입 시 수집한 실명")
    phone_number: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    nickname: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    region: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    affiliation: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    introduce: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    status: Mapped[UserStatus] = mapped_column(SQLEnum(UserStatus, name="user_status"), nullable=False, default=UserStatus.EMAIL_PENDING, index=True)
    score: Mapped[Optional[float]] = mapped_column(Float, default=0.0, nullable=True, comment="유저 신뢰 점수")
    level: Mapped[Optional[int]] = mapped_column(Integer, default=1, nullable=True, comment="유저 레벨")
    profile_image: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    member_type: Mapped[str] = mapped_column(String(20), default="GENERAL", server_default="GENERAL", nullable=False)

    email: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    kakao_account_id: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
        comment="카카오 로그인 사용자 고유 ID. 카카오 access token은 저장하지 않습니다.",
    )
    naver_account_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="네이버 로그인 사용자 고유 ID. 네이버 access token은 저장하지 않습니다.",
    )
    google_account_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Google 로그인 사용자 고유 ID(sub). Google access token은 저장하지 않습니다.",
    )
    apple_account_id: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        comment="Apple 로그인 사용자 고유 ID(sub). Apple identity token은 저장하지 않습니다.",
    )
    birth_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    birth_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    verification_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    verification_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)

    login_verification_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    login_verification_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)


# Define relationship after class definition
def _setup_user_talent_relationship():
    from app.models.user_talents import UserTalent

    User.talents = relationship("Talent", secondary=UserTalent.__table__, back_populates="users")


def _setup_user_profile_relationship():
    User.user_profile = relationship("UserProfile", back_populates="user", uselist=False, lazy="select")


def _setup_user_pool_relationship():
    User.pool_users = relationship("PoolUser", back_populates="user")


def _setup_user_talent_contribution_relationship():
    User.talent_contributions = relationship("PoolTalentContribution", back_populates="user")


_setup_user_talent_relationship()
_setup_user_profile_relationship()
_setup_user_pool_relationship()
_setup_user_talent_contribution_relationship()
