from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from app.config.brand import brand


class TrustReceiptItemResponse(BaseModel):
    receipt_id: str = Field(..., description="영수증 식별자. payment-{id}:receipt_type, space-{id}:receipt_type 또는 attendance-{id}:receipt_type")
    payment_id: Optional[int] = Field(None, description="결제 ID. 공간 등록 승인 문서처럼 결제와 무관한 문서는 null")
    event_id: Optional[int] = Field(None, description="이벤트 ID. 공간 등록 승인 문서처럼 이벤트와 무관한 문서는 null")
    receipt_type: str = Field(
        ...,
        description=(
            "SPACE_APPROVAL_RECEIPT | EVENT_PERMIT_RECEIPT | PARTICIPATION_CONFIRMATION_RECEIPT | "
            "PAYMENT_RESERVATION_RECEIPT | LIGHT_DELIBERATION_RESULT_RECEIPT | GENERAL_DELIBERATION_RESULT_RECEIPT | "
            "ATTENDANCE_COMPLETION_RECEIPT | SPACE_REVIEW_RECEIPT | EVENT_REVIEW_RECEIPT | EVENT_ISSUE_RECEIPT | CONTRACT_CLOSURE_RECEIPT"
        ),
    )
    title: str = Field(..., description="영수증 카드 제목. 이벤트 식별을 위해 `[이벤트명] 영수증명` 형식으로 반환됩니다.")
    subtitle: Optional[str] = Field(None, description="영수증 카드 부제목(이벤트명 등)")
    description: Optional[str] = Field(None, description="영수증 카드 설명")
    issued_at: datetime = Field(..., description="발급(생성) 시각")
    issuer_name: Optional[str] = Field(None, description="발급 주체 또는 리뷰 작성자 닉네임. 이벤트 리뷰는 해당 참여자, 공간 리뷰는 제안자입니다.")
    status: str = Field(..., description="READY | PENDING_FILE")
    status_label: Optional[str] = Field(None, description="FE 표시용 상태 문구")
    can_download: bool = Field(..., description="다운로드 가능 여부")
    file_key: Optional[str] = Field(None, description="내부 파일 key (디버깅/백워드 호환용)")
    source_key: Optional[str] = Field(None, description="생성 근거 payload key")
    space_name: Optional[str] = Field(None, description="공간명")
    activity_date: Optional[str] = Field(None, description="활동일자 YYYY-MM-DD")
    amount: Optional[float] = Field(None, description="관련 결제 금액")
    currency: Optional[str] = Field(None, description="통화 코드")


class TrustReceiptListResponse(BaseModel):
    items: List[TrustReceiptItemResponse] = Field(default_factory=list)
    total_count: int = 0
    limit: int = 20
    offset: int = 0


class TrustReceiptDownloadUrlResponse(BaseModel):
    success: bool = True
    receipt_id: str
    can_download: bool
    download_url: Optional[str] = None
    message: Optional[str] = None


class TrustReceiptPreviewRow(BaseModel):
    label: str = Field(..., description="미리보기 좌측 라벨")
    value: str = Field(..., description="미리보기 우측 값")


class TrustReceiptPreviewResponse(BaseModel):
    receipt_id: str = Field(..., description="영수증 식별자")
    receipt_type: str = Field(..., description="증명 문서 유형")
    package_no: str = Field(..., description="FE 표시용 패키지 번호. 예: WSP-20260612-0001")
    title: str = Field(..., description="화면 상단 제목/문서명")
    document_name: str = Field(..., description="문서명")
    issued_at: datetime = Field(..., description="발급 기준 시각")
    issued_at_label: str = Field(..., description="FE 표시용 발급일시. 예: 2026.06.12 10:00")
    rows: List[TrustReceiptPreviewRow] = Field(default_factory=list, description="미리보기 상세 항목")
    footer_note: str = Field(
        default_factory=lambda: f"본 문서는 {brand.NAME_KO} 서비스 기록을 기준으로 발급된 증명 문서입니다.", description="하단 안내 문구"
    )
    can_download: bool = True
