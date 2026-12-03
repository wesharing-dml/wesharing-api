from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ManualListItemResponse(BaseModel):
    id: int
    version: str
    memo: str
    original_filename: str
    content_type: str
    file_size: int = Field(..., ge=0)
    created_at: datetime
    updated_at: datetime


class ManualListResponse(BaseModel):
    success: bool = True
    items: list[ManualListItemResponse]
    total_count: int
