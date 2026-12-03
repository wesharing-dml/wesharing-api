from pydantic import BaseModel
from typing import Optional, List, Union
from datetime import date


class ChatMessage(BaseModel):
    message: Union[str, dict]
    message_type: Optional[str] = None
    created_at: date


class ChatRequest(BaseModel):
    message: str
    session_id: str


class SessionBase(BaseModel):
    session_id: Optional[str] = None


class SessionRequest(SessionBase):
    last_chat_id: Optional[str] = None
    did_token: Optional[str] = None


class SessionResponse(BaseModel):
    messages: Optional[List[ChatMessage]] = []
    did_session: Optional[str] = None
    session_id: str


class SessionSummary(BaseModel):
    session_id: str
    last_message: Optional[str] = None
    last_updated: date


class UserSessionListResponse(BaseModel):
    sessions: List[SessionSummary]
    total_count: int
