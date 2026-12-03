from fastapi import APIRouter, Depends
from app.services.policy_access_service import enforce_activity_access

from .chats import router as chat_router
from .sessions import router as session_router
from .users import router as user_router
from .files import router as file_router
from .spaces import router as space_router
from .events import router as event_router
from .deliberations import router as deliberation_router
from .terms import router as term_router
from .payments import router as payment_router
from .notifications import router as notification_router
from .badges import router as badge_router
from .did import router as did_router
from .trust import router as trust_router
from .cs_inquiries import router as cs_inquiry_router
from .search import router as search_router
from .space_verifications import router as space_verification_router
from .talent_verifications import router as talent_verification_router
from .manuals import router as manual_router

from .providers import router as provider_router
from .operating_history import router as operating_history_router

api_router = APIRouter(prefix="/api", dependencies=[Depends(enforce_activity_access)])

api_router.include_router(chat_router, tags=["chat"])
api_router.include_router(session_router, tags=["session"])
# user 라우터는 경로별 tags 사용 (user / profile / talents 구분)
api_router.include_router(user_router)
api_router.include_router(file_router, tags=["file"])
api_router.include_router(space_router, tags=["space"])
api_router.include_router(event_router, tags=["event"])
api_router.include_router(deliberation_router, tags=["deliberation"])
api_router.include_router(term_router, tags=["terms"])
api_router.include_router(payment_router, tags=["payment"])
api_router.include_router(notification_router, tags=["notification"])
api_router.include_router(badge_router, tags=["badge"])
api_router.include_router(did_router, tags=["did"])
api_router.include_router(trust_router, tags=["trust"])
api_router.include_router(cs_inquiry_router, tags=["cs-inquiry"])
api_router.include_router(search_router, tags=["search"])
api_router.include_router(space_verification_router, tags=["space-verification"])
api_router.include_router(talent_verification_router, tags=["talent-verification"])
api_router.include_router(manual_router, tags=["manual"])

api_router.include_router(provider_router)

from .moderation import router as moderation_router
api_router.include_router(moderation_router)

api_router.include_router(operating_history_router)
