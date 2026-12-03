from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, Boolean, DECIMAL, DateTime, func, Text
from sqlalchemy.orm import relationship, mapped_column, Mapped
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel
from datetime import datetime


class Deliberation(BaseModel):
    """집단 숙의 세션 테이블 모델"""

    __tablename__ = "deliberations"

    booking_id: Mapped[int] = mapped_column(Integer, ForeignKey("bookings.id"), nullable=False, comment="예약 ID")
    space_id: Mapped[int] = mapped_column(Integer, ForeignKey("spaces.id"), nullable=False, comment="공간 ID")

    # 세션 정보
    session_type: Mapped[str] = mapped_column(String(50), nullable=False, default="PEER_GROUP", comment="숙의 유형")
    participant_ids: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="참여자 ID 목록")
    facilitator_agent: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="진행 에이전트")
    required_consensus_level: Mapped[float] = mapped_column(DECIMAL(3, 2), default=0.7, comment="필요 합의 수준")
    initial_peer_group_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="LLM이 생성한 초기 피어그룹용 메시지")

    # 진행 상태
    current_stage: Mapped[str] = mapped_column(String(50), nullable=False, default="SETUP", comment="현재 진행 단계")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, comment="시작 시각")
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="마감일")
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="완료 시각")

    # 결과 데이터
    excitement_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="긍정적 피드백")
    concerns_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="우려사항")
    suggestions_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="해결 제안")
    pattern_analysis: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="패턴 분석 결과")

    # 갈등 정보
    conflict_type: Mapped[str] = mapped_column(String(20), default="NONE", comment="갈등 유형")
    conflict_resolution_method: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="갈등 해결 방법")

    # 최종 결과
    consensus_reached: Mapped[bool] = mapped_column(Boolean, default=False, comment="합의 도달 여부")
    final_recommendation: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="최종 권고사항")
    synthesis_proposals: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="LLM 종합 제안들")
    selected_proposal_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="선택된 제안 ID")
    process_quality_score: Mapped[Optional[float]] = mapped_column(DECIMAL(3, 2), nullable=True, comment="프로세스 품질 점수")

    # Proposal 관련 (제안_합의_flow용)
    proposal_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="제안서 ID (P-001)")
    proposal_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="제안 유형 (CIVIC_SEED, EVENT)")
    proposal_status: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="제안 상태 (DRAFT, COMMUNITY_SUPPORTED)")
    proposal_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="제안서 데이터")

    # Civic Seed 관련
    civic_seed_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="시빅시드 ID (CS-001)")
    civic_seed_category: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="시빅시드 카테고리")

    # Imagination Session 관련 (제안_합의_flow용)
    imagination_session_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="상상 세션 ID (IS-001)")
    vision_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="비전 데이터")
    commitment_data: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="약속 데이터")

    # Community Matching 관련
    possibility_group_id: Mapped[Optional[str]] = mapped_column(String(50), nullable=True, comment="가능성 그룹 ID (PG-001)")
    community_feedback: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="커뮤니티 피드백")

    # 메타데이터
    stage_transitions: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="단계별 전환 기록")
    ml_decisions: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="ML 결정사항")

    # 관계 설정
    # booking relationship은 relationships.py에서 설정
    # opinions relationship은 relationships.py에서 설정
    # booking_logs relationship은 relationships.py에서 설정
