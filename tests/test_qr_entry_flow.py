"""QR landing, read-only preview, and authoritative final check-in regression."""
import base64
import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from sqlalchemy import text

from app.config.db import get_async_db
from app.main import app
from app.routes.users import get_user_from_token
from app.routes import events, qr_entry
from app.config.brand import brand
from app.models.event_attendance_logs import EventAttendanceLog
from app.models.event_participants import EventParticipant
from app.schemas.events import EventQrCheckInRequest
from app.middlewares.request_logging import _sanitize_body, _sanitize_query_string
from starlette.requests import Request
from tests import test_qr_onsite_participation as fixtures


class QrLandingTests(unittest.IsolatedAsyncioTestCase):
    async def test_public_landing_has_no_tracking_or_automatic_checkin(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://qr-test') as client:
            r = await client.get('/entry/check-in')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['cache-control'], 'no-store')
        self.assertEqual(r.headers['referrer-policy'], 'no-referrer')
        self.assertIn("frame-ancestors 'none'", r.headers['content-security-policy'])
        script = r.text.split('<script>', 1)[1].split('</script>', 1)[0]
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn('sha256-' + digest, r.headers['content-security-policy'])
        for forbidden in ['localStorage', 'sessionStorage', 'fetch(', 'setTimeout(', 'wesharing://']:
            self.assertNotIn(forbidden, script)
        self.assertIn('history.replaceState', script)
        self.assertIn('현장 QR을 다시 스캔해주세요', r.text)
        self.assertIn('운영 앱 설치용', r.text)

    async def test_brand_values_and_store_urls_come_from_config(self):
        with patch.object(brand, 'NAME_KO', '파트너'), patch.object(brand, 'IOS_APP_STORE_ID', '123'), \
                patch.object(brand, 'QR_IOS_STORE_URL', 'https://apps.example.invalid/ios'), \
                patch.object(brand, 'QR_ANDROID_STORE_URL', 'https://apps.example.invalid/android'), \
                patch.object(brand, 'ANDROID_PACKAGE_NAME', 'com.partner.app'), \
                patch.object(qr_entry.config, 'APP_DEEP_LINK_SCHEME', 'partner'), patch.object(qr_entry.config, 'ENV_PROFILE', 'prod'):
            html = (await qr_entry.qr_entry_page()).body.decode()
        self.assertIn('<title>파트너 체크인 안내</title>', html)
        self.assertIn('href="https://apps.example.invalid/ios"', html)
        self.assertIn('href="https://apps.example.invalid/android"', html)
        self.assertIn('content="app-id=123"', html)
        self.assertIn('const appScheme = "partner";', html)
        self.assertIn('const androidPackage = "com.partner.app";', html)
        self.assertNotIn('__', html.split('<body>', 1)[1].replace('__proto__', ''))

    async def test_store_banner_is_tokenless_and_hidden_in_dev(self):
        for profile, visible in [('dev', False), ('stage', True)]:
            with patch.object(qr_entry.config, 'ENV_PROFILE', profile):
                response = await qr_entry.qr_entry_page()
            html = response.body.decode()
            self.assertEqual('name="apple-itunes-app"' in html, visible)
            self.assertNotIn('app-argument=', html)
            self.assertNotIn('__SMART_APP_BANNER__', html)

    def test_custom_scheme_and_legacy_qr_only_extract_from_allowed_urls(self):
        token = 'synthetic_qr_token_20261124'
        for value in [token, 'wesharing://entry/check-in?qr_token='+token,
                      '/api/events/runtime/qr-checkin?qr_token='+token,
                      json.dumps({'scan_endpoint':'/api/events/runtime/qr-checkin?qr_token='+token})]:
            self.assertEqual(events._extract_qr_token(value), token)
        with patch.object(qr_entry.config, 'QR_ENTRY_BASE_URL', 'https://qr.example.invalid'):
            self.assertEqual(events._extract_qr_token('https://qr.example.invalid/entry/check-in#qr_token='+token), token)
            self.assertEqual(events._extract_qr_token('https://legacy.example.invalid/entry/check-in#qr_token='+token), '')
            with patch.object(brand, 'QR_LEGACY_ENTRY_URLS', ('https://legacy.example.invalid/entry/check-in',)):
                self.assertEqual(events._extract_qr_token('https://legacy.example.invalid/entry/check-in#qr_token='+token), token)
        for value in ['https://outside.invalid/entry/check-in#qr_token='+token,
                      'https://outside.invalid/entry/check-in?qr_token='+token,
                      'wesharing://outside/check-in?qr_token='+token,
                      'wesharing://entry/check-in?qr_token='+token+'&qr_token=other',
                      'wesharing://entry/check-in?qr_token='+token+'#unexpected',
                      '//outside.invalid/api/events/runtime/qr-checkin?qr_token='+token]:
            self.assertEqual(events._extract_qr_token(value), '')

    async def test_query_token_and_redirect_are_never_reflected(self):
        self.enterContext(patch.object(brand, 'ANDROID_PACKAGE_NAME', 'com.partner.app'))
        self.enterContext(patch.object(brand, 'ANDROID_SHA256_CERT_FINGERPRINTS', ('AA:BB',)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://qr-test') as client:
            r = await client.get('/entry/check-in?qr_token=synthetic-secret&redirect=https://example.invalid')
            android = await client.get('/.well-known/assetlinks.json')
            ios = await client.get('/.well-known/apple-app-site-association')
        self.assertNotIn('synthetic-secret', r.text)
        self.assertNotIn('example.invalid', r.text)
        self.assertEqual(android.status_code, 200)
        self.assertEqual(android.json()[0]['target']['package_name'], 'com.partner.app')
        self.assertIn('/entry/*', ios.json()['applinks']['details'][0]['paths'])

    async def test_unauthenticated_preview_and_checkin_require_login(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://qr-test') as client:
            for suffix in ['', '/preview', '/status']:
                r = await client.post('/api/events/runtime/qr-checkin' + suffix, json={'qr_token':'synthetic-secret'})
                self.assertEqual(r.status_code, 401, r.text)
                self.assertEqual(r.headers['cache-control'], 'no-store')
                self.assertNotIn('synthetic-secret', r.text)

    def test_qr_logging_redaction_and_https_configuration(self):
        payload = {'qr_token':'private', 'qr_content':'private', 'nested':{'token':'private'}}
        self.assertNotIn('private', json.dumps(_sanitize_body(payload)))
        request = Request({'type':'http','query_string':b'qr_token=private&token=private'})
        self.assertNotIn('private', _sanitize_query_string(request))
        with patch.object(qr_entry.config, 'QR_ENTRY_BASE_URL', 'https://dev.example.invalid'):
            self.assertEqual(qr_entry.qr_entry_link(), 'https://dev.example.invalid/entry/check-in')
        for base in ['http://dev.example.invalid', 'https://dev.example.invalid?bad=1', 'https://user:password@dev.example.invalid']:
            with patch.object(qr_entry.config, 'QR_ENTRY_BASE_URL', base):
                self.assertIsNone(qr_entry.qr_entry_link())


class QrPreviewIntegrationTests(fixtures.QrOnsiteParticipationTests):
    async def preview(self):
        return await events.preview_qr_checkin_event(EventQrCheckInRequest(qr_token=self.qr.qr_token), {'user_id':self.visitor.id}, self.db)

    async def test_api_domain_qr_and_custom_scheme_checkin(self):
        with patch.object(events.config, 'QR_ENTRY_BASE_URL', 'https://api-dev.wesharing.co.kr'):
            qr = await events.get_event_runtime_qr(event_id=self.event.id, expires_minutes=180,
                refresh=False, user_data={'user_id':self.host.id}, db=self.db)
            self.assertEqual(qr.qr_app_link, 'https://api-dev.wesharing.co.kr/entry/check-in#qr_token='+self.qr.qr_token)
            result = await self.checkin(request=EventQrCheckInRequest(qr_token='wesharing://entry/check-in?qr_token='+self.qr.qr_token))
            self.assertFalse(result.already_checked_in)
            self.assertEqual(await self.rows_count(EventAttendanceLog), 1)

    async def test_preview_does_not_join_checkin_notify_or_call_did(self):
        r = await self.preview()
        self.assertEqual(r.event_id, self.event.id)
        self.assertTrue(r.requires_confirmation)
        self.assertTrue(r.requires_checkin_request)
        self.assertFalse(r.already_checked_in)
        self.assertEqual(await self.rows_count(EventParticipant), 0)
        self.assertEqual(await self.rows_count(EventAttendanceLog), 0)
        self.assertEqual((await self.db.execute(text('SELECT count(*) FROM moderation_audits'))).scalar_one(), 0)
        self.assertFalse(self.db.new)
        self.assertFalse(self.db.dirty)
        self.did.assert_not_awaited()
        self.push.assert_not_awaited()

    async def test_final_post_rejects_expiration_after_preview(self):
        await self.preview()
        self.qr.expires_at = datetime.utcnow() - timedelta(seconds=1)
        await self.db.commit()
        await self.assert_denied('QR_NOT_FOUND')

    async def test_final_post_rejects_capacity_change_after_preview(self):
        await self.preview()
        self.event.expected_participants = 0
        await self.db.commit()
        await self.assert_denied('EVENT_PARTICIPANT_LIMIT_EXCEEDED')

    async def test_final_post_rejects_ended_event_after_preview(self):
        await self.preview()
        self.event.lifecycle_status = 'EVENT_COMPLETED'
        await self.db.commit()
        await self.assert_denied('EVENT_CHECKIN_NOT_AVAILABLE')

    async def test_duplicate_and_preview_do_not_store_raw_qr_in_attendance(self):
        await self.checkin()
        result = await self.preview()
        self.assertTrue(result.already_checked_in)
        self.assertFalse(result.requires_confirmation)
        await self.checkin()
        self.assertEqual(await self.rows_count(EventAttendanceLog), 1)
        row = (await self.db.execute(__import__('sqlalchemy').select(EventAttendanceLog))).scalar_one()
        self.assertNotIn('qr_token', row.metadata_json)
        self.assertEqual(row.metadata_json['qr_code_id'], self.qr.id)

    async def test_dev_https_qr_link_and_legacy_link_both_parse(self):
        with patch.object(events.config, 'QR_ENTRY_BASE_URL', 'https://dev.example.invalid'):
            qr = await events.get_event_runtime_qr(event_id=self.event.id, expires_minutes=180, refresh=False, user_data={'user_id':self.host.id}, db=self.db)
            self.assertTrue(qr.qr_app_link.startswith('https://dev.example.invalid/entry/check-in#qr_token='))
            self.assertEqual(events._extract_qr_token(qr.qr_app_link), self.qr.qr_token)
            self.assertEqual(events._extract_qr_token('https://wesharing.co.kr/entry/check-in#qr_token='+self.qr.qr_token), self.qr.qr_token)

    async def test_preview_http_validation_never_echoes_raw_qr(self):
        async def database():
            yield self.db
        app.dependency_overrides[get_async_db] = database
        app.dependency_overrides[get_user_from_token] = lambda: {'user_id':self.visitor.id}
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://qr-test') as client:
                r = await client.post('/api/events/runtime/qr-checkin/preview', json={'qr_token':{'secret':'synthetic-secret'}})
                self.assertNotIn('synthetic-secret', r.text)
                self.assertEqual(r.headers['cache-control'], 'no-store')
                r = await client.post('/api/events/runtime/qr-checkin/preview', json={'qr_token':self.qr.qr_token})
                self.assertTrue(r.json()['requires_confirmation'], r.text)
                self.assertNotIn(self.qr.qr_token, r.text)
        finally:
            app.dependency_overrides.clear()

    async def test_legacy_schedule_preview_has_explicit_utc_offset(self):
        now = datetime.now(timezone(timedelta(hours=9)))
        start, finish = now-timedelta(minutes=5), now+timedelta(hours=1)
        self.event.activity_start_at = self.event.activity_end_at = None
        self.event.activity_date, self.event.activity_end_date = start.date().isoformat(), finish.date().isoformat()
        self.event.start_time, self.event.end_time = start.strftime('%H:%M'), finish.strftime('%H:%M')
        await self.db.commit()
        response = await self.preview()
        self.assertEqual(response.starts_at.utcoffset(), timedelta(0))
        self.assertEqual(response.ends_at.utcoffset(), timedelta(0))
        self.assertTrue(response.model_dump(mode='json')['starts_at'].endswith('Z'))

    async def test_full_url_legacy_body_and_authenticated_http_recovery(self):
        async def database():
            yield self.db
        app.dependency_overrides[get_async_db] = database
        app.dependency_overrides[get_user_from_token] = lambda: {'user_id':self.visitor.id}
        try:
            with patch.object(events.config, 'QR_ENTRY_BASE_URL', 'https://dev.example.invalid'):
                body={'qr_token':'https://dev.example.invalid/entry/check-in#qr_token='+self.qr.qr_token}
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://qr-test') as client:
                    first=await client.post('/api/events/runtime/qr-checkin',json=body)
                    self.assertEqual(first.status_code,200,first.text)
                    self.assertEqual(first.json()['status'],'CHECKED_IN',first.text)
                    self.qr.is_active=False
                    self.qr.expires_at=datetime.utcnow()-timedelta(seconds=1)
                    await self.db.commit()
                    status=await client.post('/api/events/runtime/qr-checkin/status',json=body)
                    self.assertEqual(status.status_code,200,status.text)
                    self.assertEqual(status.headers['cache-control'],'no-store')
                    self.assertEqual(status.json()['status'],'CHECKED_IN',status.text)
                    self.assertTrue(status.json()['already_checked_in'])
                    self.assertNotIn(self.qr.qr_token,status.text)
                    self.assertNotIn(self.qr.qr_token,first.text)
                    self.did.assert_awaited_once()
                    self.assertEqual(await self.rows_count(EventAttendanceLog),1)
        finally:
            app.dependency_overrides.clear()
