"""Relation portfolios: synthetic uploads and recipient authorization, no S3/OCR calls."""
import json
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, patch

from sqlalchemy import func, select

import app.main
from app.models.talent_verifications import TalentVerificationRequest
from app.services.policy_access_service import enforce_activity_access
from app.routes import talent_verifications as routes
from tests import test_file_access_security as fixtures


class Storage(fixtures.FakeStorage):
    def __init__(self):
        self.uploaded = []
        self.deleted = []
        self.signatures = 0

    def upload_file_bytes(self, key, body, content_type):
        self.uploaded.append(key)
        return {"file_key": key, "url": "https://stale.invalid/never-return"}

    def delete_file(self, key):
        self.deleted.append(key)

    def generate_download_presigned_url(self, key, expires_in=3600):
        self.signatures += 1
        return f"https://fixture.invalid/read/{key}?expires={expires_in}&generation={self.signatures}"


@unittest.skipUnless(fixtures.URL, "Requires disposable localhost file_access_test")
class RelationAttachmentsTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = fixtures.FileAccessTests.asyncTearDown
    verification = fixtures.FileAccessTests.verification
    download = fixtures.FileAccessTests.download

    async def asyncSetUp(self):
        await fixtures.FileAccessTests.asyncSetUp(self)
        # Policy restrictions have separate regressions; keep JWT and file permissions active here.
        app.main.app.dependency_overrides[enforce_activity_access] = lambda: None
        self.storage = Storage()
        self.enterContext(patch.object(routes, "S3FileUtil", return_value=self.storage))
        self.ocr = self.enterContext(patch.object(routes.ocr_processing, "process_attempt", AsyncMock()))
        self.enterContext(patch.object(routes.ocr_processing, "supersede_pending", AsyncMock()))

    def assert_legacy_error(self, response, code):
        # Existing talent routes encode business errors in HTTP 200; authentication uses 401.
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['success'])
        self.assertEqual(response.json()['code'], code)

    async def create(self, urls=None, files=None, **changes):
        data = {"verification_type": "RELATION_BASED", "talent_name": "synthetic portfolio"}
        if urls is not None:
            data["portfolio_urls"] = urls
        data.update(changes)
        if files is None:
            return await self.client.post("/api/users/me/talent-verification-requests",
                                          json=data, headers=self.owner_headers)
        return await self.client.post("/api/users/me/talent-verification-requests",
                                      data={"data": json.dumps(data)}, files=files, headers=self.owner_headers)

    def file(self, name="portfolio.pdf", body=b"%PDF-synthetic", kind="application/pdf"):
        return ("attachment_files", (name, body, kind))

    async def test_url_only_json_remains_compatible(self):
        response = await self.create(urls=["https://portfolio.example/work"])
        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual(data["portfolio_urls"], ["https://portfolio.example/work"])
        self.assertEqual(data["attachment_files"], [])
        self.assertEqual(data["status"], "REQUESTED")
        self.assertTrue(data["share_url_path"])
        self.assertEqual(self.storage.uploaded, [])
        self.ocr.assert_not_awaited()

    async def test_file_only_and_mixed_multipart_reach_logged_in_recipient(self):
        for urls in ([], ["https://portfolio.example/work"]):
            with self.subTest(urls=urls):
                response = await self.create(urls=urls, files=[self.file(), self.file("work.png", b"synthetic-image", "image/png")])
                self.assertEqual(response.status_code, 201, response.text)
                owner = response.json()
                self.assertEqual(len(owner["attachment_files"]), 2)
                self.assertEqual(owner["portfolio_urls"], urls)
                received = await self.client.get(owner["share_url_path"], headers=self.viewer_headers)
                self.assertEqual(received.status_code, 200, received.text)
                shared = received.json()
                self.assertEqual(shared["portfolio_urls"], urls)
                self.assertEqual([f["filename"] for f in shared["attachment_files"]], ["portfolio.pdf", "work.png"])
                self.assertTrue(all("expires=300" in f["url"] for f in shared["attachment_files"]))
                self.assertEqual(received.headers["cache-control"], "no-store")
                self.assertIsNone(shared["share_token"])
                self.assertIsNone(shared["share_url_path"])
                self.assertIsNone(shared["ocr_review_result"])
                self.assertNotIn("stale.invalid", received.text)
                again = await self.client.get(owner["share_url_path"], headers=self.viewer_headers)
                self.assertNotEqual(again.json()["attachment_files"][0]["url"], shared["attachment_files"][0]["url"])
        self.ocr.assert_not_awaited()

    async def test_numeric_id_and_generic_file_api_do_not_grant_recipient_access(self):
        created = (await self.create(files=[self.file()])).json()
        received = await self.client.get(created["share_url_path"], headers=self.viewer_headers)
        self.assertTrue(received.json()["attachment_files"])
        detail = await self.client.get(f'/api/talent-verification-requests/{created["id"]}', headers=self.viewer_headers)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["attachment_files"], [])
        key = created["attachment_files"][0]["key"]
        self.assertEqual((await self.download(key)).status_code, 403)
        self.assertEqual((await self.download(key, self.owner_headers)).status_code, 200)

    async def test_share_requires_login_valid_token_and_live_account(self):
        row = await self.verification(TalentVerificationRequest, "RELATION_BASED")
        path = f"/api/talent-verification-requests/share/{row.share_token}"
        self.assertEqual((await self.client.get(path)).status_code, 401)
        self.assert_legacy_error(await self.client.get(path + "-wrong", headers=self.viewer_headers),
                                 "TALENT_VERIFICATION_REQUEST_NOT_FOUND")
        self.viewer.deleted_at = datetime.utcnow()
        await self.db.flush()
        self.assertEqual((await self.client.get(path, headers=self.viewer_headers)).status_code, 401)

    async def test_cancelled_expired_and_deleted_requests_do_not_share_files(self):
        row = await self.verification(TalentVerificationRequest, "RELATION_BASED")
        path = f"/api/talent-verification-requests/share/{row.share_token}"
        for status in ("CANCELLED", "EXPIRED"):
            row.status = status
            await self.db.flush()
            shared = await self.client.get(path, headers=self.viewer_headers)
            self.assertEqual(shared.status_code, 200)
            self.assertEqual(shared.json()["attachment_files"], [])
            owner = await self.client.get(path, headers=self.owner_headers)
            self.assertTrue(owner.json()["attachment_files"])
        row.deleted_at = datetime.utcnow()
        await self.db.flush()
        self.assert_legacy_error(await self.client.get(path, headers=self.viewer_headers),
                                 "TALENT_VERIFICATION_REQUEST_NOT_FOUND")

    async def test_completed_relation_share_keeps_evidence_but_official_remains_private(self):
        row = await self.verification(TalentVerificationRequest, "RELATION_BASED")
        for status in ("APPROVED", "REJECTED"):
            row.status = status
            await self.db.flush()
            response = await self.client.get(f"/api/talent-verification-requests/share/{row.share_token}", headers=self.viewer_headers)
            self.assertTrue(response.json()["attachment_files"])
            self.assertIsNone(response.json()["ocr_review_result"])
        official = await self.verification(TalentVerificationRequest, "OFFICIAL")
        response = await self.client.get(f"/api/talent-verification-requests/share/{official.share_token}", headers=self.viewer_headers)
        self.assertEqual(response.status_code, 404)

    async def test_file_count_type_empty_and_size_limits(self):
        bad = [([self.file()] * 6, "TOO_MANY_TALENT_VERIFICATION_FILES"),
               ([self.file("work.exe", b"synthetic", "application/octet-stream")], "INVALID_TALENT_VERIFICATION_FILE_TYPE"),
               ([self.file(body=b"")], "EMPTY_TALENT_VERIFICATION_FILE")]
        for files, code in bad:
            with self.subTest(code=code):
                response = await self.create(files=files)
                self.assert_legacy_error(response, code)
        with patch.object(routes, "MAX_VERIFICATION_FILE_SIZE", 4):
            response = await self.create(files=[self.file(body=b"12345")])
            self.assert_legacy_error(response, "TALENT_VERIFICATION_FILE_TOO_LARGE")
        self.assertEqual(self.storage.uploaded, [])

    async def test_partial_upload_failure_deletes_new_files(self):
        response = await self.create(files=[self.file(), self.file("work.exe", b"synthetic", "application/octet-stream")])
        self.assert_legacy_error(response, "INVALID_TALENT_VERIFICATION_FILE_TYPE")
        self.assertEqual(self.storage.deleted, self.storage.uploaded)
        self.assertEqual(len(self.storage.deleted), 1)

    async def test_reference_validation_precedes_upload_and_persistence_failure_cleans_files(self):
        response = await self.create(files=[self.file()], user_talent_id=999999)
        self.assert_legacy_error(response, "USER_TALENT_NOT_FOUND")
        self.assertEqual(self.storage.uploaded, [])
        with patch.object(self.db, "commit", AsyncMock(side_effect=RuntimeError("synthetic commit failure"))):
            with self.assertRaisesRegex(RuntimeError, "synthetic commit failure"):
                await self.create(files=[self.file()])
        self.assertEqual(self.storage.deleted, self.storage.uploaded)
        count = (await self.db.execute(select(func.count()).select_from(TalentVerificationRequest))).scalar_one()
        self.assertEqual(count, 0)

    async def test_official_file_submission_keeps_ocr_and_owner_only_visibility(self):
        async def approve(db, request, **kwargs):
            request.status = 'APPROVED'
            request.ocr_review_result = {'status': 'APPROVED', 'private': 'synthetic-only'}
        self.ocr.side_effect = approve
        response = await self.create(files=[self.file()], verification_type='OFFICIAL')
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()['status'], 'APPROVED')
        self.assertTrue(response.json()['attachment_files'])
        self.assertIsNone(response.json()['share_token'])
        self.ocr.assert_awaited_once()
        other = await self.client.get(f'/api/talent-verification-requests/{response.json()["id"]}',
                                      headers=self.viewer_headers)
        self.assertEqual(other.status_code, 404)

    async def test_official_file_requirement_and_meta_limits_remain(self):
        response = await self.create(verification_type="OFFICIAL")
        self.assert_legacy_error(response, "TALENT_VERIFICATION_FILE_REQUIRED")
        meta = await self.client.get("/api/talent-verification-requests/meta", headers=self.owner_headers)
        self.assertEqual(meta.status_code, 200)
        self.assertEqual((meta.json()["max_file_count"], meta.json()["max_file_size_mb"], meta.json()["max_portfolio_url_count"]), (5, 15, 5))
