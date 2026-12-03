"""Authentication regressions; DB tests use only the dedicated localhost fixture."""

import asyncio
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
import psycopg2
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.exceptions import HTTPException as StarletteHTTPException

with patch("dotenv.load_dotenv", return_value=False):
    import app.main
from app.config.db import get_async_db
from app.middlewares.auth import AuthMiddleware
from app.middlewares.request_logging import RequestLoggingMiddleware
from app.routes import users
from app.services.auth_session_service import auth_trace, decode_access_header, decode_session_token
from app.services.policy_access_service import enforce_activity_access

TEST_KEY = "isolated-auth-session-signing-key-only-not-production"
OTHER_KEY = "different-isolated-auth-session-key-not-production"
TEST_URL = os.environ.get("AUTH_SESSION_TEST_DATABASE_URL", "")
LOG = "app.services.auth_session_service"
EMAIL = "private-synthetic-member@example.invalid"


def encoded(*, user_id=1, kind="refresh", seconds=3600, key=TEST_KEY, **changes):
    now = datetime.now(timezone.utc)
    payload = {"iss": "PTC", "aud": "PTC", "user_id": user_id, "auth_type": kind, "iat": now, "exp": now + timedelta(seconds=seconds)}
    payload.update(changes)
    return jwt.encode(payload, key, algorithm="HS256")


class AuthTokenValidationTests(unittest.TestCase):
    def test_email_delivery_diagnostics_do_not_expose_destination_or_code(self):
        from botocore.exceptions import ClientError
        from app.utils.email_util import EmailUtil
        from unittest.mock import Mock

        ses = Mock()
        ses.send_templated_email.return_value = {"MessageId": "synthetic-message"}
        for failed in [False, True]:
            ses.send_templated_email.side_effect = (
                ClientError({"Error": {"Code": "FixtureError", "Message": EMAIL}}, "SendTemplatedEmail") if failed else None
            )
            with patch("app.utils.email_util.boto3.client", return_value=ses), self.assertLogs("app.utils.email_util", level="INFO") as capture:
                result = EmailUtil.send_templated_email(EMAIL, "validate_code", {"validation_code": "private-fixture-otp"})
            self.assertNotIn(EMAIL, "\n".join(capture.output))
            self.assertNotIn("private-fixture-otp", "\n".join(capture.output))
            self.assertEqual(result, False if failed else "synthetic-message")

    def test_access_and_refresh_are_not_interchangeable(self):
        with self.assertRaises(HTTPException):
            decode_access_header("Bearer " + encoded(), TEST_KEY)
        with self.assertRaises(HTTPException):
            decode_session_token(encoded(kind="access"), TEST_KEY, token_kind="refresh")

    def test_legacy_access_and_case_insensitive_bearer_are_accepted(self):
        now = datetime.now(timezone.utc)
        legacy = jwt.encode({"iss": "PTC", "aud": "PTC", "user_id": 1, "exp": now + timedelta(hours=1)}, TEST_KEY, algorithm="HS256")
        self.assertEqual(decode_access_header("bearer " + legacy, TEST_KEY)["user_id"], 1)

    def test_expired_identifier_is_trusted_only_after_signature_verification(self):
        for key, expected_uid, code in [(TEST_KEY, 1, "TOKEN_EXPIRED"), (OTHER_KEY, None, "INVALID_TOKEN")]:
            with self.assertRaises(HTTPException) as caught:
                decode_access_header("Bearer " + encoded(kind="access", seconds=-60, key=key), TEST_KEY)
            self.assertEqual(caught.exception.detail["code"], code)
            self.assertEqual(caught.exception.verified_user_id, expected_uid)

    def test_invalid_claims_and_header_never_crash_or_authenticate(self):
        for subject in [None, True, 0, -1, "1", 1.5]:
            with self.subTest(subject=subject), self.assertRaises(HTTPException):
                decode_session_token(encoded(user_id=subject), TEST_KEY, token_kind="refresh")
        for field, value in [
            ("exp", True),
            ("exp", "tomorrow"),
            ("exp", float("inf")),
            ("exp", 1e99),
            ("iat", float("inf")),
            ("iat", True),
            ("aud", "other"),
            ("iss", "other"),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(HTTPException):
                decode_session_token(encoded(**{field: value}), TEST_KEY, token_kind="refresh")
        for header in [None, "", "Bearer", "Bearer a b", "Basic value", "Bearer not-a-jwt"]:
            with self.subTest(header=header), self.assertRaises(HTTPException):
                decode_access_header(header, TEST_KEY)


@unittest.skipUnless(TEST_URL, "Set AUTH_SESSION_TEST_DATABASE_URL to the isolated localhost fixture")
class AuthSessionRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        parsed = urlsplit(TEST_URL)
        self.assertIn(parsed.hostname, {"127.0.0.1", "localhost"})
        self.assertEqual(parsed.port, 15498)
        self.assertEqual(parsed.path, "/auth_session_test")
        with psycopg2.connect(TEST_URL) as conn, conn.cursor() as c:
            c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
            c.execute("CREATE TABLE users(id integer PRIMARY KEY,email text,status text,deleted_at timestamp)")
            c.executemany(
                "INSERT INTO users VALUES(%s,%s,%s,%s)",
                [
                    (1, EMAIL, "ACTIVE", None),
                    (2, "pending@example.invalid", "USER_INFO_PENDING", None),
                    (3, "blocked@example.invalid", "BLOCKED", None),
                    (4, "deleted@example.invalid", "ACTIVE", datetime.utcnow()),
                    (5, "unverified@example.invalid", "EMAIL_PENDING", None),
                ],
            )
            c.execute("""CREATE TABLE user_push_tokens(id serial PRIMARY KEY,user_id integer,fcm_token text,
                platform text,device_id text,app_version text,is_active boolean,last_seen_at timestamp,
                device_metadata jsonb,created_at timestamp,updated_at timestamp,deleted_at timestamp)""")
        self.engine = create_async_engine(TEST_URL.replace("postgresql://", "postgresql+asyncpg://"), poolclass=NullPool)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async def database():
            async with self.sessions() as session:
                yield session

        self.app = FastAPI()
        self.app.include_router(users.router, prefix="/api", dependencies=[Depends(enforce_activity_access)])
        self.app.add_exception_handler(StarletteHTTPException, app.main.http_exception_handler)
        self.app.add_exception_handler(RequestValidationError, app.main.validation_exception_handler)
        self.app.add_exception_handler(Exception, app.main.unhandled_exception_handler)
        self.app.dependency_overrides[get_async_db] = database

        @self.app.get("/protected")
        async def protected(request: Request, user=Depends(users.get_user_from_token)):
            await asyncio.sleep(0.01)
            return {"user_id": user["user_id"], "request_id": request.state.request_id}

        @self.app.get("/optional")
        async def optional(user=Depends(users.get_user_from_token_optional)):
            return {"authenticated": user is not None}

        @self.app.get("/fixture-error")
        async def fixture_error():
            raise RuntimeError("synthetic fixture failure")

        self.app.add_middleware(RequestLoggingMiddleware)
        self.app.add_middleware(AuthMiddleware)
        self.patches = [patch.object(users, "JWT_SECRET_KEY", TEST_KEY), patch("app.middlewares.auth.JWT_SECRET_KEY", TEST_KEY)]
        for p in self.patches:
            p.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://fixture")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        for p in reversed(self.patches):
            p.stop()

    async def refresh(self, token=None, **kwargs):
        return await self.client.post("/api/users/token/refresh", json={"refresh_token": token or encoded()}, **kwargs)

    async def test_refresh_works_with_expired_access_and_never_calls_did_or_writes(self):
        refresh = encoded(seconds=60 * 86400)
        with patch("app.middlewares.auth.verify_did_token_with_authledger", side_effect=AssertionError("DID must not be called")):
            result = await self.refresh(
                refresh, headers={"Authorization": "Bearer " + encoded(kind="access", seconds=-60), "did_token": "synthetic-no-call"}
            )
        self.assertEqual(result.status_code, 200)
        body = result.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["token"]["refresh"], refresh)
        access = decode_access_header("Bearer " + body["token"]["access"], TEST_KEY)
        self.assertEqual(access["user_id"], 1)
        self.assertEqual(access["email"], EMAIL)
        self.assertLessEqual(body["access_expires_in"], 30 * 86400)
        self.assertGreater(body["access_expires_in"], 29 * 86400)
        self.assertEqual(result.headers["cache-control"], "no-store")
        UUID(result.headers["x-request-id"])
        with psycopg2.connect(TEST_URL) as conn, conn.cursor() as c:
            c.execute("SELECT count(*) FROM users")
            self.assertEqual(c.fetchone()[0], 5)
            c.execute("SELECT count(*) FROM user_push_tokens")
            self.assertEqual(c.fetchone()[0], 0)

    async def test_refresh_does_not_extend_original_expiration_and_supports_pending_signup(self):
        token = encoded(user_id=2, seconds=900)
        first = await self.refresh(token)
        second = await self.refresh(token)
        for result in [first, second]:
            self.assertEqual(result.status_code, 200)
            body = result.json()
            claims = decode_access_header("Bearer " + body["token"]["access"], TEST_KEY)
            self.assertLessEqual(claims["exp"], jwt.decode(token, TEST_KEY, algorithms=["HS256"], audience="PTC")["exp"])
            self.assertLessEqual(body["access_expires_in"], 900)
            self.assertEqual(body["token"]["refresh"], token)
        with psycopg2.connect(TEST_URL) as conn, conn.cursor() as c:
            c.execute("SELECT status FROM users WHERE id=2")
            self.assertEqual(c.fetchone()[0], "USER_INFO_PENDING")

    async def test_expired_invalid_and_non_refresh_credentials_return_401(self):
        now = datetime.now(timezone.utc)
        missing_iat = jwt.encode(
            {"iss": "PTC", "aud": "PTC", "user_id": 1, "auth_type": "refresh", "exp": now + timedelta(hours=1)}, TEST_KEY, algorithm="HS256"
        )
        for token, code in [
            (encoded(seconds=-60), "TOKEN_EXPIRED"),
            (encoded(key=OTHER_KEY), "INVALID_TOKEN"),
            (encoded(kind="access"), "INVALID_TOKEN"),
            (missing_iat, "INVALID_TOKEN"),
            ("malformed-fixture-token", "INVALID_TOKEN"),
        ]:
            with self.subTest(code=code):
                response = await self.refresh(token)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["code"], code)
                UUID(response.headers["x-request-id"])
                self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_missing_deleted_blocked_and_unverified_users_cannot_refresh(self):
        for uid in [3, 4, 5, 999]:
            with self.subTest(uid=uid):
                response = await self.refresh(encoded(user_id=uid))
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["code"], "INVALID_TOKEN")

    async def test_refresh_token_cannot_authenticate_required_or_optional_routes(self):
        headers = {"Authorization": "Bearer " + encoded()}
        response = await self.client.get("/protected", headers=headers)
        self.assertEqual(response.status_code, 401)
        self.assertEqual((await self.client.get("/optional", headers=headers)).json(), {"authenticated": False})

    async def test_diagnostics_link_requests_without_credentials_or_email(self):
        token = encoded()
        trace = str(uuid4())
        with self.assertLogs(level="INFO") as capture:
            response = await self.refresh(token, headers={"X-Client-Trace-ID": trace})
        output = "\n".join(capture.output)
        self.assertNotIn(token, output)
        self.assertNotIn(EMAIL, output)
        self.assertNotIn(response.json()["token"]["access"], output)
        events = [json.loads(x.split("AUTH_TRACE ", 1)[1]) for x in capture.output if "AUTH_TRACE " in x]
        self.assertTrue(any(e["event"] == "refresh_succeeded" and e["user_id"] == 1 for e in events))
        self.assertTrue(all(e["request_id"] == response.headers["x-request-id"] and e["client_trace_id"] == trace for e in events))
        self.assertIsNone(auth_trace.get())

    async def test_failed_authentication_traces_only_verified_identity(self):
        for key, expected_uid in [(TEST_KEY, 1), (OTHER_KEY, None)]:
            token = encoded(kind="access", seconds=-60, key=key)
            with self.assertLogs(LOG, level="INFO") as capture:
                response = await self.client.get("/protected", headers={"Authorization": "Bearer " + token})
            self.assertEqual(response.status_code, 401)
            event = json.loads(capture.output[-1].split("AUTH_TRACE ", 1)[1])
            self.assertEqual(event.get("user_id"), expected_uid)
            self.assertNotIn(token, "\n".join(capture.output))
        with self.assertLogs(LOG, level="INFO") as capture:
            await self.client.get("/protected")
        event = json.loads(capture.output[-1].split("AUTH_TRACE ", 1)[1])
        self.assertEqual(event["auth_state"], "HEADER_MISSING")

    async def test_malformed_or_oversized_refresh_input_is_not_logged_or_echoed(self):
        for body in ['{"refresh_token":"private-malformed-fixture', json.dumps({"refresh_token": "x" * 9000})]:
            with self.assertLogs(level="INFO") as capture:
                response = await self.client.post("/api/users/token/refresh", content=body, headers={"Content-Type": "application/json"})
            self.assertFalse(response.json()["success"])
            self.assertNotIn(body, "\n".join(capture.output))
            self.assertNotIn("x" * 200, response.text)

    async def test_concurrent_requests_do_not_mix_account_or_request_ids(self):
        first, second = await asyncio.gather(
            *[self.client.get("/protected", headers={"Authorization": "Bearer " + encoded(user_id=i, kind="access")}) for i in [1, 2]]
        )
        self.assertEqual(first.json()["user_id"], 1)
        self.assertEqual(second.json()["user_id"], 2)
        self.assertNotEqual(first.headers["x-request-id"], second.headers["x-request-id"])
        self.assertIsNone(auth_trace.get())

    async def test_logout_reason_is_logged_and_existing_stateless_behavior_preserved(self):
        token = encoded(kind="access")
        with self.assertLogs(LOG, level="INFO") as capture:
            response = await self.client.post("/api/users/logout", headers={"Authorization": "Bearer " + token}, json={"reason": "USER_REQUEST"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["access_token_revoked"])
        event = next(json.loads(x.split("AUTH_TRACE ", 1)[1]) for x in capture.output if '"event":"logout_requested"' in x)
        self.assertEqual(event["reason"], "USER_REQUEST")
        self.assertNotIn(token, "\n".join(capture.output))
        self.assertEqual((await self.client.get("/protected", headers={"Authorization": "Bearer " + token})).status_code, 200)

    async def test_request_id_is_returned_on_unhandled_server_error(self):
        response = await self.client.get("/fixture-error")
        self.assertEqual(response.status_code, 500)
        UUID(response.headers["x-request-id"])

    async def test_database_outage_is_500_not_an_authentication_rejection(self):
        with patch.object(AsyncSession, "execute", side_effect=OperationalError("fixture outage", {}, RuntimeError("fixture DB offline"))):
            response = await self.refresh()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["code"], "INTERNAL_SERVER_ERROR")
        UUID(response.headers["x-request-id"])

    async def test_untrusted_diagnostic_header_is_ignored(self):
        with self.assertLogs(LOG, level="INFO") as capture:
            response = await self.refresh(headers={"X-Client-Trace-ID": "untrusted-sensitive-fixture"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("untrusted-sensitive-fixture", "\n".join(capture.output))


if __name__ == "__main__":
    unittest.main()
