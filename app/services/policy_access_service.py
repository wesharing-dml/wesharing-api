"""Server-enforced restrictions. Authentication remains available for consent/support."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from app.config.db import get_async_db
from app.services.consent_policy_service import consent_status
from app.services.moderation_core import active_sanctions, assert_no_sanction, confirmed_trade_access, audit

# Account/security/support/cancellation and mandatory notices remain accessible.
ALLOWED_ACTIONS = {
    'logout','refresh_login_token','signup','signin','validate_code','validate_signin_code','login_with_kakao','login_with_naver','login_with_google','login_with_apple',
    'record_term_consents','withdraw_optional_term_consent','deactivate_account','register_push_token',
    'mark_push_notification_as_read','mark_all_push_notifications_as_read','delete_my_push_notification',
    'submit_report','block_user','unblock_user','appeal_case','create_cs_inquiry','patch_cs_inquiry','delete_cs_inquiry',
    'cancel_event','cancel_my_event_participation','cancel_payment','reject_space_usage',
    'post_business','post_account','upload_document','dismiss_provider_reminder',
    'upload_file','get_presigned_url','verify_did_presentation',
    # The event ID is encoded in the QR, so the endpoint enforces trade access
    # after resolving and validating that QR instead of reading path_params.
    'qr_checkin_event', 'preview_qr_checkin_event', 'get_qr_checkin_status',
}
# These existing endpoints already constrain access to transaction parties. The
# exception adds confirmation checks and an audit; it never permits new reviews.
TRADE_ACTIONS = {'submit_event_runtime_checkout','submit_event_runtime_checkout_by_host',
    'submit_event_completion_review','create_event_live_issue','process_event_live_issue',
    'save_operating_result','confirm_operating_serious_issue','set_operating_fact_status'}


async def enforce_confirmed_trade_access(db, event_id, user_id, endpoint, *, commit_audit=True, record_audit=True):
    if not event_id or not await confirmed_trade_access(db, int(event_id), user_id):
        raise HTTPException(403, detail={'code':'CONFIRMED_TRADE_REQUIRED','content':'확정된 거래 관계자만 기존 거래를 이행할 수 있습니다.'})
    state = await consent_status(db, user_id)
    sanctions = await active_sanctions(db, user_id)
    if record_audit and (sanctions or state['required_consent_missing']):
        await audit(db, None, 'CONFIRMED_TRADE_EXCEPTION', user_id=user_id,
            details={'event_id':int(event_id),'endpoint':endpoint})
        if commit_audit:
            await db.commit()


async def enforce_activity_access(request: Request, db: AsyncSession = Depends(get_async_db)):
    # Public authentication may be used to rejoin without an old session.
    endpoint_name = getattr(request.scope.get('endpoint'), '__name__', '')
    if endpoint_name not in {'signup','signin','validate_code','validate_signin_code','login_with_kakao','login_with_naver','login_with_google','login_with_apple','refresh_login_token'}:
        from app.routes.users import get_user_from_token_optional
        from app.services.user_identity_service import assert_active_subject
        claims = get_user_from_token_optional(request.headers.get('authorization'))
        if claims is not None:
            await assert_active_subject(db, claims['user_id'])
    if request.method in {'GET','HEAD','OPTIONS'}:
        from app.services.moderation_visibility_service import prepare_read_policy
        from app.routes.users import get_user_from_token_optional
        user=get_user_from_token_optional(request.headers.get('authorization'))
        if getattr(request.scope.get('endpoint'),'__name__','')=='get_event_runtime_qr':
            if not user:
                from app.routes.users import get_user_from_token
                get_user_from_token(request.headers.get('authorization'))
            try:
                event_id=int(request.path_params['event_id'])
            except (ValueError,TypeError):
                raise HTTPException(422,detail='거래 ID가 올바르지 않습니다.')
            if not await confirmed_trade_access(db,event_id,int(user['user_id'])):
                raise HTTPException(403,detail={'code':'CONFIRMED_TRADE_REQUIRED','content':'확정된 거래 관계자만 이용 절차를 진행할 수 있습니다.'})
        await prepare_read_policy(db,int(user['user_id']) if user else None,preserve_review_facts=request.url.path.startswith('/api/trust'))
        return
    name = getattr(request.scope.get('endpoint'), '__name__', '')
    if name in ALLOWED_ACTIONS:
        return
    authorization=request.headers.get('authorization')
    if not authorization:
        # Endpoint authentication is still authoritative; public OAuth/AI auth
        # routes keep their existing identity validation.
        return
    from app.routes.users import get_user_from_token
    user=get_user_from_token(authorization)
    user_id=int(user['user_id'])
    if name in TRADE_ACTIONS:
        await enforce_confirmed_trade_access(db, request.path_params.get('event_id'), user_id, name)
        return
    state=await consent_status(db,user_id)
    sanctions=await active_sanctions(db,user_id)
    if name in ('update_my_profile','create_or_update_my_profile'):
        # Signup profile drafts are allowed. Completion checks run atomically
        # with the actual profile write, including the age checkbox.
        if state['signup_pending']:
            return
        if not sanctions:
            return  # Required consent does not remove account management access.
        await assert_no_sanction(db,user_id)
    if state['signup_pending']:
        raise HTTPException(403,detail={'code':'SIGNUP_INCOMPLETE','content':'필수 동의와 가입 완료 후 이용해주세요.'})
    await assert_no_sanction(db,user_id)
    if state['required_consent_missing']:
        raise HTTPException(403,detail={'code':'REQUIRED_TERMS_CONSENT_REQUIRED','content':'필수 약관을 확인하고 동의해주세요.',
            'missing_term_keys':state['missing_term_keys'],'status_endpoint':'/api/terms/me/status'})
