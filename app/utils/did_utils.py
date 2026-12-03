from typing import Dict, Any

from fastapi import HTTPException
import logging

from ..services.authledger_client import issue_authledger_vc

logger = logging.getLogger(__name__)


async def issue_did_identities(data: dict[str, Any]) -> Dict[str, Any]:
    status_code, did_res = await issue_authledger_vc(data)
    if status_code == -1:
        logger.error("DID 발급 요청 실패: %s", did_res)
        raise HTTPException(status_code=502, detail=did_res)
    if not (200 <= status_code < 300):
        logger.error("DID 발급 오류(status=%s): %s", status_code, did_res)
        raise HTTPException(status_code=status_code, detail=did_res)
    return did_res if isinstance(did_res, dict) else {"raw": did_res}
