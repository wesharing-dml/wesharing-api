from pydantic import BaseModel
from typing import Optional


class FileResponse(BaseModel):
    success: bool
    error: Optional[str] = None
    url: str


class FileRequest(BaseModel):
    file_name: str
    file_type: Optional[str] = "misc"


class FileURLRequest(BaseModel):
    key: str
