"""Security and image compatibility tests; only a disposable localhost PostgreSQL."""

import os
import unittest
import uuid
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.main
from app.config.db import get_async_db
from app.models import Base
from app.models.event_reviews import EventReview
from app.models.events import Event
from app.models.space_images import SpaceImage
from app.models.space_verifications import SpaceVerificationRequest
from app.models.spaces import Space
from app.models.talent_verifications import TalentVerificationRequest
from app.models.users import User
from app.routes import files, space_verifications, talent_verifications, users
from app.services import file_access_service as access
from app.services.moderation_visibility_service import read_policy
from app.utils.file_util import S3FileUtil

URL = os.getenv("FILE_ACCESS_TEST_DATABASE_URL")


class FileKeyTests(unittest.TestCase):
    def test_invalid_keys_and_upload_paths_are_rejected(self):
        for key in [
            "provider_documents/1/a.pdf",
            "files/../a.jpg",
            "files/images//a.jpg",
            "files/images/a\x00.jpg",
            "files/images/a\\b.jpg",
            "https://evil.example/files/a.jpg",
            "https://[invalid/files/a.jpg",
            "https://example.com:invalid/files/a.jpg",
        ]:
            with self.subTest(key=repr(key)), self.assertRaises(HTTPException):
                access.file_key(key)
        for name, kind in [("../a.jpg", "images"), ("a.jpg", "../images"), ("a.jpg", "space_verification"), ("a.jpg", "users")]:
            with self.assertRaises(HTTPException):
                access.upload_parameters(name, kind)

    def test_exact_reference_matching_does_not_trust_notes_or_substrings(self):
        key = "files/images/one.jpg"
        self.assertFalse(access.references({"note": key}, key))
        self.assertFalse(access.references([key + ".other"], key))
        self.assertTrue(access.references({"checkout": {"images": [{"key": key}]}}, key))


class FakeStorage:
    generate_file_key = S3FileUtil.generate_file_key

    def generate_upload_presigned_url(self, key):
        return {"presigned_url": "https://fixture.invalid/upload/" + key}

    def generate_download_presigned_url(self, key, expires_in=3600):
        return f"https://fixture.invalid/read/{key}?expires={expires_in}"


@unittest.skipUnless(URL, "Requires disposable local file_access_test database")
class FileAccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        parsed = make_url(URL)
        if parsed.host not in {"127.0.0.1", "localhost"} or parsed.database != "file_access_test":
            raise RuntimeError("Only isolated localhost file_access_test is allowed")
        self.engine = create_async_engine(URL, hide_parameters=True)
        async with self.engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(text("CREATE TABLE IF NOT EXISTS moderation_visibility(target_type text,target_id bigint,hidden boolean)"))
            await conn.execute(text("CREATE TABLE IF NOT EXISTS user_blocks(blocker_user_id bigint,blocked_user_id bigint,ended_at timestamp)"))
        self.connection = await self.engine.connect()
        self.transaction = await self.connection.begin()
        self.db = AsyncSession(bind=self.connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        self.read_token = read_policy.set(None)
        self.owner = User(nickname="owner fixture", status="ACTIVE")
        self.viewer = User(nickname="viewer fixture", status="ACTIVE")
        self.db.add_all([self.owner, self.viewer])
        await self.db.flush()
        self.space = Space(
            space_id="file-fixture-" + uuid.uuid4().hex,
            name="fixture",
            space_type="실내",
            address="fixture",
            owner_id=f"u_{self.owner.id}",
            status="completed",
            amenities={},
            accessibility={},
            sensors={},
            rating=0,
        )
        self.db.add(self.space)
        await self.db.flush()
        self.event = Event(space_id=self.space.id, proposer_id=self.owner.id, activity_date="2026-10-19", title="fixture", expected_participants=2)
        self.db.add(self.event)
        await self.db.flush()

        async def database():
            yield self.db

        app.main.app.dependency_overrides[get_async_db] = database
        for module in [files, space_verifications, talent_verifications]:
            self.enterContext(patch.object(module, "S3FileUtil", FakeStorage))
        self.enterContext(patch("app.middlewares.auth.AuthMiddleware._verify_did_token", new_callable=AsyncMock, return_value=None))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app.main.app), base_url="http://fixture")
        self.owner_headers = {"Authorization": "Bearer " + users.generate_jwt_token(self.owner.id, "fixture@example.invalid")}
        self.viewer_headers = {"Authorization": "Bearer " + users.generate_jwt_token(self.viewer.id, "fixture@example.invalid")}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.main.app.dependency_overrides.clear()
        await self.db.close()
        await self.transaction.rollback()
        await self.connection.close()
        await self.engine.dispose()
        read_policy.reset(self.read_token)

    async def download(self, key, headers=None):
        return await self.client.post("/api/files/get_url", json={"key": key}, headers=headers or self.viewer_headers)

    async def verification(self, model, kind="OFFICIAL", key="files/images/private-fixture.pdf"):
        kw = {
            "requester_user_id": self.owner.id,
            "verification_type": kind,
            "status": "REQUESTED",
            "attachment_files": [{"key": key, "url": "https://stale.invalid/secret", "content_type": "application/pdf"}],
            "ocr_review_result": {"private": "synthetic-ocr-only"},
        }
        if model is SpaceVerificationRequest:
            kw["space_id"] = self.space.id
        else:
            kw.update(talent_name="fixture", share_token=uuid.uuid4().hex)
        row = model(**kw)
        self.db.add(row)
        await self.db.flush()
        return row

    async def test_both_file_routes_reject_missing_invalid_and_refresh_credentials(self):
        refresh = users.generate_jwt_token(self.owner.id, "fixture@example.invalid", "refresh")
        expired = users.generate_jwt_token(self.owner.id, "fixture@example.invalid", expires_at=datetime.utcnow() - timedelta(seconds=1))
        for headers in [{}, {"Authorization": "Bearer invalid"}, {"Authorization": "Bearer " + refresh},
                        {"Authorization": "Bearer " + expired}]:
            for path, payload in [
                ("/api/files", {"file_name": "photo.jpg", "file_type": "images"}),
                ("/api/files/", {"file_name": "photo.jpg", "file_type": "images"}),
                ("/api/files/get_url", {"key": "files/images/fixture.jpg"}),
                ("/api/files/get_url/", {"key": "files/images/fixture.jpg"}),
            ]:
                response = await self.client.post(path, json=payload, headers=headers)
                self.assertEqual(response.status_code, 401, response.text)
                self.assertNotIn("location", response.headers)

    async def test_deleted_account_cannot_sign_urls(self):
        self.owner.deleted_at = datetime.utcnow()
        await self.db.flush()
        response = await self.client.post("/api/files/", json={"file_name": "photo.jpg"}, headers=self.owner_headers)
        self.assertEqual(response.status_code, 401)

    async def test_upload_keeps_legacy_contract_and_binds_user_namespace(self):
        response = await self.client.post("/api/files/", json={"file_name": "photo.jpg", "file_type": "images"}, headers=self.owner_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn(f"files/users/{self.owner.id}/images/", response.json()["url"])
        invalid = await self.client.post("/api/files/", json={"file_name": "../photo.jpg", "file_type": "images"}, headers=self.owner_headers)
        self.assertEqual(invalid.status_code, 422)

    async def test_upload_both_slash_forms_avoid_redirect_and_keep_authorization(self):
        for scheme in ("http", "https"):
            for path in ("/api/files", "/api/files/"):
                with self.subTest(scheme=scheme, path=path):
                    response = await self.client.post(scheme + "://fixture" + path,
                        json={"file_name": "signature.png", "file_type": "images"},
                        headers=self.owner_headers, follow_redirects=False)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertNotIn("location", response.headers)
                    self.assertFalse(response.history)
                    self.assertEqual(set(response.json()), {"success", "error", "url"})
                    self.assertTrue(response.json()["success"])
                    self.assertIn(f"files/users/{self.owner.id}/images/", response.json()["url"])
                    self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_download_both_slash_forms_keep_ownership_checks_without_redirect(self):
        key = f"files/users/{self.owner.id}/images/20261028/uuid/signature.png"
        for path in ("/api/files/get_url", "/api/files/get_url/"):
            for headers, status in ((self.owner_headers, 200), (self.viewer_headers, 403)):
                with self.subTest(path=path, status=status):
                    response = await self.client.post(path, json={"key": key}, headers=headers, follow_redirects=False)
                    self.assertEqual(response.status_code, status, response.text)
                    self.assertNotIn("location", response.headers)

    async def test_aliases_keep_deleted_user_and_invalid_upload_checks(self):
        for path in ("/api/files", "/api/files/"):
            bad = await self.client.post(path, json={"file_name": "../signature.png", "file_type": "images"},
                                         headers=self.owner_headers, follow_redirects=False)
            self.assertEqual(bad.status_code, 422, bad.text)
            invalid_schema = await self.client.post(path,
                json={"file_name": {"private": "synthetic-private-value"}}, headers=self.owner_headers,
                follow_redirects=False)
            self.assertEqual(invalid_schema.status_code, 422, invalid_schema.text)
            self.assertNotIn("synthetic-private-value", invalid_schema.text)
            self.assertTrue(all("input" not in detail for detail in invalid_schema.json()["detail"]))
        self.owner.deleted_at = datetime.utcnow()
        await self.db.flush()
        for path in ("/api/files", "/api/files/"):
            response = await self.client.post(path, json={"file_name": "signature.png", "file_type": "images"},
                                              headers=self.owner_headers, follow_redirects=False)
            self.assertEqual(response.status_code, 401, response.text)
            self.assertNotIn("location", response.headers)

    async def test_unattached_owned_upload_is_allowed_but_other_and_unknown_files_are_denied(self):
        own = f"files/users/{self.owner.id}/images/20261019/uuid/photo.jpg"
        self.assertEqual((await self.download(own, self.owner_headers)).status_code, 200)
        for key in [own, "files/images/unknown.jpg", "files/trust-proof-packages/space/1/receipt.pdf"]:
            response = await self.download(key)
            self.assertEqual(response.status_code, 403, response.text)

    async def test_legacy_and_new_space_images_remain_visible_to_other_members(self):
        for key in ["files/images/20260101/uuid/legacy.jpg", f"files/users/{self.owner.id}/space_image/20261019/uuid/new.jpg"]:
            self.db.add(SpaceImage(space_id=self.space.id, type="image", key=key, sort=0))
            await self.db.flush()
            response = await self.download(key)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_encoded_korean_profile_url_and_review_images_remain_visible(self):
        key = "files/images/20260101/uuid/사진.jpg"
        self.owner.profile_image = (
            f"https://{access.config.AWS_S3_BUCKET_NAME}.s3.ap-northeast-2.amazonaws.com/files/images/20260101/uuid/%EC%82%AC%EC%A7%84.jpg"
        )
        review_key = "files/images/20260101/uuid/review.jpg"
        review = EventReview(
            event_id=self.event.id, user_id=self.owner.id, overall_experience_rating=5, space_suitability="good_fit", review_images=[review_key]
        )
        self.db.add(review)
        await self.db.flush()
        for image in [key, review_key]:
            self.assertEqual((await self.download(image)).status_code, 200)

    async def test_nonpublic_or_deleted_space_images_are_not_public(self):
        key = "files/images/20260101/uuid/draft.jpg"
        self.db.add(SpaceImage(space_id=self.space.id, type="image", key=key, sort=0))
        self.space.status = "draft"
        await self.db.flush()
        self.assertEqual((await self.download(key)).status_code, 403)
        self.assertEqual((await self.download(key, self.owner_headers)).status_code, 200)
        self.space.deleted_at = datetime.utcnow()
        await self.db.flush()
        self.assertEqual((await self.download(key, self.owner_headers)).status_code, 403)

    async def test_hidden_profile_hidden_review_and_personal_block_deny_images(self):
        profile_key = "files/images/uuid/profile.jpg"
        review_key = "files/images/uuid/review.jpg"
        self.owner.profile_image = profile_key
        review = EventReview(
            event_id=self.event.id, user_id=self.owner.id, overall_experience_rating=5, space_suitability="good_fit", review_images=[review_key]
        )
        self.db.add(review)
        await self.db.flush()
        await self.db.execute(
            text("INSERT INTO moderation_visibility VALUES('PROFILE',:owner,true),('EVENT_REVIEW',:review,true)"),
            {"owner": self.owner.id, "review": review.id},
        )
        for key in [profile_key, review_key]:
            self.assertEqual((await self.download(key)).status_code, 403)
        await self.db.execute(text("DELETE FROM moderation_visibility"))
        await self.db.execute(text("INSERT INTO user_blocks VALUES(:viewer,:owner,NULL)"), {"viewer": self.viewer.id, "owner": self.owner.id})
        for key in [profile_key, review_key]:
            self.assertEqual((await self.download(key)).status_code, 403)

    async def test_private_legacy_reference_cannot_be_laundered_through_public_content(self):
        key = "files/images/uuid/private.pdf"
        await self.verification(SpaceVerificationRequest, key=key)
        self.db.add(SpaceImage(space_id=self.space.id, type="image", key=key, sort=0))
        await self.db.flush()
        self.assertEqual((await self.download(key)).status_code, 403)
        self.assertEqual((await self.download(key, self.owner_headers)).status_code, 200)

    async def test_other_users_owned_upload_cannot_be_published_by_changing_my_profile(self):
        key = f"files/users/{self.owner.id}/images/20261019/uuid/secret.jpg"
        self.viewer.profile_image = key
        await self.db.flush()
        self.assertEqual((await self.download(key)).status_code, 403)

    async def test_official_documents_are_owner_only_for_detail_latest_and_lists(self):
        space = await self.verification(SpaceVerificationRequest)
        talent = await self.verification(TalentVerificationRequest, key="files/images/uuid/talent.pdf")
        for path in [
            f"/api/space-verification-requests/{space.id}",
            f"/api/spaces/{self.space.id}/verification-requests/latest",
            f"/api/talent-verification-requests/{talent.id}",
            f"/api/talent-verification-requests/share/{talent.share_token}",
        ]:
            denied = await self.client.get(path, headers=self.viewer_headers)
            self.assertEqual(denied.status_code, 404, denied.text)
            owner = await self.client.get(path, headers=self.owner_headers)
            self.assertEqual(owner.status_code, 200, owner.text)
            self.assertIn("expires=300", owner.json()["attachment_files"][0]["url"])
            self.assertEqual(owner.headers["cache-control"], "no-store")
        listing = await self.client.get(f"/api/spaces/{self.space.id}/verification-requests", headers=self.viewer_headers)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["items"], [])

    async def test_relation_based_review_summary_stays_visible_without_private_attachments(self):
        for model in [SpaceVerificationRequest, TalentVerificationRequest]:
            row = await self.verification(model, "RELATION_BASED")
            path = ("/api/space-verification-requests/" if model is SpaceVerificationRequest else "/api/talent-verification-requests/") + str(row.id)
            response = await self.client.get(path, headers=self.viewer_headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["attachment_files"], [])
            self.assertIsNone(response.json()["ocr_review_result"])
            self.assertNotIn("synthetic-ocr", response.text)
            self.assertNotIn("stale.invalid", response.text)
            listing_path = (
                f"/api/spaces/{self.space.id}/verification-requests"
                if model is SpaceVerificationRequest
                else "/api/users/me/talent-verification-requests"
            )
            listing = await self.client.get(listing_path, headers=self.owner_headers)
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertTrue(listing.json()["items"][0]["attachment_files"])

    async def test_presigned_document_urls_always_refresh_and_ignore_public_base(self):
        row = await self.verification(TalentVerificationRequest)
        with patch.object(access.config, "AWS_S3_PUBLIC_BASE_URL", "https://public.example"):
            response = await self.client.get(f"/api/talent-verification-requests/{row.id}", headers=self.owner_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("fixture.invalid/read/", response.json()["attachment_files"][0]["url"])
        self.assertNotIn("stale.invalid", response.text)
