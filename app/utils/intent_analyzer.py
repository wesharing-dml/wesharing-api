from typing import Dict, Any
import traceback

from fastapi import HTTPException
import httpx
import logging

from ..config.base_config import config

logger = logging.getLogger(__name__)


async def analyze_intent_and_response(message: str, session_id: str, session_data: Dict[str, Any] = {}) -> Dict[str, Any]:
    """사용자 메시지 의도 분석 및 응답"""
    async with httpx.AsyncClient() as client:
        try:
            logger.info(f"will be send to {config.SLM_SERVICE_URL}/llm/chat session_id: {session_id}, session_data : {session_data}")
            response = await client.post(
                f"{config.SLM_SERVICE_URL}/llm/chat",
                json={
                    "message": message,
                    "session_id": session_id,
                    "session_data": session_data,
                    "did_context": session_data and session_data.get("did_context", None),
                },
                timeout=config.SLM_SERVICE_TIMEOUT_SEC,
            )
            logger.info(response)

            intent_res = response.json()
        except httpx.TimeoutException as e:
            logger.error(f"Timeout error for request to {config.SLM_SERVICE_URL}/llm/chat")
            logger.error("Request data: {'message': message, 'session_id': session_id}")
            logger.error(f"Timeout details: {e}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=504, detail="LLM service timeout")
        except httpx.ConnectError as e:
            logger.error(f"Connection error to {config.SLM_SERVICE_URL}/llm/chat")
            logger.error(f"Connection details: {e}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=503, detail="LLM service unavailable")
        except httpx.HTTPStatusError as e:
            logger.error(f"HTTP status error: {e.response.status_code} for {e.request.url}")
            logger.error("Request data: {'message': message, 'session_id': session_id}")
            logger.error(f"Response content: {e.response.text}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=e.response.status_code, detail=f"LLM service error: {e.response.text}")
        except httpx.RequestError as e:
            logger.error(f"Request error to {e.request.url if e.request else 'unknown URL'}")
            logger.error(f"Request details: {e}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=502, detail="LLM service request failed")
        except httpx.HTTPError as e:
            logger.error(f"General HTTP error: {e}")
            logger.error(f"Request URL: {config.SLM_SERVICE_URL}/llm/chat")
            logger.error("Request data: {'message': message, 'session_id': session_id}")
            logger.error(f"Traceback: {traceback.format_exc()}")
            raise HTTPException(status_code=500, detail="LLM service error")
        return intent_res
