from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


SearchItemType = Literal["space", "event"]


class UnifiedSearchItem(BaseModel):
    type: SearchItemType = Field(..., description="검색 결과 유형. space=공간, event=이벤트")
    id: int = Field(..., description="type별 내부 ID. space면 spaces.id, event면 events.id")
    title: str = Field(..., description="공간명 또는 이벤트명")
    image: Optional[str] = Field(None, description="대표 이미지 URL")
    address: Optional[str] = Field(None, description="주소")
    coordinate: Optional[Dict[str, Any]] = Field(None, description="지도 표시용 좌표. {'lat': float, 'lng': float}")
    space_id: Optional[int] = Field(None, description="이벤트 결과일 때 연결된 공간 ID")
    space_name: Optional[str] = Field(None, description="이벤트 결과일 때 연결된 공간명")
    activity_date: Optional[str] = Field(None, description="이벤트 시작일")
    activity_end_date: Optional[str] = Field(None, description="이벤트 종료일")
    start_time: Optional[str] = Field(None, description="이벤트 시작 시각")
    end_time: Optional[str] = Field(None, description="이벤트 종료 시각")
    activity_start_at: Optional[datetime] = Field(None, description="이벤트 시작 시각 UTC")
    activity_end_at: Optional[datetime] = Field(None, description="이벤트 종료 시각 UTC")
    recruiting_status: Optional[str] = Field(None, description="모집/예약 가능 상태 라벨")
    distance_km: Optional[float] = Field(None, description="현재 위치 기준 거리(km)")
    category_tags: List[str] = Field(default_factory=list, description="카테고리/필터 태그")
    filter_tags: List[str] = Field(default_factory=list, description="FE 필터 칩 표시용 태그")
    created_at: Optional[datetime] = Field(None, description="등록 시각")


class UnifiedSearchResponse(BaseModel):
    query: str = Field("", description="검색어. 빈 문자열이면 기본 목록")
    type: Literal["all", "space", "event"] = Field("all", description="요청한 검색 유형")
    items: List[UnifiedSearchItem] = Field(default_factory=list)
    total_count: int = 0
    limit: int
    offset: int
