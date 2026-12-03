from fastapi import APIRouter, Depends, HTTPException
from datetime import datetime
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.config.db import get_async_db
from app.routes.users import get_user_from_token
from app.schemas.moderation import AppealRequest, ModerationCreateRequest, ModerationCaseResponse, BlockUserRequest, BlockResponse, TargetActionsResponse, ActivityAccessResponse
from app.services.moderation_service import create_case, target_snapshot
from app.services.moderation_core import rows, policy_lock, audit, active_sanctions, close_pending_applications
from app.services.consent_policy_service import consent_status

router=APIRouter(prefix='/moderation',tags=['report-block'])

async def moderation_user(user=Depends(get_user_from_token),db:AsyncSession=Depends(get_async_db)):
    available=await rows(db,"SELECT id FROM users WHERE id=:id AND deleted_at IS NULL AND status IN ('ACTIVE','USER_INFO_PENDING')",{'id':int(user['user_id'])})
    if not available:raise HTTPException(401,detail={'code':'ACCOUNT_UNAVAILABLE','content':'사용할 수 없는 계정입니다.'})
    return user

@router.get('/me/access',response_model=ActivityAccessResponse,summary='필수 동의·제재에 따른 내 활동 가능 상태')
async def my_activity_access(user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    state=await consent_status(db,int(user['user_id']))
    # Only user-facing reasons are returned; reporter identity/internal notes stay private.
    sanctions=await active_sanctions(db,int(user['user_id']))
    state['sanctions']=[{k:s[k] for k in ('id','sanction_type','starts_at','ends_at','public_reason')} for s in sanctions]
    state['general_activity_allowed']=not(state['signup_pending'] or state['required_consent_missing'] or sanctions)
    return state

@router.post('/reports',response_model=ModerationCaseResponse,status_code=201,summary='콘텐츠·프로필 신고 접수(미처리 건만 중복 제한)')
async def submit_report(request:ModerationCreateRequest,user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    case=await create_case(db,'REPORT',int(user['user_id']),request.target_type,request.target_id,request.reason)
    await db.commit()
    return case

@router.get('/targets/{target_type}/{target_id}',response_model=TargetActionsResponse,summary='실제 작성자 기준 신고·차단 메뉴 상태')
async def target_actions(target_type:str,target_id:int,user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    if target_type not in ('EVENT_REVIEW','SPACE_REVIEW','LIVE_FEEDBACK','ACTION_NOTE','PROFILE'):
        raise HTTPException(422,detail='지원하지 않는 대상 유형입니다.')
    snapshot,_,author,_,_=await target_snapshot(db,target_type,target_id,int(user['user_id']),allow_self=True)
    blocked=bool(await rows(db,'SELECT id FROM user_blocks WHERE blocker_user_id=:user AND blocked_user_id=:target AND ended_at IS NULL',{'user':int(user['user_id']),'target':author}))
    return {'target_type':target_type,'target_id':target_id,'author_user_id':author,'can_report':author!=int(user['user_id']) and not snapshot['content'].get('information_hidden',False),'can_block':not blocked and author!=int(user['user_id']),'blocked_by_me':blocked}

@router.get('/blocks',summary='내가 차단한 사용자 목록')
async def my_blocks(user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    return {'items':[dict(r) for r in await rows(db,'''SELECT b.case_id,b.blocked_user_id AS target_user_id,b.created_at,u.nickname
        FROM user_blocks b JOIN users u ON u.id=b.blocked_user_id WHERE b.blocker_user_id=:id AND b.ended_at IS NULL ORDER BY b.id DESC''',{'id':int(user['user_id'])})]}

@router.post('/blocks',response_model=BlockResponse,summary='사용자 차단·사유 저장 및 해당 미확정 신청 종료')
async def block_user(request:BlockUserRequest,user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    viewer=int(user['user_id']); target=request.target_user_id
    await policy_lock(db)
    old=await rows(db,'SELECT case_id FROM user_blocks WHERE blocker_user_id=:user AND blocked_user_id=:target AND ended_at IS NULL',{'user':viewer,'target':target})
    if old:
        return {'blocked':True,'target_user_id':target,'case_id':old[0]['case_id']}
    origin=request.origin
    case=await create_case(db,'BLOCK',viewer,origin.target_type if origin else 'PROFILE',origin.target_id if origin else target,request.reason)
    if case['target_user_id']!=target:
        raise HTTPException(422,detail={'code':'AUTHOR_MISMATCH','content':'실제 작성자와 차단 대상이 일치하지 않습니다.'})
    await db.execute(text('INSERT INTO user_blocks(blocker_user_id,blocked_user_id,case_id) VALUES(:viewer,:target,:case)'),{'viewer':viewer,'target':target,'case':case['id']})
    ended=await close_pending_applications(db,blocker_id=viewer,target_id=target,case_id=case['id'])
    await db.commit()
    return {'blocked':True,'target_user_id':target,'case_id':case['id'],**ended}

@router.delete('/blocks/{target_user_id}',response_model=BlockResponse,summary='내 개인 차단 해제(종료 신청·관리자 조치는 복구하지 않음)')
async def unblock_user(target_user_id:int,user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    await policy_lock(db)
    changed=await rows(db,"UPDATE user_blocks SET ended_at=timezone('UTC',now()) WHERE blocker_user_id=:user AND blocked_user_id=:target AND ended_at IS NULL RETURNING case_id",{'user':int(user['user_id']),'target':target_user_id})
    for r in changed: await audit(db,r['case_id'],'UNBLOCK',user_id=int(user['user_id']))
    await db.commit()
    return {'blocked':False,'target_user_id':target_user_id}

@router.post('/cases/{case_id}/appeal',summary='내 신고·조치의 이의제기 접수와 증거 파기 보류')
async def appeal_case(case_id:int,request:AppealRequest,user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    from app.services.moderation_core import validate_reason
    reason=validate_reason(request.reason)
    await policy_lock(db)
    found=await rows(db,'SELECT * FROM moderation_cases WHERE id=:id FOR UPDATE',{'id':case_id})
    viewer=int(user['user_id'])
    if not found or viewer not in (found[0]['reporter_user_id'],found[0]['target_user_id']):
        raise HTTPException(404,detail='이의제기할 접수 건을 찾을 수 없습니다.')
    if found[0]['evidence_purged_at'] or (found[0]['purge_after'] is not None and found[0]['purge_after']<=datetime.utcnow() and not found[0]['dispute_held'] and not found[0]['legal_held']):
        raise HTTPException(410,detail='이미 증거 보관 기간이 종료되었습니다. 고객센터에 문의해주세요.')
    await db.execute(text('UPDATE moderation_cases SET dispute_held=true WHERE id=:id'),{'id':case_id})
    await audit(db,case_id,'OPEN_DISPUTE',user_id=viewer,reason=reason)
    await db.commit()
    return {'submitted':True,'evidence_deletion_held':True}

@router.get('/reports/me',summary='내 신고 접수와 처리 상태(내부 검토 사유는 비공개)')
async def my_reports(user=Depends(moderation_user),db:AsyncSession=Depends(get_async_db)):
    return {'items':[dict(r) for r in await rows(db,"SELECT id,target_type,target_id,target_user_id,status,created_at,completed_at,CASE WHEN status='COMPLETED' THEN verdict END AS verdict FROM moderation_cases WHERE kind='REPORT' AND reporter_user_id=:id ORDER BY id DESC LIMIT 100",{'id':int(user['user_id'])})]}
