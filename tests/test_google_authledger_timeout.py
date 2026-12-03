"""Synthetic Google/Kakao login checks; no provider calls or service database writes."""

import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import app.main  # noqa: F401 - Initialize shared ORM relationships before route tests.
from fastapi import FastAPI

from app.models.users import UserStatus
from app.routes import users
from app.schemas.users import GoogleLoginRequest, KakaoLoginRequest
from app.services import authledger_client


class GoogleAuthledgerTimeoutTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (
            ("DID_OUTAGE_BYPASS_ENABLED", False),
            ("DID_ALLOW_SIGNIN_ON_VERIFICATION_TIMEOUT", True),
            ("DID_SIGNIN_VERIFICATION_TIMEOUT_SEC", 5.0),
            ("DID_SERVICE_URL", "https://synthetic.invalid"),
            ("DID_AUTH_TOKEN", "synthetic-test-only"),
        ):
            self.stack.enter_context(patch.object(users.config, name, value))
        self.user = SimpleNamespace(
            id=1,
            status=UserStatus.ACTIVE,
            did_id="did:synthetic:holder",
            did_signup_vc_type="synthetic-membership",
            email="synthetic@example.invalid",
        )

    async def test_verifier_read_timeout_uses_five_seconds_without_post_retry(self):
        transport = AsyncMock()
        post = transport.__aenter__.return_value.post
        post.side_effect = httpx.ReadTimeout("synthetic read timeout")
        with patch.object(authledger_client.httpx, "AsyncClient", return_value=transport) as factory:
            status, body = await authledger_client.verify_authledger_vp({}, timeout=5.0)
        factory.assert_called_once_with(timeout=5.0)
        post.assert_awaited_once()
        self.assertEqual(status, -1)
        self.assertEqual(body["code"], "DID_TIMEOUT")

    async def validate(self, result):
        with patch.object(users, "verify_signup_membership_proof", AsyncMock(return_value=result)) as verify:
            outcome = await users._validate_active_user_signup_proof(self.user)
        verify.assert_awaited_once_with(1, timeout=5.0)
        return outcome

    async def test_timeout_is_inconclusive_and_existing_policy_returns_warning(self):
        outcome = await self.validate({
            "success": False, "status_code": -1,
            "response_body": {"code": "DID_TIMEOUT"},
        })
        self.assertEqual(outcome, (None, "DID_VERIFICATION_TIMEOUT_BYPASSED"))

    async def test_disabling_timeout_allowance_rejects_login(self):
        with patch.object(users.config, "DID_ALLOW_SIGNIN_ON_VERIFICATION_TIMEOUT", False):
            outcome = await self.validate({
                "success": False, "status_code": -1,
                "response_body": {"code": "DID_TIMEOUT"},
            })
        self.assertEqual(outcome, ("DID_SIGNUP_PROOF_VERIFICATION_FAILED", None))

    async def test_explicit_proof_failure_is_not_allowed_by_timeout_policy(self):
        outcome = await self.validate({
            "success": False, "status_code": 200,
            "response_body": {"resultCode": "200", "data": {"verified": False}},
        })
        self.assertEqual(outcome, ("DID_SIGNUP_PROOF_VERIFICATION_FAILED", None))

    async def test_successful_verification_does_not_return_bypass_warning(self):
        self.assertEqual(await self.validate({"success": True}), (None, None))

    async def test_missing_membership_metadata_does_not_call_verifier(self):
        self.user.did_signup_vc_type = None
        with patch.object(users, "verify_signup_membership_proof", AsyncMock()) as verify:
            outcome = await users._validate_active_user_signup_proof(self.user)
        verify.assert_not_awaited()
        self.assertEqual(outcome, ("DID_SIGNUP_PROOF_NOT_READY", None))

    async def test_google_http_success_contains_warning_and_tokens_after_did_timeout(self):
        db = AsyncMock()
        fake_app = FastAPI()

        @fake_app.post("/api/users/oauth/google")
        async def login(body: GoogleLoginRequest):
            return await users.login_with_google(body, locale="ko", accept_language=None, db=db)

        identity = SimpleNamespace(email="synthetic@example.invalid")
        proof = AsyncMock(return_value={
            "success": False, "status_code": -1,
            "response_body": {"code": "DID_TIMEOUT"},
        })
        tokens = Mock(side_effect=["synthetic-access", "synthetic-refresh"])
        with patch.object(users, "get_google_identity_from_access_token", AsyncMock(return_value=identity)), \
             patch.object(users, "_find_or_create_oauth_user", AsyncMock(return_value=(self.user, False))), \
             patch.object(users, "verify_signup_membership_proof", proof), \
             patch.object(users, "generate_jwt_token", tokens):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fake_app), base_url="http://fixture") as client:
                response = await client.post("/api/users/oauth/google", json={"access_token": "synthetic-google"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.json()["did_verification_warning"], "DID_VERIFICATION_TIMEOUT_BYPASSED")
        self.assertEqual(response.json()["token"], {"access": "synthetic-access", "refresh": "synthetic-refresh"})
        self.assertEqual(tokens.call_count, 2)
        db.commit.assert_awaited_once()
        db.rollback.assert_not_awaited()
        proof.assert_awaited_once_with(1, timeout=5.0)

    async def test_google_identity_failure_does_not_enter_did_fallback(self):
        db = AsyncMock()
        error = users.OAuthProviderError("GOOGLE_INVALID_TOKEN", "Synthetic invalid token", status_code=401)
        with patch.object(users, "get_google_identity_from_access_token", AsyncMock(side_effect=error)), \
             patch.object(users, "_validate_active_user_signup_proof", AsyncMock()) as proof, \
             patch.object(users, "generate_jwt_token", Mock()) as tokens:
            result = await users.login_with_google(
                GoogleLoginRequest(access_token="synthetic-invalid"), locale="ko", accept_language=None, db=db,
            )
        self.assertFalse(result.success)
        proof.assert_not_awaited()
        tokens.assert_not_called()
        db.commit.assert_not_awaited()
        db.rollback.assert_awaited_once()

    async def test_kakao_http_success_contains_warning_and_tokens_after_did_timeout(self):
        db = AsyncMock()
        fake_app = FastAPI()

        @fake_app.post("/api/users/oauth/kakao")
        async def login(body: KakaoLoginRequest):
            return await users.login_with_kakao(body, locale="ko", accept_language=None, db=db)

        identity = SimpleNamespace(email="synthetic@example.invalid")
        proof = AsyncMock(return_value={
            "success": False, "status_code": -1,
            "response_body": {"code": "DID_TIMEOUT"},
        })
        tokens = Mock(side_effect=["synthetic-access", "synthetic-refresh"])
        with patch.object(users, "get_kakao_identity_from_access_token", AsyncMock(return_value=identity)), \
             patch.object(users, "_find_or_create_kakao_user", AsyncMock(return_value=(self.user, False))), \
             patch.object(users, "verify_signup_membership_proof", proof), \
             patch.object(users, "generate_jwt_token", tokens):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fake_app), base_url="http://fixture") as client:
                response = await client.post("/api/users/oauth/kakao", json={"access_token": "synthetic-kakao"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.json()["did_verification_warning"], "DID_VERIFICATION_TIMEOUT_BYPASSED")
        self.assertEqual(response.json()["token"], {"access": "synthetic-access", "refresh": "synthetic-refresh"})
        self.assertEqual(tokens.call_count, 2)
        db.commit.assert_awaited_once()
        db.rollback.assert_not_awaited()
        proof.assert_awaited_once_with(1, timeout=5.0)

    async def test_kakao_identity_failure_does_not_enter_did_fallback(self):
        db = AsyncMock()
        error = users.KakaoOAuthError("KAKAO_INVALID_TOKEN", "Synthetic invalid token", status_code=401)
        with patch.object(users, "get_kakao_identity_from_access_token", AsyncMock(side_effect=error)), \
             patch.object(users, "_validate_active_user_signup_proof", AsyncMock()) as proof, \
             patch.object(users, "generate_jwt_token", Mock()) as tokens:
            result = await users.login_with_kakao(
                KakaoLoginRequest(access_token="synthetic-invalid"), locale="ko", accept_language=None, db=db,
            )
        self.assertFalse(result.success)
        proof.assert_not_awaited()
        tokens.assert_not_called()
        db.commit.assert_not_awaited()
        db.rollback.assert_awaited_once()
