from fastapi import APIRouter, HTTPException, Depends, Request, Query
import logging
import uuid
from datetime import datetime

from ..schemas.sessions import SessionRequest, SessionResponse, UserSessionListResponse, SessionSummary
from ..models.chats import Session, ChatMessage
from ..utils.api_response import APIResponse
from ..middlewares.auth import get_current_user

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, or_, cast, Integer
from sqlalchemy.dialects.postgresql import JSONB

from ..config.db import get_async_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions")


@router.post("/", response_model=SessionResponse)
async def create_or_get_session_info(
    session_request: SessionRequest,
    request: Request,
    limit: int = Query(10, description="메시지 조회 개수 제한"),
    # did_data: DIDVerificationResponse = Depends(verify_did_token),
    db: AsyncSession = Depends(get_async_db),
):
    """메인 채팅 엔드포인트"""

    # JWT 토큰에서 사용자 정보 가져오기
    user = get_current_user(request)

    try:
        session_id = session_request.session_id
        if not session_id:
            session_id = f"sid_{uuid.uuid4().hex[:8]}"

            session_info = {
                "session_id": session_id,
                "user_id": user["user_id"] if user and user.get("user_id") else None,
                "created_at": datetime.utcnow().isoformat(),
            }

            new_session = Session(session_id=session_id, user_id=session_info["user_id"])
            db.add(new_session)
            await db.commit()
        else:
            logger.info(f"find {session_id}")

            result = await db.execute(select(Session).where(Session.session_id == session_id))

            session = result.scalar_one_or_none()

            if not session:
                raise HTTPException(status_code=400, detail="세션 정보가 없습니다.")

            # last_chat_id가 있으면 해당 ID 이후의 메시지만 조회
            query = select(ChatMessage).where(ChatMessage.session_id == session_id)

            if session_request.last_chat_id:
                query = query.where(ChatMessage.id < int(session_request.last_chat_id))

            msg_results = await db.execute(query.order_by(ChatMessage.created_at.desc()).limit(limit))

            messages = msg_results.scalars().all()

            # ChatMessage 객체들을 dict로 변환
            message_list = [
                {
                    "id": msg.id,
                    "message": msg.message,
                    "message_type": msg.message_type,
                    "created_at": msg.created_at.isoformat(),
                }
                for msg in messages
            ]

            session_info = {
                "session_id": session_id,
                "created_at": session.created_at.isoformat(),
                "chat_history": message_list,
            }

        return APIResponse(data=session_info)

    except Exception as e:
        logger.error(f"요청 처리 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")


@router.get("/", response_model=UserSessionListResponse)
async def get_user_sessions(
    request: Request,
    db: AsyncSession = Depends(get_async_db),
):
    """사용자의 세션(대화) 리스트 조회 - sessions.user_id 기반"""
    try:
        # JWT 토큰에서 사용자 정보 가져오기
        user = get_current_user(request)

        if not user or not user.get("user_id"):
            raise HTTPException(status_code=401, detail="JWT 인증이 필요합니다.")

        user_id = user["user_id"]

        # sessions 테이블에서 user_id 또는 user_ids 기반으로 세션 조회
        # user_id가 일치하거나, user_ids JSON 배열에 user_id가 포함된 세션을 모두 조회
        stmt = (
            select(Session)
            .where(
                or_(
                    Session.user_id == user_id,
                    Session.user_ids.op('@>')(cast([user_id], JSONB))  # PostgreSQL JSONB contains operator
                )
            )
            .order_by(desc(Session.updated_at))
        )

        result = await db.execute(stmt)
        user_sessions = result.scalars().all()

        sessions = []
        for session in user_sessions:
            # 마지막 사용자 메시지 내용 조회
            last_message_stmt = (
                select(ChatMessage.message)
                .where(
                    ChatMessage.session_id == session.session_id,
                )
                .order_by(desc(ChatMessage.created_at))
                .limit(1)
            )

            last_message_result = await db.execute(last_message_stmt)
            last_message_row = last_message_result.scalar_one_or_none()

            last_message_content = None
            if last_message_row and isinstance(last_message_row, dict):
                last_message_content = last_message_row.get("content", "")[:30]  # 100자 제한

            # 세션의 마지막 업데이트 시간은 메시지가 있으면 메시지 시간, 없으면 세션 생성 시간
            last_updated = session.created_at

            sessions.append(SessionSummary(session_id=session.session_id, last_message=last_message_content, last_updated=last_updated.date()))

        return UserSessionListResponse(sessions=sessions, total_count=len(sessions))

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"세션 리스트 조회 중 오류: {e}")
        raise HTTPException(status_code=500, detail="서버 오류가 발생했습니다.")
