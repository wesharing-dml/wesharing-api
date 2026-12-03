from fastapi import APIRouter, HTTPException, Depends, Request
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ..schemas.chats import ChatRequest, ChatResponse
from ..models.chats import ChatMessage, Session
from ..models.spaces import Space
from ..models.users import User
from ..config.db import get_async_db
from ..utils.intent_analyzer import analyze_intent_and_response
from ..utils.file_util import S3FileUtil
from ..middlewares.auth import get_user_identifier, get_current_user

from ..utils.api_response import APIResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chats")


async def enrich_component_cards(db: AsyncSession, components):
    """
    component_type이 'space_cards'인 경우,
    data 배열의 id를 기준으로 space 정보를 조회하여 enrichment
    """
    s3_util = S3FileUtil()
    try:
        if not components or not isinstance(components, list):
            return components

        for component in components:
            if component.get("component_type") == "space_cards":
                data = component.get("data", [])
                if not isinstance(data, list):
                    continue

                # space id 목록 추출
                space_ids = [int(item["id"]) for item in data if isinstance(item, dict) and "id" in item]

                if not space_ids:
                    continue

                # space 데이터 조회 (space_images도 함께 로드)
                stmt = select(Space).where(Space.id.in_(space_ids), Space.deleted_at.is_(None)).options(selectinload(Space.space_images))
                result = await db.execute(stmt)
                spaces = result.scalars().all()

                # id를 key로 하는 dict 생성
                space_dict = {space.id: space for space in spaces}

                # data 배열 enrichment
                for item in data:
                    if isinstance(item, dict) and "id" in item:
                        space = space_dict.get(int(item["id"]))
                        if space:
                            item["space_id"] = space.space_id
                            item["name"] = space.name
                            item["address"] = space.address
                            item["coordinate"] = space.coordinate
                            item["max_capacity"] = space.max_capacity
                            item["min_capacity"] = space.min_capacity
                            item["fee_policy"] = space.fee_policy
                            item["amenities"] = space.amenities
                            item["accessibility"] = space.accessibility
                            item["area_size"] = space.area_size
                            item["max_mins_per_use"] = space.max_mins_per_use
                            item["memory_narrative"] = space.memory_narrative
                            item["floor_info"] = space.floor_info
                            item["governance_mode"] = space.governance_mode
                            # SpaceImage를 assets 형태로 변환
                            item["assets"] = [{"type": img.type, "key": img.key} for img in space.space_images if img.deleted_at is None]

        return components
    except Exception as e:
        logger.error(f"Space cards enrichment 오류: {e}")
        return components


async def save_ai_response_and_return(db: AsyncSession, session_id: str, intent_type: str, response_data):
    """
    AI 응답을 message 구조로 저장하고 반환
    message = { content, assets, payload }
    """
    # response_data가 dict인 경우
    if isinstance(response_data, dict):
        # content: llm_response 텍스트
        content = response_data.get("llm_response", "다시 시도해주세요")

        # components enrichment
        components = response_data.get("components", [])
        logger.info(components)
        enriched_components = await enrich_component_cards(db, components)

        # components를 새로운 형식으로 변환
        formatted_components = {}
        if enriched_components and isinstance(enriched_components, list):
            for comp in enriched_components:
                component_type = comp.get("component_type")

                # space_cards는 space_card로 변환
                if component_type == "space_cards":
                    formatted_components = {"component_type": "space_card", "component_data": comp.get("data", [])}
                    break
                # 다른 모든 component 타입은 그대로 전달
                else:
                    formatted_components = {"component_type": component_type, "component_data": comp.get("data", [])}
                    break

        # message 구조
        message = {"content": content, "assets": [], "components": formatted_components}
        if response_data.get("booking_session", {}):
            message["booking_session"] = response_data.get("booking_session")

        # DB 저장
        ai_message = ChatMessage(session_id=session_id, message=message, message_type=intent_type)
        db.add(ai_message)
        await db.commit()

        # API Response
        return APIResponse(data={"intent_type": intent_type, "message": message, "session_id": session_id})

    # 문자열인 경우 (하위 호환)
    else:
        message = {"content": response_data, "assets": [], "payload": {}}

        ai_message = ChatMessage(session_id=session_id, message=message, message_type=intent_type)
        db.add(ai_message)
        await db.commit()

        return APIResponse(data={"intent_type": intent_type, "message": message, "session_id": session_id})


@router.post("/", response_model=ChatResponse)
async def chats(
    chat_request: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
):
    """메인 채팅 엔드포인트"""
    try:
        session_id = chat_request.session_id

        # JWT에서 현재 사용자 정보 가져오기
        current_user_jwt = get_current_user(request)
        logger.info(f"Current user from JWT: {current_user_jwt}")

        # JWT 또는 DID에서 사용자 식별자 가져오기
        user_identifier = get_user_identifier(request)

        if not session_id:
            raise HTTPException(status_code=400, detail="세션 정보가 없습니다.")

        # 데이터베이스에서 Session 레코드 조회
        stmt = select(Session).where(Session.session_id == session_id)
        result = await db.execute(stmt)
        session_record = result.scalar_one_or_none()

        if not session_record:
            raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

        # ChatRequest의 session_data로 시작
        session_data = chat_request.session_data or {}

        # 데이터베이스의 session_data와 병합 (ChatRequest의 데이터가 우선)
        if session_record.session_data:
            db_session_data = session_record.session_data
            session_data = {**db_session_data, **session_data}

        # user_identifier 추가
        session_data["user_identifier"] = user_identifier

        # JWT 사용자가 있는 경우 DB에서 did_id 조회
        if current_user_jwt and current_user_jwt.get("user_id"):
            user_stmt = select(User).where(User.id == current_user_jwt["user_id"])
            user_result = await db.execute(user_stmt)
            user = user_result.scalar_one_or_none()

            if user and user.did_id:
                session_data["did_context"] = user.did_id
                logger.info(f"Added did_context to session_data: {user.did_id}")

        logger.info(f"요청 처리 시작: {session_id}, 사용자: {user_identifier}, 메시지: {chat_request.message}, session_data: {session_data}\n\n")

        intent_result = await analyze_intent_and_response(chat_request.message, session_id, session_data)
        logger.info(f"intent_result: {intent_result}")

        # 사용자 메시지 저장 (JSON 형태로, 사용자 식별자 정보 포함)
        message_data = {"content": chat_request.message}
        if user_identifier:
            message_data["user_identifier"] = user_identifier
        user_message = ChatMessage(session_id=session_id, message=message_data, message_type="USER_CONTEXT")
        db.add(user_message)
        await db.commit()

        intent_type = intent_result.get("intent_type", "UNKNOWN")
        return await save_ai_response_and_return(db, session_id, intent_result["intent_type"], intent_result)

    except Exception as e:
        logger.error(f"요청 처리 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")
