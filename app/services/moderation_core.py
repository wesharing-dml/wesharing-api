"""Shared SQL policy used by the API and authenticated administrator service.

Transaction timestamps are UTC. Evidence bytes stay in the private DB, never at
public image URLs. No report/visibility action deletes financial/trust records.
"""
import hashlib
import json
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import text

CONFIRMED_EVENT_STATES = ('PAYMENT_COMPLETED', 'EVENT_IN_PROGRESS', 'EVENT_COMPLETED')


def validate_reason(value):
    if not isinstance(value, str) or not 1 <= len(''.join(value.split())) <= 500:
        raise HTTPException(422, detail={'code': 'REASON_REQUIRED', 'content': '사유를 공백 제외 1자부터 500자까지 입력해주세요.'})
    return value.strip()


async def rows(db, sql, params=None):
    return list((await db.execute(text(sql), params or {})).mappings())


async def policy_lock(db):
    # ponytail: serialize policy/confirmation changes within DEV; split by owner
    # only if measured contention requires it. Acquire before any external charge.
    await db.execute(text('SELECT pg_advisory_xact_lock(20261014, 1)'))


async def audit(db, case_id, action, *, admin_id=None, user_id=None, reason=None, details=None):
    await db.execute(text('''INSERT INTO moderation_audits(case_id,admin_id,user_id,action,reason,details)
        VALUES(:case,:admin,:user,:action,:reason,CAST(:details AS jsonb))'''),
        {'case': case_id, 'admin': admin_id, 'user': user_id, 'action': action, 'reason': reason, 'details': json.dumps(details or {}, default=str)})


async def active_sanctions(db, user_id):
    return [dict(r) for r in await rows(db, '''SELECT * FROM user_sanctions WHERE user_id=:id AND released_at IS NULL
        AND (ends_at IS NULL OR ends_at>timezone('UTC',now())) ORDER BY ends_at DESC NULLS FIRST, id''', {'id': user_id})]


async def assert_no_sanction(db, user_id):
    sanctions = await active_sanctions(db, user_id)
    if sanctions:
        s = sanctions[0]
        raise HTTPException(403, detail={'code': 'ACCOUNT_ACTIVITY_RESTRICTED', 'content': '운영 정책에 따라 일부 기능 이용이 제한되었습니다.',
            'sanction_type': s['sanction_type'], 'ends_at': s['ends_at'].isoformat()+'Z' if s['ends_at'] else None,
            'public_reason': s['public_reason'], 'support_endpoint': '/api/cs-inquiries'})


async def assert_counterparties_allowed(db, user_ids):
    for user_id in set(int(i) for i in user_ids if i):
        if await active_sanctions(db, user_id):
            raise HTTPException(403, detail={'code':'TRANSACTION_COUNTERPARTY_RESTRICTED',
                'content':'현재 이 거래의 신규 신청이나 확정을 진행할 수 없습니다. 고객센터에 문의해주세요.'})


async def assert_relation_allowed(db, applicant_id, owners, *, direct_message=False):
    owners = sorted(set(int(i) for i in owners if i and int(i) != int(applicant_id)))
    if not owners:
        return
    relation = await rows(db, '''SELECT id FROM user_blocks WHERE ended_at IS NULL AND
        ((blocker_user_id=ANY(:owners) AND blocked_user_id=:applicant) OR
          (:both AND blocker_user_id=:applicant AND blocked_user_id=ANY(:owners))) LIMIT 1''',
        {'owners': owners, 'applicant': int(applicant_id), 'both': direct_message})
    if relation:
        raise HTTPException(403, detail={'code': 'BLOCK_RELATION_RESTRICTED', 'content': '차단 관계로 이 신청을 진행할 수 없습니다.'})


async def transaction_context(db, event_id):
    result = await rows(db, '''SELECT e.id,e.proposer_id,e.lifecycle_status,e.space_id,
        CASE WHEN s.owner_id ~ '^u_[0-9]+$' THEN substring(s.owner_id FROM 3)::bigint END AS owner_id FROM events e JOIN spaces s ON s.id=e.space_id
        WHERE e.id=:id AND e.deleted_at IS NULL''', {'id': event_id})
    if not result:
        raise HTTPException(404, detail={'code': 'EVENT_NOT_FOUND', 'content': '거래를 찾을 수 없습니다.'})
    return dict(result[0])


async def assert_transaction_allowed(db, event_id, applicant_id=None):
    await policy_lock(db)
    e = await transaction_context(db, event_id)
    # A terminated underlying booking cannot be revived via a new participation.
    if e['lifecycle_status'] in ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID'):
        raise HTTPException(409, detail={'code': 'APPLICATION_TERMINATED', 'content': '종료된 신청은 진행할 수 없습니다.'})
    applicant_id = int(applicant_id or e['proposer_id'])
    await assert_no_sanction(db, applicant_id)
    await assert_relation_allowed(db, applicant_id, [e['owner_id'], e['proposer_id']])
    # Owner restrictions also block pending underlying bookings, even when the
    # customer has no restriction. Confirmed bookings keep their existing service.
    if e['lifecycle_status'] not in CONFIRMED_EVENT_STATES:
        await assert_counterparties_allowed(db, [i for i in (e['proposer_id'],e['owner_id']) if i!=applicant_id])
        await assert_relation_allowed(db, e['proposer_id'], [e['owner_id']])
    return e


async def confirmed_trade_access(db, event_id, user_id):
    result = await rows(db, '''SELECT e.id FROM events e JOIN spaces s ON s.id=e.space_id
        WHERE e.id=:event AND e.deleted_at IS NULL AND e.lifecycle_status=ANY(:states) AND
        (e.proposer_id=:user OR s.owner_id='u_'||CAST(:user AS text) OR EXISTS(
          SELECT 1 FROM event_participants p WHERE p.event_id=e.id AND p.user_id=:user AND p.deleted_at IS NULL
          AND p.application_status IN ('APPLIED','APPROVED') AND NOT EXISTS(
             SELECT 1 FROM event_payments pay WHERE pay.event_participant_id=p.id AND pay.deleted_at IS NULL AND pay.status<>'COMPLETED')))
        ''', {'event': event_id, 'user': user_id, 'states': list(CONFIRMED_EVENT_STATES)})
    return bool(result)


async def notify(db, user_id, title, body, action, payload=None):
    # Enum-independent in-app notification, consumed by the existing worker.
    await db.execute(text('''INSERT INTO push_notifications(user_id,notification_type,category,title,body,
        target_endpoint,target_method,payload,delivery_status,created_at,updated_at,send_attempt_count)
        VALUES(:user,'BOOKING_STATUS_CHANGED','normal',:title,:body,'/api/notifications/me','GET',
        CAST(:payload AS jsonb),'QUEUED',timezone('UTC',now()),timezone('UTC',now()),0)'''),
        {'user': user_id, 'title': title, 'body': body, 'payload': json.dumps({'action_code': action, **(payload or {})}, default=str)})


async def close_pending_applications(db, *, blocker_id=None, target_id, case_id):
    # Unpaid proposer bookings close only when this owner blocked the proposer;
    # suspensions also terminate the subject's pending proposer bookings.
    params = {'blocker': blocker_id, 'target': target_id, 'states': list(CONFIRMED_EVENT_STATES)}
    events = await rows(db, '''UPDATE events e SET status='cancelled',lifecycle_status='CANCELLED',updated_at=timezone('UTC',now()),
        proposal_check_result=coalesce(e.proposal_check_result,'{}'::jsonb)||'{"application_end_reason":"POLICY_RESTRICTED"}'::jsonb
        FROM spaces s WHERE s.id=e.space_id AND e.deleted_at IS NULL AND e.lifecycle_status<>ALL(:states)
        AND e.lifecycle_status NOT IN ('CANCELLED','REJECTED','FAILED','EXPIRED_UNPAID')
        AND (e.proposer_id=:target OR (CAST(:blocker AS bigint) IS NULL AND s.owner_id='u_'||CAST(:target AS text)))
        AND (CAST(:blocker AS bigint) IS NULL OR s.owner_id='u_'||CAST(:blocker AS text))
        AND NOT EXISTS(SELECT 1 FROM event_payments pay WHERE pay.event_id=e.id AND pay.status='COMPLETED' AND pay.deleted_at IS NULL)
        RETURNING e.id,e.proposer_id''', params)
    event_ids = [r['id'] for r in events]
    # Current APPLIED without participant payment = completed free application,
    # provided its underlying space booking has already been confirmed.
    participants = await rows(db, '''UPDATE event_participants p SET application_status='CANCELLED',updated_at=timezone('UTC',now()),
        applicant_contact_snapshot=coalesce(p.applicant_contact_snapshot,'{}'::jsonb)||'{"application_end_reason":"POLICY_RESTRICTED"}'::jsonb
        FROM events e JOIN spaces s ON s.id=e.space_id WHERE p.event_id=e.id AND p.deleted_at IS NULL
        AND p.application_status NOT IN ('CANCELLED','REJECTED') AND
        (e.id=ANY(:events) OR (p.user_id=:target AND (CAST(:blocker AS bigint) IS NULL OR e.proposer_id=:blocker OR s.owner_id='u_'||CAST(:blocker AS text))
          AND NOT(e.lifecycle_status=ANY(:states) AND p.application_status IN ('APPLIED','APPROVED') AND NOT EXISTS(
              SELECT 1 FROM event_payments pay WHERE pay.event_participant_id=p.id AND pay.deleted_at IS NULL AND pay.status<>'COMPLETED'))))
        RETURNING p.id,p.event_id,p.user_id''', {**params, 'events': event_ids})
    for r in participants:
        await db.execute(text("UPDATE push_notifications SET deleted_at=timezone('UTC',now()),last_error='POLICY_APPLICATION_ENDED' WHERE user_id=:user AND delivery_status='QUEUED' AND scheduled_at IS NOT NULL AND payload->>'event_id'=CAST(:event AS text)"),{'user':r['user_id'],'event':str(r['event_id'])})
        await notify(db, r['user_id'], '신청 종료 안내', '이용 정책에 따라 미확정 신청이 종료되었습니다. 고객센터에서 문의할 수 있습니다.',
            'POLICY_APPLICATION_ENDED', {'event_id': r['event_id']})
    for r in events:
        await db.execute(text("UPDATE push_notifications SET deleted_at=timezone('UTC',now()),last_error='POLICY_APPLICATION_ENDED' WHERE delivery_status='QUEUED' AND scheduled_at IS NOT NULL AND payload->>'event_id'=CAST(:event AS text)"),{'event':str(r['id'])})
        await notify(db, r['proposer_id'], '신청 종료 안내', '이용 정책에 따라 미확정 공간 예약 신청이 종료되었습니다.',
            'POLICY_APPLICATION_ENDED', {'event_id': r['id']})
    bookings = await rows(db, """UPDATE bookings b SET status='CANCELLED',updated_at=timezone('UTC',now()),
        additional_info=coalesce(b.additional_info,'{}'::jsonb)||'{"application_end_reason":"POLICY_RESTRICTED"}'::jsonb
        FROM spaces s WHERE b.space_id=s.id AND (b.user_id=:target OR (CAST(:blocker AS bigint) IS NULL AND s.owner_id='u_'||CAST(:target AS text))) AND b.deleted_at IS NULL
        AND (:blocker IS NULL OR s.owner_id='u_'||CAST(:blocker AS text))
        AND b.status NOT IN ('CONFIRMED','COMPLETED','IN_PROGRESS','CANCELLED','REJECTED','FAILED')
        AND NOT EXISTS(SELECT 1 FROM payments p WHERE p.booking_id=b.id AND p.payment_status='COMPLETED' AND p.deleted_at IS NULL)
        RETURNING b.id,b.user_id""".replace(':blocker IS NULL','CAST(:blocker AS bigint) IS NULL'), params)
    for r in bookings:
        await notify(db,r['user_id'],'신청 종료 안내','이용 정책에 따라 미확정 예약 신청이 종료되었습니다.','POLICY_APPLICATION_ENDED',{'booking_id':r['id']})
    await audit(db, case_id, 'CLOSE_PENDING_APPLICATIONS', details={'event_ids': event_ids, 'participant_ids': [r['id'] for r in participants], 'booking_ids': [r['id'] for r in bookings]})
    return {'ended_events': event_ids, 'ended_participants': [r['id'] for r in participants]}


async def set_visibility(db, case, hidden, admin_id, reason, action):
    await db.execute(text('''INSERT INTO moderation_visibility(target_type,target_id,hidden,case_id)
        VALUES(:type,:id,:hidden,:case) ON CONFLICT(target_type,target_id) DO UPDATE SET
        hidden=EXCLUDED.hidden,case_id=EXCLUDED.case_id,updated_at=timezone('UTC',now())'''),
        {'type': case['target_type'], 'id': case['target_id'], 'hidden': hidden, 'case': case['id']})
    if case['target_type'] in ('EVENT_REVIEW','SPACE_REVIEW'):
        await db.execute(text("UPDATE event_review_summary_caches SET status='PENDING',ai_summary=NULL,updated_at=timezone('UTC',now()) WHERE space_id=:id"), {'id': case['space_id']})
    await audit(db, case['id'], action, admin_id=admin_id, reason=reason, details={'hidden': hidden})


async def review_case(db, case_id, admin_id, request):
    await policy_lock(db)
    found = await rows(db, 'SELECT * FROM moderation_cases WHERE id=:id FOR UPDATE', {'id': case_id})
    if not found:
        raise HTTPException(404, detail={'code': 'CASE_NOT_FOUND', 'content': '접수 건을 찾을 수 없습니다.'})
    case = dict(found[0])
    completed = request['status'] == 'COMPLETED'
    reason = validate_reason(request.get('internal_reason')) if completed else request.get('internal_reason')
    verdict = request.get('verdict')
    sanction = request.get('sanction', 'NONE')
    hide = request.get('visibility', 'KEEP') == 'HIDE'
    if completed and verdict not in ('VIOLATION','NO_VIOLATION'):
        raise HTTPException(422, detail={'code': 'VERDICT_REQUIRED', 'content': '검토 결과를 선택해주세요.'})
    if completed and (sanction != 'NONE' or hide) and verdict != 'VIOLATION':
        raise HTTPException(422, detail={'code': 'VIOLATION_REQUIRED', 'content': '위반 확인 후 조치를 적용할 수 있습니다.'})
    public_reason = request.get('public_reason')
    if completed and (sanction != 'NONE' or hide):
        public_reason = validate_reason(public_reason)
    if case['status'] == 'COMPLETED':
        previous=await rows(db,"SELECT details FROM moderation_audits WHERE case_id=:id AND action='REVIEW' ORDER BY id DESC LIMIT 1",{'id':case_id})
        if previous and any(previous[0]['details'].get(k)!=request.get(k) for k in ('sanction','visibility')):
            raise HTTPException(409,detail={'code':'CASE_ALREADY_COMPLETED','content':'처리 완료된 조치는 변경할 수 없습니다. 해제 기능을 사용해주세요.'})
        # Completed decisions are immutable; retries don't reset clocks or alerts.
        if any(case[k] != v for k,v in [('status', request['status']), ('verdict', verdict), ('internal_reason', reason), ('public_reason', public_reason)]):
            raise HTTPException(409, detail={'code': 'CASE_ALREADY_COMPLETED', 'content': '처리 완료된 결정은 변경할 수 없습니다. 비공개·제재 해제 기능을 사용해주세요.'})
        return case
    await db.execute(text('''UPDATE moderation_cases SET status=:status,verdict=:verdict,internal_reason=:internal,
        public_reason=:public,processed_by=:admin,completed_at=CASE WHEN :completed THEN timezone('UTC',now()) ELSE NULL END,
        purge_after=CASE WHEN :completed THEN timezone('UTC',now())+interval '90 days' ELSE NULL END WHERE id=:id'''),
        {'status': request['status'], 'verdict': verdict, 'internal': reason, 'public': public_reason, 'admin': admin_id, 'completed': completed, 'id': case_id})
    if completed:
        if hide:
            await set_visibility(db, case, True, admin_id, public_reason, 'HIDE')
            await notify(db, case['target_user_id'], '비공개 처리 안내', public_reason, 'MODERATION_CONTENT_HIDDEN',{'case_id':case['id']})
        if sanction != 'NONE':
            created = await rows(db, '''INSERT INTO user_sanctions(user_id,case_id,sanction_type,starts_at,ends_at,public_reason,applied_by)
                VALUES(:user,:case,CAST(:type AS varchar),timezone('UTC',now()),CASE WHEN CAST(:type AS varchar)='TEMPORARY' THEN timezone('UTC',now())+interval '120 hours' ELSE NULL END,:reason,:admin)
                ON CONFLICT(case_id) DO NOTHING RETURNING id,ends_at''',
                {'user': case['target_user_id'], 'case': case_id, 'type': sanction, 'reason': public_reason, 'admin': admin_id})
            if created:
                await close_pending_applications(db, target_id=case['target_user_id'], case_id=case_id)
                await notify(db, case['target_user_id'], '이용 제한 안내', public_reason, 'MODERATION_SANCTION_APPLIED',
                    {'case_id':case_id,'sanction_type': sanction, 'ends_at': created[0]['ends_at']})
        await notify(db, case['reporter_user_id'], '검토 완료 안내', '접수하신 내용을 검토했습니다.', 'MODERATION_REVIEW_COMPLETED')
    await audit(db, case_id, 'REVIEW', admin_id=admin_id, reason=reason, details=request)
    return dict((await rows(db, 'SELECT * FROM moderation_cases WHERE id=:id', {'id': case_id}))[0])


async def maintain_moderation(db):
    """Existing worker: timestamp-based expiry; purge held evidence only after hold release."""
    await policy_lock(db)
    expired = await rows(db, '''UPDATE user_sanctions SET expiry_notified_at=timezone('UTC',now())
        WHERE ends_at<=timezone('UTC',now()) AND released_at IS NULL AND expiry_notified_at IS NULL RETURNING user_id,id,case_id''')
    for r in expired:
        await notify(db, r['user_id'], '이용 제한 기간 종료', '기간 이용 제한이 종료되었습니다. 다른 조치가 있으면 해당 제한은 유지됩니다.', 'MODERATION_SANCTION_EXPIRED')
        await audit(db, r['case_id'], 'SANCTION_EXPIRED', details={'sanction_id': r['id']})
    purged = await rows(db, '''SELECT id FROM moderation_cases WHERE purge_after<=timezone('UTC',now())
        AND status='COMPLETED' AND NOT dispute_held AND NOT legal_held AND evidence_purged_at IS NULL FOR UPDATE SKIP LOCKED''')
    for r in purged:
        await db.execute(text('DELETE FROM moderation_evidence_assets WHERE case_id=:id'), {'id': r['id']})
        await db.execute(text("UPDATE moderation_cases SET snapshot='{}'::jsonb,evidence_purged_at=timezone('UTC',now()) WHERE id=:id"), {'id': r['id']})
        await audit(db, r['id'], 'EVIDENCE_PURGED')
    return {'expired': len(expired), 'purged': len(purged)}
