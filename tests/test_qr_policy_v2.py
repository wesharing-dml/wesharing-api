"""QR-only time policy, reason compatibility and authenticated result recovery."""
import unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import select,text
from app.routes import events
from app.schemas.events import EventQrCheckInRequest,EventQrCheckInStatusRequest
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_participants import EventParticipant
from tests import test_qr_onsite_participation as fixtures


class QrTimePolicyTests(unittest.TestCase):
    def test_exact_one_hour_window_across_kst_midnight(self):
        kst=timezone(timedelta(hours=9))
        for hour,minute in [(0,30),(8,0),(14,0),(23,30)]:
            start=datetime(2026,11,20,hour,minute,tzinfo=kst).astimezone(timezone.utc).replace(tzinfo=None)
            event=SimpleNamespace(activity_start_at=start,activity_end_at=start+timedelta(hours=2),early_ended_at=None,proposer_id=1,lifecycle_status='PAYMENT_COMPLETED')
            window=events._qr_time_bounds(event)
            self.assertEqual(window,(start-timedelta(hours=1),start+timedelta(hours=2)))
            for instant,reason in [(window[0]-timedelta(microseconds=1),'CHECKIN_NOT_OPEN'),(window[0],None),(window[1]-timedelta(microseconds=1),None),(window[1],'EVENT_ENDED')]:
                with self.subTest(hour=hour,now=instant),patch.object(events,'_now_utc_naive',return_value=instant):
                    if reason:
                        with self.assertRaises(HTTPException) as caught:events._assert_qr_event_available(event,2,'ko')
                        self.assertEqual(caught.exception.detail['code'],'EVENT_CHECKIN_NOT_AVAILABLE')
                        self.assertEqual(caught.exception.detail['reason_code'],reason)
                        self.assertEqual(datetime.fromisoformat(caught.exception.detail['checkin_available_at']).replace(tzinfo=None),window[0])
                    else:events._assert_qr_event_available(event,2,'ko')
            # Admission does not alter reservation or occupancy timestamps.
            self.assertEqual(event.activity_start_at,start)

    def test_early_end_cancel_and_not_ready_reasons(self):
        now=datetime(2026,11,20,5)
        event=SimpleNamespace(activity_start_at=now-timedelta(minutes=5),activity_end_at=now+timedelta(hours=1),early_ended_at=now,proposer_id=1,lifecycle_status='EVENT_IN_PROGRESS')
        with patch.object(events,'_now_utc_naive',return_value=now):
            for state,reason in [('EVENT_IN_PROGRESS','EVENT_ENDED'),('CANCELLED','EVENT_CANCELLED'),('REJECTED','EVENT_CANCELLED')]:
                event.lifecycle_status=state
                with self.assertRaises(HTTPException) as caught:events._assert_qr_event_available(event,2,'ko')
                self.assertEqual(caught.exception.detail['reason_code'],reason)
            event.early_ended_at=None;event.lifecycle_status='PAYMENT_PENDING'
            with self.assertRaises(HTTPException) as caught:events._assert_qr_event_available(event,2,'ko')
            self.assertEqual(caught.exception.detail['reason_code'],'EVENT_STATUS_NOT_READY')


class QrRecoveryTests(fixtures.QrOnsiteParticipationTests):
    async def status(self,*,user=None,body=None):
        return await events.get_qr_checkin_status(body or EventQrCheckInStatusRequest(qr_token=self.qr.qr_token),{'user_id':(user or self.visitor).id},self.db)

    async def test_distinct_invalid_expired_revoked_keep_legacy_code(self):
        self.qr.expires_at=datetime.utcnow()-timedelta(seconds=1)
        for token,active,reason in [('unknown_synthetic_token',True,'QR_INVALID'),(self.qr.qr_token,True,'QR_EXPIRED'),(self.qr.qr_token,False,'QR_REVOKED')]:
            self.qr.is_active=active
            await self.db.commit()
            with self.assertRaises(HTTPException) as caught:await self.checkin(request=EventQrCheckInRequest(qr_token=token))
            self.assertEqual(caught.exception.detail['code'],'QR_NOT_FOUND')
            self.assertEqual(caught.exception.detail['reason_code'],reason)
            self.assertNotIn(token,str(caught.exception.detail))
        self.did.assert_not_awaited()

    async def test_duplicate_returns_existing_time_and_skips_external_reverification(self):
        first=await self.checkin()
        second=await self.checkin()
        self.assertFalse(first.already_checked_in)
        self.assertTrue(second.already_checked_in)
        self.assertEqual(first.checked_in_at,second.checked_in_at)
        self.assertEqual(await self.rows_count(EventAttendanceLog),1)
        self.did.assert_awaited_once()
        self.push.assert_awaited_once()

    async def test_read_only_status_survives_qr_expiry_revocation_and_event_end(self):
        first=await self.checkin()
        self.qr.expires_at=datetime.utcnow()-timedelta(seconds=1)
        self.qr.is_active=False
        self.event.lifecycle_status='EVENT_COMPLETED'
        await self.db.commit()
        self.did.reset_mock();self.push.reset_mock()
        before=(await self.rows_count(EventAttendanceLog),await self.rows_count(EventParticipant))
        result=await self.status()
        self.assertEqual(result.status,'CHECKED_IN')
        self.assertTrue(result.already_checked_in)
        self.assertEqual(result.checked_in_at.replace(tzinfo=None),first.checked_in_at)
        self.assertEqual(before,(await self.rows_count(EventAttendanceLog),await self.rows_count(EventParticipant)))
        self.assertFalse(self.db.new);self.assertFalse(self.db.dirty)
        self.did.assert_not_awaited();self.push.assert_not_awaited()

    async def test_status_never_returns_another_members_attendance(self):
        await self.checkin()
        r=await self.status(user=self.other)
        self.assertEqual(r.status,'NOT_CHECKED_IN')
        self.assertIsNone(r.attendance_id);self.assertIsNone(r.checked_in_at)
        r=await self.status(user=self.other,body=EventQrCheckInStatusRequest(event_id=self.event.id))
        self.assertEqual(r.status,'UNKNOWN');self.assertIsNone(r.event_id)

    async def test_event_id_only_recovers_own_result_when_qr_context_lost(self):
        await self.checkin()
        r=await self.status(body=EventQrCheckInStatusRequest(event_id=self.event.id))
        self.assertEqual(r.status,'CHECKED_IN')
        r=await self.status(body=EventQrCheckInStatusRequest(event_id=self.event.id+1,qr_token=self.qr.qr_token))
        self.assertEqual(r.status,'UNKNOWN')

    async def test_unknown_qr_does_not_assert_request_failed(self):
        r=await self.status(body=EventQrCheckInStatusRequest(qr_token='unknown_synthetic_token'))
        self.assertEqual(r.status,'UNKNOWN')
        self.assertIsNone(r.event_id)
        self.assertEqual(await self.rows_count(EventAttendanceLog),0)
        self.did.assert_not_awaited()

    async def test_existing_participant_at_full_capacity_still_checks_in(self):
        await self.participant(participant_count=3)
        r=await self.checkin()
        self.assertFalse(r.participant_created)
        self.assertFalse(r.already_checked_in)

    async def test_cancelled_and_rejected_participation_reasons(self):
        p=await self.participant(application_status='CANCELLED')
        for status,reason in [('CANCELLED','APPLICATION_CANCELLED'),('REJECTED','APPLICATION_REJECTED')]:
            p.application_status=status;await self.db.commit()
            with self.assertRaises(HTTPException) as caught:await self.checkin()
            self.assertEqual(caught.exception.detail['code'],'EVENT_PARTICIPATION_NOT_ACTIVE')
            self.assertEqual(caught.exception.detail['reason_code'],reason)

    async def test_checked_out_result_does_not_look_like_current_checkin(self):
        await self.checkin()
        row=(await self.db.execute(select(EventAttendanceLog))).scalar_one()
        row.status='CHECKED_OUT';row.checked_out_at=datetime.utcnow();await self.db.commit()
        r=await self.status()
        self.assertEqual(r.status,'CHECKED_OUT')
        self.assertFalse(r.already_checked_in)
        self.assertIsNotNone(r.checked_in_at);self.assertIsNotNone(r.checked_out_at)
