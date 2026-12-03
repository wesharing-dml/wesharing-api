from pydantic import BaseModel
from typing import Optional, Dict, Any
from datetime import date


class ChatMessage(BaseModel):
    # message: Union[str, dict]
    message: dict
    message_type: Optional[str] = None
    created_at: date


class ChatResponse(BaseModel):
    intent_type: str
    message: dict
    did_session: Optional[str] = None
    session_id: str


class DIDVerificationResponse(BaseModel):
    verified: bool
    anonymous_id: str
    preferences: Dict[str, Any]
    can_register: bool = True
    bypassed: bool = False


class ChatRequest(BaseModel):
    message: str
    session_id: str
    session_data: Dict[str, Any] = None
