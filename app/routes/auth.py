from fastapi import HTTPException, Header
from typing import Optional
import logging

from ..schemas.chats import DIDVerificationResponse
from ..services.did_auth_service import verify_did_token_with_authledger

logger = logging.getLogger(__name__)


async def verify_did_token(
    did_token: Optional[str] = Header(None),
) -> DIDVerificationResponse:
    """DID 토큰 검증"""
    did_data = await verify_did_token_with_authledger(did_token)
    if did_token and not did_data.verified:
        logger.warning("DID 검증 실패")
        raise HTTPException(status_code=401, detail="DID 인증 실패")
    return did_data
