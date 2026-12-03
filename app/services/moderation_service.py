"""Resolve actual authors, enforce original access and preserve immutable evidence."""
import asyncio
import hashlib
import json
from urllib.parse import unquote, urlsplit

from fastapi import HTTPException
from sqlalchemy import text

from app.services.moderation_core import rows, audit, policy_lock, validate_reason, close_pending_applications, CONFIRMED_EVENT_STATES
from app.utils.file_util import S3FileUtil


async def target_snapshot(db, target_type, target_id, viewer_id, *, allow_self=False):
    if target_type == 'PROFILE':
        result = await rows(db, '''SELECT u.id AS user_id, coalesce(p.nickname,u.nickname) AS nickname,
            coalesce(p.profile_image,u.profile_image) AS profile_image, coalesce(p.brief_introduction,u.introduce) AS introduce,
            u.updated_at FROM users u LEFT JOIN user_profiles p ON p.user_id=u.id AND p.deleted_at IS NULL
            WHERE u.id=:id AND u.deleted_at IS NULL''', {'id': target_id})
        if not result:
            raise HTTPException(404, detail={'code':'TARGET_NOT_FOUND','content':'신고 대상을 찾을 수 없습니다.'})
        raw = dict(result[0]); author_id = raw['user_id']; event_id = space_id = None
        images = [raw.pop('profile_image')] if raw.get('profile_image') else []
    else:
        if target_type in ('EVENT_REVIEW','SPACE_REVIEW'):
            result = await rows(db, '''SELECT to_jsonb(r) AS content,r.user_id AS author_id,r.event_id,e.space_id,e.proposer_id,
                e.reservation_type,e.lifecycle_status,s.owner_id,s.status AS space_status FROM event_reviews r JOIN events e ON e.id=r.event_id JOIN spaces s ON s.id=e.space_id
                WHERE r.id=:id AND r.deleted_at IS NULL AND e.deleted_at IS NULL''', {'id': target_id})
        else:
            result = await rows(db, '''SELECT to_jsonb(i) AS content,i.reporter_user_id AS author_id,i.event_id,e.space_id,e.proposer_id,
                e.reservation_type,e.lifecycle_status,s.owner_id,s.status AS space_status FROM event_live_issues i JOIN events e ON e.id=i.event_id JOIN spaces s ON s.id=e.space_id
                WHERE i.id=:id AND i.deleted_at IS NULL AND e.deleted_at IS NULL''', {'id': target_id})
        if not result:
            raise HTTPException(404, detail={'code':'TARGET_NOT_FOUND','content':'신고 대상을 찾을 수 없습니다.'})
        r = result[0]; raw = dict(r['content']); author_id = r['author_id']; event_id = r['event_id']; space_id = r['space_id']
        member = int(viewer_id) == int(r['proposer_id']) or r['owner_id'] == f'u_{viewer_id}' or bool(await rows(db,
            "SELECT id FROM event_participants WHERE event_id=:event AND user_id=:user AND deleted_at IS NULL AND application_status NOT IN ('CANCELLED','REJECTED')",
            {'event':event_id,'user':viewer_id}))
        if target_type in ('LIVE_FEEDBACK','ACTION_NOTE') or r['space_status'] != 'completed':
            if not member:
                raise HTTPException(404, detail={'code':'TARGET_NOT_FOUND','content':'열람 가능한 신고 대상이 아닙니다.'})
        if target_type in ('EVENT_REVIEW','SPACE_REVIEW'):
            expected = 'SPACE_REVIEW' if author_id == r['proposer_id'] else 'EVENT_REVIEW'
            if target_type != expected:
                raise HTTPException(422, detail={'code':'TARGET_TYPE_MISMATCH','content':'후기 유형과 대상이 일치하지 않습니다.'})
            images = raw.pop('review_images', None) or []
            # Internal AI/rule analysis is not part of the public reported post.
            for key in list(raw):
                if key.startswith('apind_') or key == 'space_condition_review': raw.pop(key)
        elif target_type == 'ACTION_NOTE':
            meta = raw.get('metadata_json') or {}
            author_id = meta.get('handled_by_user_id')
            if not author_id or not meta.get('action_note'):
                raise HTTPException(404, detail={'code':'TARGET_NOT_FOUND','content':'사용자가 작성한 조치 내용을 찾을 수 없습니다.'})
            raw = {'action_note':meta['action_note'],'handled_at':meta.get('handled_at'),'author_user_id':author_id}
            images = []
        else:
            raw.pop('metadata_json', None); images = []
    if int(author_id) == int(viewer_id) and not allow_self:
        raise HTTPException(422, detail={'code':'SELF_TARGET_NOT_ALLOWED','content':'본인 콘텐츠는 신고하거나 차단할 수 없습니다.'})
    hidden = await rows(db, '''SELECT 1 FROM moderation_visibility WHERE target_type=:type AND target_id=:id AND hidden
        UNION ALL SELECT 1 FROM user_blocks WHERE :type<>'PROFILE' AND blocker_user_id=:viewer AND blocked_user_id=:author AND ended_at IS NULL''',
        {'type':target_type,'id':target_id,'viewer':viewer_id,'author':author_id})
    # Profile remains an unblock entry, but blocked/private profile information
    # is not re-exposed just to provide a report menu.
    if hidden and target_type != 'PROFILE':
        raise HTTPException(404, detail={'code':'TARGET_NOT_FOUND','content':'현재 열람할 수 없는 콘텐츠입니다.'})
    if hidden:
        raw = {'user_id':author_id,'nickname':'비공개 사용자','information_hidden':True}; images=[]
    snapshot = {'target_type':target_type,'target_id':target_id,'author_user_id':int(author_id),'content':raw}
    return snapshot, images, int(author_id), event_id, space_id


def copy_image_bytes(image, storage):
    source = image.get('file_key') or image.get('key') or image.get('url') if isinstance(image,dict) else image
    if not isinstance(source,str):
        raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진을 보관할 수 없습니다. 운영팀에 문의해주세요.'})
    if source.startswith(('http://','https://')):
        parsed = urlsplit(source)
        if parsed.hostname in {'lh3.googleusercontent.com','lh4.googleusercontent.com','k.kakaocdn.net','phinf.pstatic.net'}:
            import httpx
            if parsed.username or parsed.password or parsed.port not in (None,443):
                raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 주소가 올바르지 않습니다.'})
            secure_source = 'https://' + parsed.netloc + parsed.path + ('?' + parsed.query if parsed.query else '')
            with httpx.stream('GET',secure_source,follow_redirects=False,timeout=10) as response:
                if response.status_code!=200:
                    raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 사본을 저장할 수 없습니다.'})
                body=bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body)>10*1024*1024:
                        raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 크기를 확인해주세요.'})
                mime=response.headers.get('content-type','').split(';')[0]
                if mime not in ('image/png','image/jpeg','image/webp','image/gif'):
                    raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 형식을 확인해주세요.'})
                return bytes(body),mime
        configured = urlsplit(getattr(__import__('app.config.base_config',fromlist=['config']).config,'AWS_S3_PUBLIC_BASE_URL','') or '')
        bucket = storage.bucket_name
        if parsed.scheme!='https' or parsed.hostname not in {f'{bucket}.s3.ap-northeast-2.amazonaws.com',f'{bucket}.s3.amazonaws.com',configured.hostname}:
            raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'등록된 증거 사진의 보관 경로를 확인할 수 없습니다.'})
        source = unquote(parsed.path.lstrip('/'))
    if not source.startswith('files/') or '..' in source.split('/'):
        raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 경로가 올바르지 않습니다.'})
    obj = storage.get_object(source)
    stream = obj['Body']
    try:
        body = stream.read(10*1024*1024+1)
    finally:
        stream.close()
    mime = (obj.get('ContentType') or '').split(';')[0]
    if len(body)>10*1024*1024 or not mime.startswith('image/'):
        raise HTTPException(409,detail={'code':'EVIDENCE_IMAGE_UNAVAILABLE','content':'증거 사진 크기나 형식을 확인해주세요.'})
    return body,mime


async def create_case(db, kind, viewer_id, target_type, target_id, reason):
    reason = validate_reason(reason)
    await policy_lock(db)
    if kind=='REPORT':
        old = await rows(db,"SELECT id FROM moderation_cases WHERE kind='REPORT' AND reporter_user_id=:user AND target_type=:type AND target_id=:id AND status<>'COMPLETED'", {'user':viewer_id,'type':target_type,'id':target_id})
        if old:
            raise HTTPException(409,detail={'code':'REPORT_ALREADY_PENDING','content':'이미 접수된 미처리 신고가 있습니다.'})
    snapshot,images,author,event,space = await target_snapshot(db,target_type,target_id,viewer_id)
    snapshot_json = json.dumps(snapshot,ensure_ascii=False,sort_keys=True,default=str)
    digest = hashlib.sha256(snapshot_json.encode()).hexdigest()
    # ponytail: bounded DB evidence avoids public S3 copies and extra IAM roles;
    # use a dedicated private bucket if evidence volume outgrows the DB budget.
    assets=[]; total=0
    if images:
        storage=S3FileUtil()
        for image in images:
            body,mime = await asyncio.to_thread(copy_image_bytes,image,storage)
            total+=len(body)
            if total>30*1024*1024:
                raise HTTPException(409,detail={'code':'EVIDENCE_LIMIT_EXCEEDED','content':'증거 사진 전체 크기가 너무 큽니다. 운영팀에 문의해주세요.'})
            assets.append((body,mime))
    case = dict((await rows(db,'''INSERT INTO moderation_cases(kind,reporter_user_id,target_user_id,target_type,target_id,event_id,space_id,reason,snapshot,snapshot_hash)
        VALUES(:kind,:viewer,:author,:type,:id,:event,:space,:reason,CAST(:snapshot AS jsonb),:hash) RETURNING *''',
        {'kind':kind,'viewer':viewer_id,'author':author,'type':target_type,'id':target_id,'event':event,'space':space,'reason':reason,'snapshot':snapshot_json,'hash':digest}))[0])
    for body,mime in assets:
        await db.execute(text('INSERT INTO moderation_evidence_assets(case_id,content_type,document_hash,body) VALUES(:case,:mime,:hash,:body)'),
            {'case':case['id'],'mime':mime,'hash':hashlib.sha256(body).hexdigest(),'body':body})
    await audit(db,case['id'],'SUBMIT',user_id=viewer_id,details={'kind':kind,'evidence_images':len(assets)})
    return case
