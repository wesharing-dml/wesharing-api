from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

CS_INQUIRY_TYPE_VALUES = (
    "이용문의",
    "결제문의",
    "공간문의",
    "계정문의",
    "기타문의",
)

CS_INQUIRY_STATUS_VALUES = (
    "RECEIVED",
    "IN_PROGRESS",
    "ANSWERED",
    "CLOSED",
)


class CSInquiryCategoryItem(BaseModel):
    value: Literal["이용문의", "결제문의", "공간문의", "계정문의", "기타문의"]
    label: str


class CSInquiryCategoryListResponse(BaseModel):
    success: bool = True
    items: List[CSInquiryCategoryItem]


class CSInquiryCreateRequest(BaseModel):
    inquiry_type: Literal["이용문의", "결제문의", "공간문의", "계정문의", "기타문의"] = Field(..., description="문의 유형")
    title: str = Field(..., min_length=1, max_length=200, description="문의 제목")
    content: str = Field(..., min_length=1, description="문의 내용")


class CSInquiryPatchRequest(BaseModel):
    inquiry_type: Optional[Literal["이용문의", "결제문의", "공간문의", "계정문의", "기타문의"]] = Field(None, description="문의 유형")
    title: Optional[str] = Field(None, min_length=1, max_length=200, description="문의 제목")
    content: Optional[str] = Field(None, min_length=1, description="문의 내용")
    inquiry_status: Optional[Literal["RECEIVED", "IN_PROGRESS", "ANSWERED", "CLOSED"]] = Field(None, description="문의 상태(관리자)")
    cs_reply: Optional[str] = Field(None, description="CS 답변(관리자)")


class CSInquiryItemResponse(BaseModel):
    id: int
    inquiry_type: str
    title: str
    content: str
    writer_user_id: int
    writer_nickname: Optional[str] = None
    inquiry_status: str
    cs_reply: Optional[str] = None
    replied_at: Optional[datetime] = None
    replied_by_user_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class CSInquiryCreateResponse(BaseModel):
    success: bool = True
    item: CSInquiryItemResponse


class CSInquiryDetailResponse(BaseModel):
    success: bool = True
    item: CSInquiryItemResponse


class CSInquiryListResponse(BaseModel):
    success: bool = True
    items: List[CSInquiryItemResponse]
    total_count: int
    limit: int
    offset: int
    keyword: Optional[str] = None
    inquiry_type: Optional[str] = None
    inquiry_status: Optional[str] = None


class CSInquiryDeleteResponse(BaseModel):
    success: bool = True
    inquiry_id: int

