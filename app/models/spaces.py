from sqlalchemy import Boolean, String, Integer, Float, Index, Date, Text, DateTime
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from typing import Optional, Dict, Any, TYPE_CHECKING
from datetime import date, datetime

from app.models import BaseModel

# relationship에서 참조하는 모델들을 import하여 SQLAlchemy가 찾을 수 있도록 함
if TYPE_CHECKING:
    pass
else:
    # 런타임에는 모듈만 import하여 모델을 등록
    import app.models.characteristics  # noqa: F401
    import app.models.temporal_patterns  # noqa: F401
    import app.models.outcome_affordances  # noqa: F401
    import app.models.governance_modes  # noqa: F401
    import app.models.norms  # noqa: F401
    import app.models.space_images  # noqa: F401
    import app.models.space_rule_sets  # noqa: F401
    import app.models.space_rule_set_histories  # noqa: F401


class Space(BaseModel):
    __tablename__ = "spaces"
    __table_args__ = (
        # pg_trgm GIN 인덱스 - ILIKE '%텍스트%' 검색 최적화 (단일 q OR 검색용)
        Index("idx_spaces_name_trgm", "name", postgresql_using="gin", postgresql_ops={"name": "gin_trgm_ops"}),
        Index("idx_spaces_address_trgm", "address", postgresql_using="gin", postgresql_ops={"address": "gin_trgm_ops"}),
        Index("idx_spaces_space_type_trgm", "space_type", postgresql_using="gin", postgresql_ops={"space_type": "gin_trgm_ops"}),
        Index("idx_spaces_space_type_desc_trgm", "space_type_description", postgresql_using="gin", postgresql_ops={"space_type_description": "gin_trgm_ops"}),
        Index("idx_spaces_memory_narrative_trgm", "memory_narrative", postgresql_using="gin", postgresql_ops={"memory_narrative": "gin_trgm_ops"}),
        Index("idx_spaces_zip_code_trgm", "zip_code", postgresql_using="gin", postgresql_ops={"zip_code": "gin_trgm_ops"}),
        Index("idx_spaces_address_detail_trgm", "address_detail", postgresql_using="gin", postgresql_ops={"address_detail": "gin_trgm_ops"}),
        # 일반 B-tree 인덱스
        Index("idx_spaces_space_type", "space_type"),
        Index("idx_spaces_owner_id", "owner_id"),
        Index("idx_spaces_status", "status"),
        Index("idx_spaces_access_type", "access_type"),
        Index("idx_spaces_rating", "rating"),
        Index("idx_spaces_max_capacity", "max_capacity"),
        Index("idx_spaces_apind_sync_status", "apind_sync_status"),
        Index("idx_spaces_apind_last_attempt_at", "apind_last_attempt_at"),
        Index("idx_spaces_created_at", "created_at"),
        # 복합 인덱스
        Index("idx_spaces_type_status", "space_type", "status"),
        Index("idx_spaces_type_capacity", "space_type", "max_capacity"),
    )

    space_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)  # 외부 API 요청 시 사용하는 공간 식별자
    name: Mapped[str] = mapped_column(String, nullable=False)
    space_type: Mapped[str] = mapped_column(String, nullable=False)  # 공간 유형(실내, 야외, 옥상·발코니, Meanwhile)
    space_type_description: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 공간 유형 설명 (커뮤니티 정원 등)
    owner_type: Mapped[str] = mapped_column(String, nullable=True, index=True)  # 소유 구분(공공, 민간, 공동소유, 불명확)
    address: Mapped[str] = mapped_column(String, nullable=False)
    zip_code: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 우편번호
    address_detail: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # 상세 주소 (동, 호 등)
    coordinate: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)  # {"lat": float, "lng": float}
    owner_id: Mapped[str] = mapped_column(String, nullable=False)

    access_type: Mapped[str] = mapped_column(String, nullable=True)  # open/request-only/gated
    min_capacity: Mapped[int] = mapped_column(Integer, nullable=True)
    max_capacity: Mapped[int] = mapped_column(Integer, nullable=True)
    area_size: Mapped[float] = mapped_column(Float, nullable=True)
    land_use_type: Mapped[str] = mapped_column(String, nullable=True)  # COMMERCIAL / MIXED / RESIDENTIAL_SENSITIVE (상권/주거/민감지역)
    neighbor_sensitivity: Mapped[str] = mapped_column(String, nullable=True)  # LOW/MEDIUM/HIGH (주변 민감도: 인근 주거·학교 등)
    safety_equipment_level: Mapped[str] = mapped_column(String, nullable=True)  # FULL / BASIC / LOW (소화기·비상구·CCTV 등 유무)
    safety_equipment_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 폼 슬라이더 1-10
    building_condition: Mapped[str] = mapped_column(String, nullable=True)  # NEW / NORMAL / OLD (시설 노후 정도)
    building_condition_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 폼 슬라이더 1-10
    fire_ventilation_level: Mapped[str] = mapped_column(String, nullable=True)  # GOOD / NORMAL / RISK (화재/환기 상태)
    fire_ventilation_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # 폼 슬라이더 1-10
    governance_mode: Mapped[str] = mapped_column(String, nullable=True)  # CARETAKER / ROTATING/ PEER / NONE (운영 방식 (상시관리/자원봉사/무인 등)
    complaint_count_in_12m: Mapped[int] = mapped_column(Integer, nullable=True)  # 최근 1년 민원 횟수( 0, 1–2, ≥3)
    incident_count_in_12m: Mapped[int] = mapped_column(Integer, nullable=True)  # 최근 1년 사고/사건 건수 ( 0, 1–2, ≥3)
    space_infos: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)  # 기타 추가 정보들

    amenities: Mapped[dict] = mapped_column(JSONB)  # List[str] 또는 기타 편의시설
    basic_amenities_quantity: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB, nullable=True)  # {"table": 3, "chair": 12, "restroom": 1, "sofa": 0}
    accessibility: Mapped[dict] = mapped_column(JSONB)  # List[str] 휠체어 접근 가능, 엘리베이터 있음 등
    sensors: Mapped[dict] = mapped_column(JSONB)  # Dict[str, bool]
    access_frequency: Mapped[str] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    apind_sync_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="SKIPPED",
        server_default="SKIPPED",
        comment="APind 동기화 상태: SKIPPED | PENDING | RETRYING | SYNCED | FAILED",
    )
    apind_last_operation: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
        comment="마지막 APind 동기화 작업: create | update | delete",
    )
    apind_retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="APind 동기화 재시도 횟수",
    )
    apind_last_attempt_at: Mapped[Optional[DateTime]] = mapped_column(
        DateTime,
        nullable=True,
        comment="마지막 APind 동기화 시도 시각",
    )
    apind_last_success_at: Mapped[Optional[DateTime]] = mapped_column(
        DateTime,
        nullable=True,
        comment="마지막 APind 동기화 성공 시각",
    )
    apind_last_error: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="마지막 APind 동기화 실패 사유",
    )
    is_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        index=True,
        comment="공간 진위 검증 완료 여부",
    )
    verification_status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="UNVERIFIED",
        server_default="UNVERIFIED",
        index=True,
        comment="공간 검증 상태: UNVERIFIED | REQUESTED | IN_REVIEW | APPROVED | REJECTED | EXPIRED | NEEDS_REVERIFICATION",
    )
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="공간 검증 승인 시각")
    last_verification_request_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="최근 공간 검증 요청 ID")

    opening_hours: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB, nullable=True
    )  #  {"notes": null, "friday": "06:00–18:00", "monday": "06:00–18:00", "sunday": "06:00–18:00", "tuesday": "06:00–18:00", "holidays": "closed", "saturday": "06:00–18:00", "thursday": "06:00–18:00", "wednesday": "06:00–18:00"}
    # 운영 기간 (스텝2): 상시 / 특정 기간
    operation_period_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # ALWAYS, SPECIFIC
    operation_start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    operation_end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Seoul", server_default="Asia/Seoul",
        comment="IANA timezone. Existing spaces default to Asia/Seoul.",
    )
    weekly_operating_schedule: Mapped[Optional[Dict[str, Any]]] = mapped_column(
        JSONB, nullable=True,
        comment="New booking schedule. NULL means use legacy opening_hours for availability.",
    )
    # 입장 방법 (스텝2): 자유출입 / 별도 출입 공지
    entry_method: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # FREE_ENTRY, SEPARATE_NOTICE
    entry_notice: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # 별도 출입 공지 내용
    entry_notice_start_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    entry_notice_end_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    # 운영 승인 방법 (스텝2): 바로 진행 가능 / 조건부 확인 필요 / 숙의 필수
    approval_method: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # IMMEDIATE, CONDITIONAL_CHECK, DELIBERATION_REQUIRED
    approval_conditions_keywords: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # 특정 조건 키워드
    fee_policy: Mapped[str] = mapped_column(String, nullable=True)  # 요금 정책(유료, 무료, 기부)
    fee_duration: Mapped[int] = mapped_column(Integer, nullable=True)  # 요금 단위(1,2,3,4)
    fee_time_unit: Mapped[str] = mapped_column(String, nullable=True)  # 요금 단위명(hours, mins, days)
    fee_amount: Mapped[int] = mapped_column(Integer, nullable=True)  # 요금가 (100, 2000)
    fee_amount_unit: Mapped[str] = mapped_column(String, nullable=True, default="KRW", server_default="KRW")  # 요금 통화 단위
    booking_policy: Mapped[dict] = mapped_column(JSONB, nullable=True)  # 예약 정책

    max_mins_per_use: Mapped[int] = mapped_column(Integer, nullable=True)
    min_mins_per_use: Mapped[int] = mapped_column(Integer, nullable=True)

    rating: Mapped[float] = mapped_column(Float, nullable=False)
    memory_narrative: Mapped[str] = mapped_column(String, nullable=True)
    floor_info: Mapped[str] = mapped_column(String, nullable=True)

    space_characteristics = relationship("SpaceCharacteristic", back_populates="space")
    space_temporal_patterns = relationship("SpaceTemporalPattern", back_populates="space")
    space_outcome_affordances = relationship("SpaceOutcomeAffordance", back_populates="space")
    space_governance_modes = relationship("SpaceGovernanceMode", back_populates="space")
    space_norms = relationship("SpaceNorm", back_populates="space")
    space_images = relationship("SpaceImage", back_populates="space", order_by="SpaceImage.sort")
    space_rule_sets = relationship("SpaceRuleSet", back_populates="space")
    calendar_entries = relationship("SpaceCalendarEntry", back_populates="space", cascade="all, delete-orphan")

    @property
    def characteristics(self) -> list[str]:
        """하위 호환성을 위한 characteristics 속성"""
        return [sc.characteristic.content for sc in self.space_characteristics if sc.characteristic.is_active]

    @property
    def characteristics_detailed(self) -> list[dict]:
        """상세한 characteristics 정보"""
        return [
            {
                "id": sc.characteristic.id,
                "category": sc.characteristic.category,
                "content": sc.characteristic.content,
            }
            for sc in self.space_characteristics
            if sc.characteristic.is_active
        ]

    @property
    def temporal_patterns(self) -> list[str]:
        """temporal pattern 속성"""
        return [stp.temporal_pattern.content for stp in self.space_temporal_patterns if stp.temporal_pattern.is_active]

    @property
    def temporal_patterns_detailed(self) -> list[dict]:
        """상세한 temporal patterns 정보"""
        return [
            {
                "id": stp.temporal_pattern.id,
                "content": stp.temporal_pattern.content,
                "description": stp.temporal_pattern.description,
            }
            for stp in self.space_temporal_patterns
            if stp.temporal_pattern.is_active
        ]

    @property
    def outcome_affordances(self) -> list[str]:
        """outcome affordance 속성"""
        return [soa.outcome_affordance.content for soa in self.space_outcome_affordances if soa.outcome_affordance.is_active]

    @property
    def outcome_affordances_detailed(self) -> list[dict]:
        """상세한 outcome affordances 정보"""
        return [
            {
                "id": soa.outcome_affordance.id,
                "content": soa.outcome_affordance.content,
                "description": soa.outcome_affordance.description,
            }
            for soa in self.space_outcome_affordances
            if soa.outcome_affordance.is_active
        ]

    @property
    def governance_modes(self) -> list[str]:
        """governance mode 속성"""
        return [sgm.governance_mode.mode.value for sgm in self.space_governance_modes if sgm.governance_mode.is_active]

    @property
    def governance_modes_detailed(self) -> list[dict]:
        """상세한 governance modes 정보"""
        return [
            {
                "id": sgm.governance_mode.id,
                "mode": sgm.governance_mode.mode.value,
                "description": sgm.governance_mode.description,
            }
            for sgm in self.space_governance_modes
            if sgm.governance_mode.is_active
        ]

    @property
    def norms(self) -> list[str]:
        """norm 속성"""
        return [sn.norm.content for sn in self.space_norms if sn.norm.is_active]

    @property
    def opening_hours_summary(self) -> str:
        """opening_hours를 사람이 읽기 쉬운 문자열로 변환"""
        if not self.opening_hours or not isinstance(self.opening_hours, dict):
            return "운영시간 정보 없음"

        try:
            days_kr = {
                "monday": "월",
                "tuesday": "화",
                "wednesday": "수",
                "thursday": "목",
                "friday": "금",
                "saturday": "토",
                "sunday": "일"
            }

            # 요일별 시간 정보 수집
            schedule = {}
            for day_en, day_kr in days_kr.items():
                time = self.opening_hours.get(day_en)
                if time:
                    if time.lower() == "closed":
                        continue
                    if time not in schedule:
                        schedule[time] = []
                    schedule[time].append(day_kr)

            # 결과 문자열 생성
            if not schedule:
                holidays = self.opening_hours.get("holidays", "")
                result = f"휴무 ({holidays})" if holidays else "휴무"
            else:
                parts = []
                for time, days in schedule.items():
                    if len(days) >= 5:  # 5일 이상이면 간략하게
                        if len(days) == 7:
                            parts.append(f"매일 {time}")
                        elif days == ["월", "화", "수", "목", "금"]:
                            parts.append(f"평일 {time}")
                        else:
                            parts.append(f"{'-'.join([days[0], days[-1]])} {time}")
                    else:
                        parts.append(f"{','.join(days)} {time}")

                result = ", ".join(parts)

                # 공휴일 정보 추가
                holidays = self.opening_hours.get("holidays")
                if holidays and holidays.lower() != "same":
                    result += f" (공휴일: {holidays})"

            # notes가 있으면 summary 뒤에 추가
            notes = self.opening_hours.get("notes")
            if notes:
                result += f", {notes}"

            return result
        except Exception:
            return str(self.opening_hours)

    @property
    def operation_period_label(self) -> Optional[str]:
        """운영 기간을 FE가 그대로 표시할 수 있는 문자열로 변환."""
        period_type = (self.operation_period_type or "").strip().upper()
        if period_type in {"ALWAYS", "상시"}:
            return "상시"
        if self.operation_start_date and self.operation_end_date:
            return f"{self.operation_start_date.isoformat()} ~ {self.operation_end_date.isoformat()}"
        if period_type in {"SPECIFIC", "특정기간", "특정 기간"}:
            return "특정 기간"
        return None

    @property
    def operation_period_display(self) -> Optional[str]:
        """operation_period_label과 동일한 표시용 alias."""
        return self.operation_period_label

    @property
    def fee_type(self) -> Optional[str]:
        """폼 응답에서 요청 필드명과 맞추기 위한 별칭"""
        return self.fee_policy

    def _space_info_value(self, key: str) -> Optional[Dict[str, Any]]:
        if not isinstance(self.space_infos, dict):
            return None
        value = self.space_infos.get(key)
        return value if isinstance(value, dict) else value

    @property
    def operation_schedule(self) -> Optional[Dict[str, Any]]:
        return self._space_info_value("operation_schedule")

    @property
    def safety_info(self) -> Optional[Dict[str, Any]]:
        return self._space_info_value("safety_info")

    @property
    def noise_settings(self) -> Optional[Dict[str, Any]]:
        return self._space_info_value("noise_settings")

    @property
    def management_settings(self) -> Optional[Dict[str, Any]]:
        return self._space_info_value("management_settings")

    @property
    def pricing_settings(self) -> Optional[Dict[str, Any]]:
        return self._space_info_value("pricing_settings")

    @property
    def norms_detailed(self) -> list[dict]:
        """상세한 norms 정보"""
        return [
            {
                "id": sn.norm.id,
                "content": sn.norm.content,
                "description": sn.norm.description,
            }
            for sn in self.space_norms
            if sn.norm.is_active
        ]
