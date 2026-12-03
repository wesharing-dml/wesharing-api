"""화이트라벨 브랜드 설정과 배포본 설정 검증."""

import os
import unittest
from unittest.mock import patch

import httpx

with patch("dotenv.load_dotenv", return_value=False):
    import app.main
from app.config.brand import BrandConfig, brand, distribution_config_errors, validate_distribution_config
from app.schemas.trust_receipts import TrustReceiptPreviewResponse

GOOD_ENV = {
    "BRAND_NAME": "Partner",
    "BRAND_NAME_KO": "파트너",
    "BRAND_EMAIL_SENDER": "Partner <noreply@partner.example>",
    "BRAND_IOS_APP_IDS": "ABCDE12345.com.partner.app",
    "BRAND_IOS_APP_STORE_ID": "1234567890",
    "BRAND_ANDROID_PACKAGE_NAME": "com.partner.app",
    "JWT_SECRET_KEY": "x" * 48,
    "FERNET_KEY": "partner-generated-fernet-key-placeholder=",
    "APP_DEEP_LINK_SCHEME": "partner",
    "APP_UNIVERSAL_LINK_BASE_URL": "https://partner.example",
    "AWS_S3_BUCKET_NAME": "partner-bucket",
    "CS_ADMIN_USER_IDS": "1",
    "SLM_SERVICE_URL": "https://slm.partner.example",
}


class DistributionConfigTests(unittest.TestCase):
    def test_complete_partner_env_passes(self):
        self.assertEqual(distribution_config_errors(GOOD_ENV), [])

    def test_missing_values_reported(self):
        errors = distribution_config_errors({})
        self.assertIn("JWT_SECRET_KEY is required", errors)
        self.assertIn("BRAND_NAME is required", errors)

    def test_wesharing_defaults_and_shared_secrets_rejected(self):
        env = {
            **GOOD_ENV,
            "JWT_SECRET_KEY": "wesharing",
            "FERNET_KEY": "35zPO4cxyFQOzxfUJqwiOhUWgPvB1fapMAhZ2wCh5u8=",
            "APP_UNIVERSAL_LINK_BASE_URL": "https://wesharing.co.kr/",
        }
        errors = distribution_config_errors(env)
        self.assertIn("JWT_SECRET_KEY must not use the WeSharing default", errors)
        self.assertIn("FERNET_KEY must not use the WeSharing default", errors)
        self.assertIn("APP_UNIVERSAL_LINK_BASE_URL must not use the WeSharing default", errors)
        self.assertIn("JWT_SECRET_KEY must be at least 32 characters", errors)

    def test_auth_code_bypass_rejected(self):
        errors = distribution_config_errors({**GOOD_ENV, "AUTH_CODE_BYPASS_ENABLED": "true"})
        self.assertIn("AUTH_CODE_BYPASS_ENABLED must be false", errors)

    def test_validation_only_blocks_distribution_mode(self):
        with patch.dict(os.environ, {"WHITELABEL_DISTRIBUTION": "false"}):
            validate_distribution_config()
        with patch.dict(os.environ, {"WHITELABEL_DISTRIBUTION": "true", "BRAND_NAME": ""}), self.assertRaises(RuntimeError):
            validate_distribution_config()


class BrandSurfaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app.main.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_aasa_lists_configured_ios_apps(self):
        with patch.object(BrandConfig, "IOS_APP_IDS", ("AAA.com.partner.one", "BBB.com.partner.two")):
            response = await self.client.get("/.well-known/apple-app-site-association")
        app_ids = [detail["appID"] for detail in response.json()["applinks"]["details"]]
        self.assertEqual(app_ids, ["AAA.com.partner.one", "BBB.com.partner.two"])

    async def test_assetlinks_only_when_configured(self):
        self.assertEqual((await self.client.get("/.well-known/assetlinks.json")).status_code, 404)
        with patch.object(BrandConfig, "ANDROID_PACKAGE_NAME", "com.partner.app"), patch.object(
            BrandConfig, "ANDROID_SHA256_CERT_FINGERPRINTS", ("AB:CD",)
        ):
            response = await self.client.get("/.well-known/assetlinks.json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["target"], {"namespace": "android_app", "package_name": "com.partner.app", "sha256_cert_fingerprints": ["AB:CD"]})

    async def test_open_page_uses_escaped_brand_name_and_color(self):
        with patch.object(BrandConfig, "NAME", "<Partner>"), patch.object(BrandConfig, "PRIMARY_COLOR", "#112233"):
            response = await self.client.get("/open/space/1")
        self.assertEqual(response.status_code, 200)
        self.assertIn("&lt;Partner&gt; 앱에서 열기", response.text)
        self.assertNotIn("<Partner>", response.text)
        self.assertIn("#112233", response.text)

    def test_receipt_footer_uses_brand(self):
        with patch.object(BrandConfig, "NAME_KO", "파트너"):
            preview = TrustReceiptPreviewResponse(
                receipt_id="r", receipt_type="t", package_no="p", title="t", document_name="d",
                issued_at="2026-01-01T00:00:00", issued_at_label="2026.01.01 09:00",
            )
        self.assertIn("파트너 서비스 기록", preview.footer_note)


class DefaultsUnchangedTests(unittest.TestCase):
    """설정하지 않았을 때의 기본값 (발신자는 비어 있어 반드시 설정해야 함)."""

    def test_defaults_match_previous_hardcoded_values(self):
        if any(key.startswith("BRAND_") for key in os.environ):
            self.skipTest("BRAND_* 환경변수가 설정되어 있음")
        self.assertEqual(brand.NAME, "WeSharing")
        self.assertEqual(brand.NAME_KO, "위쉐어링")
        self.assertEqual(brand.IOS_APP_IDS, ("BM9894MS7Y.kr.co.wesharing",))
        self.assertEqual(brand.EMAIL_SENDER, "")
        self.assertEqual(brand.DOCUMENT_PREFIX, "WSP")
        self.assertEqual(brand.PRIMARY_COLOR, "#4163e1")
        self.assertEqual(brand.system_actor_ko(), "위쉐어링 시스템")


class AuthCodeBypassTests(unittest.TestCase):
    def test_bypass_requires_explicit_flag(self):
        from app.routes import users

        for enabled in (False, True):
            with patch.object(users.config, "AUTH_CODE_BYPASS_ENABLED", enabled):
                self.assertEqual(users._is_auth_code_bypass_email("someone@test.com"), enabled)


class IntegrationRoutingTests(unittest.IsolatedAsyncioTestCase):
    """공간 검색·색인은 SEARCH_API_*, 그 외 연동은 SLM_API_* 로 보낸다."""

    async def test_search_and_slm_use_separate_base_url_and_key(self):
        from app.services import api_and_d_client as client

        calls = []

        class FakeResponse:
            status_code = 200

            def json(self):
                return {}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def request(self, method, url, json=None, params=None, headers=None):
                calls.append((url, headers))
                return FakeResponse()

        with patch.object(client, "SEARCH_BASE", "https://search.example.invalid"), \
                patch.object(client, "SEARCH_API_KEY", "search-key"), \
                patch.object(client, "SLM_BASE", "https://slm.example.invalid"), \
                patch.object(client, "SLM_API_KEY", "slm-key"), \
                patch.object(client.httpx, "AsyncClient", FakeClient):
            await client.search("공간")
            await client.create_space({"name": "x"})
            await client.risk_assess({"title": "x"}, "space-1")
            await client.submit_review_summary({"review_id": 1})

        self.assertEqual(calls[0], ("https://search.example.invalid/api/spaces/search", {"X-API-Key": "search-key"}))
        self.assertEqual(calls[1], ("https://search.example.invalid/api/spaces", {"X-API-Key": "search-key"}))
        self.assertEqual(calls[2], ("https://slm.example.invalid/api/risk/assess", {"X-API-Key": "slm-key"}))
        self.assertEqual(calls[3], ("https://slm.example.invalid/api/reviews", {"X-API-Key": "slm-key"}))


if __name__ == "__main__":
    unittest.main()
