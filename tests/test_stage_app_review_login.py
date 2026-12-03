import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import app.main
from app.routes import users
from app.schemas.users import SendVerificationEmailRequest, ValidateVerificationCodeRequest, UserStatus


class StageAppReviewLoginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(users.config, 'APP_REVIEW_LOGIN_EMAIL', 'appreview@review.example'))

    def test_bypass_disabled_without_configured_account(self):
        with patch.object(users.config, 'ENV_PROFILE', 'stage'), patch.object(users.config, 'APP_REVIEW_LOGIN_EMAIL', ''):
            self.assertFalse(users._is_stage_app_review_login('appreview@review.example'))
            self.assertFalse(users._is_stage_app_review_login(''))

    def test_bypass_is_one_stage_account_only(self):
        for profile in ('dev', 'stage', 'prod'):
            with patch.object(users.config, 'ENV_PROFILE', profile):
                self.assertEqual(users._is_stage_app_review_login('appreview@review.example'), profile == 'stage')
                self.assertFalse(users._is_stage_app_review_login('staff@review.example'))
                self.assertFalse(users._is_stage_app_review_login('appreview@review.example.evil.example'))

    async def test_review_signin_does_not_send_email(self):
        db = AsyncMock()
        db.execute.return_value.scalar_one_or_none = Mock(return_value=SimpleNamespace(id=1552))
        async def session():
            yield db
        with patch.object(users.config, 'ENV_PROFILE', 'stage'), patch.object(users, 'get_async_db', session), patch.object(users.EmailUtil, 'send_templated_email') as send:
            result = await users.signin(SendVerificationEmailRequest(request_type='SIGNIN_USER', email='appreview@review.example'), 'en', None, db)
            self.assertTrue(result.success)
            send.assert_not_called()
            db.commit.assert_awaited_once()

    async def test_any_six_digits_still_require_signup_proof(self):
        for profile, email, did_error, expected in (
            ('stage', 'appreview@review.example', None, True),
            ('stage', 'staff@review.example', None, False),
            ('prod', 'appreview@review.example', None, False),
            ('stage', 'appreview@review.example', 'DID_SIGNUP_PROOF_NOT_READY', False),
        ):
            db = AsyncMock()
            user = SimpleNamespace(id=1552, email=email, status=UserStatus.ACTIVE, login_verification_code='111111')
            db.execute.return_value.scalar_one_or_none = Mock(return_value=user)
            async def session():
                yield db
            with patch.object(users.config, 'ENV_PROFILE', profile), patch.object(users, 'get_async_db', session), patch.object(users, '_validate_active_user_signup_proof', AsyncMock(return_value=(did_error, None))) as proof:
                result = await users.validate_signin_code(ValidateVerificationCodeRequest(request_type='SIGNIN_USER', email=email, code='789012'), 'en', None, db)
                self.assertEqual(result.success, expected)
                if expected:
                    proof.assert_awaited_once_with(user)
                    self.assertTrue(result.verified)
                elif did_error:
                    self.assertEqual(result.error, did_error)
                else:
                    self.assertEqual(result.error, 'INVALID_CODE')
                    proof.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
